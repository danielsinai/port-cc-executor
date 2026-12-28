"""Agents and sessions: kept on this machine, and published to Port's catalog.

Port is not the source of truth: an agent is a Claude Code configuration stored in the
state directory, and a session is what this machine ran. Port shows them as `_agent`
and `_agent_session` entities. Each change is written at once, and a resync sends the
full list.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from loguru import logger
from port_ocean.context.event import EventType, event_context
from port_ocean.context.ocean import ocean

PROVIDER = "claude_code"
DEFAULT_AGENT_ID = "claude-code"
PULL_REQUEST_URL = re.compile(r"https://github\.com/[\w.-]+/[\w.-]+/pull/\d+")


class ObjectKind:
    AGENT = "agent"
    SESSION = "session"


def now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:60] or "agent"


@dataclass
class AgentRecord:
    id: str
    name: str
    model: str | None = None
    instructions: str | None = None
    permissionMode: str | None = None
    allowedTools: str | None = None
    maxTurns: int | None = None
    created_at: str = field(default_factory=now)
    updated_at: str = field(default_factory=now)
    archived_at: str | None = None

    @property
    def status(self) -> str:
        return "archived" if self.archived_at else "active"

    def raw(self) -> dict[str, Any]:
        return {**asdict(self), "status": self.status, "provider": PROVIDER}


@dataclass
class SessionRecord:
    id: str
    agent_id: str
    title: str
    workdir: str
    # running, ended, failed or cancelled: the statuses Port understands from any provider.
    status: str = "running"
    started_at: str = field(default_factory=now)
    updated_at: str = field(default_factory=now)
    ended_at: str | None = None
    work_item: str | None = None
    stage_run: str | None = None
    repositories: list[str] = field(default_factory=list)
    branches: list[str] = field(default_factory=list)
    pull_request_urls: list[str] = field(default_factory=list)
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    cost_usd: float = 0.0

    def duration_seconds(self) -> int | None:
        if self.ended_at is None:
            return None
        start = datetime.fromisoformat(self.started_at)
        end = datetime.fromisoformat(self.ended_at)
        return max(0, int((end - start).total_seconds()))

    def raw(self) -> dict[str, Any]:
        return {**asdict(self), "duration_seconds": self.duration_seconds(), "provider": PROVIDER}


class _JsonStore:
    def __init__(self, path: Path) -> None:
        self._path = path

    def _load(self) -> dict[str, dict[str, Any]]:
        try:
            data: dict[str, dict[str, Any]] = json.loads(self._path.read_text())
            return data
        except FileNotFoundError:
            return {}

    def _save(self, data: dict[str, dict[str, Any]]) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        temporary = self._path.with_suffix(".tmp")
        temporary.write_text(json.dumps(data, indent=2, sort_keys=True))
        os.replace(temporary, self._path)


class AgentStore(_JsonStore):
    def all(self) -> list[AgentRecord]:
        return [AgentRecord(**row) for row in self._load().values()]

    def get(self, agent_id: str) -> AgentRecord | None:
        row = self._load().get(agent_id)
        return AgentRecord(**row) if row else None

    def put(self, agent: AgentRecord) -> AgentRecord:
        data = self._load()
        data[agent.id] = asdict(agent)
        self._save(data)
        return agent

    def new_id(self, name: str) -> str:
        base = slug(name)
        taken = self._load().keys()
        candidate, number = base, 2
        while candidate in taken:
            candidate, number = f"{base}-{number}", number + 1
        return candidate

    def ensure_default(self) -> AgentRecord:
        """The agent a stage runs on when it names none."""
        return self.get(DEFAULT_AGENT_ID) or self.put(
            AgentRecord(id=DEFAULT_AGENT_ID, name="Claude Code")
        )


class SessionStore(_JsonStore):
    def all(self) -> list[SessionRecord]:
        return [SessionRecord(**row) for row in self._load().values()]

    def get(self, session_id: str) -> SessionRecord | None:
        row = self._load().get(session_id)
        return SessionRecord(**row) if row else None

    def put(self, session: SessionRecord) -> SessionRecord:
        session.updated_at = now()
        data = self._load()
        data[session.id] = asdict(session)
        self._save(data)
        return session


def read_usage(log_path: Path, session: SessionRecord) -> None:
    """Fill the session's usage and pull requests from its stream-json log.

    The log holds every run of the session (start and each resume), each ending with a
    result event, so the totals are sums over the whole log.
    """
    totals = {"input": 0, "output": 0, "cache_read": 0, "cache_write": 0, "cost": 0.0}
    urls: dict[str, None] = dict.fromkeys(session.pull_request_urls)
    try:
        with log_path.open(errors="replace") as log:
            for line in log:
                urls.update(dict.fromkeys(PULL_REQUEST_URL.findall(line)))
                if '"type":"result"' not in line:
                    continue
                try:
                    event = json.loads(line)
                except json.JSONDecodeError:
                    continue
                usage = event.get("usage") or {}
                totals["input"] += int(usage.get("input_tokens") or 0)
                totals["output"] += int(usage.get("output_tokens") or 0)
                totals["cache_read"] += int(usage.get("cache_read_input_tokens") or 0)
                totals["cache_write"] += int(usage.get("cache_creation_input_tokens") or 0)
                totals["cost"] += float(event.get("total_cost_usd") or 0)
    except FileNotFoundError:
        return
    session.input_tokens = int(totals["input"])
    session.output_tokens = int(totals["output"])
    session.cache_read_tokens = int(totals["cache_read"])
    session.cache_write_tokens = int(totals["cache_write"])
    session.cost_usd = round(float(totals["cost"]), 6)
    session.pull_request_urls = list(urls)


def read_git(workdir: str, session: SessionRecord) -> None:
    """The repository and branch the session worked on."""

    def git(*args: str) -> str | None:
        try:
            result = subprocess.run(
                ["git", "-C", workdir, *args],
                check=False,
                capture_output=True,
                text=True,
                timeout=10,
            )
        except (OSError, subprocess.TimeoutExpired):
            return None
        return result.stdout.strip() or None if result.returncode == 0 else None

    if origin := git("remote", "get-url", "origin"):
        repository = re.sub(r"\.git$", "", origin)
        session.repositories = list(dict.fromkeys([*session.repositories, repository]))
    if (branch := git("rev-parse", "--abbrev-ref", "HEAD")) and branch != "HEAD":
        session.branches = list(dict.fromkeys([*session.branches, branch]))


async def publish(kind: str, raw: dict[str, Any]) -> None:
    """Write one entity to Port now. A failure is logged and never fails the caller.

    Port rejects entity writes made under an action run's event, so this opens its own.
    """
    try:
        await ocean.integration.port_app_config_handler.get_port_app_config(use_cache=False)
        async with event_context(EventType.HTTP_REQUEST, trigger_type="machine"):
            await ocean.register_raw(kind, [raw])
    except Exception as error:  # noqa: BLE001 - the catalog must never break a run
        logger.warning(f"Could not write the {kind} to Port's catalog: {error}")
