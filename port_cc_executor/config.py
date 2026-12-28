"""The integration's own configuration, and the session manager built from it."""

from __future__ import annotations

import os
from functools import cache
from pathlib import Path

from port_ocean.context.ocean import ocean

from port_cc_executor.catalog import AgentStore, SessionStore
from port_cc_executor.sessions import DEFAULT_STATE_DIR, SessionManager


def allowed_workdir_roots() -> list[Path]:
    raw = str(ocean.integration_config.get("allowed_workdir_roots") or "")
    return [Path(root).expanduser().resolve() for root in raw.split(",") if root.strip()]


def resolve_workdir(workdir: str, roots: list[Path]) -> Path:
    """The stage's workdir, if it is inside one of the allowed roots.

    Line editors choose the workdir, so it is checked: the agent must not run in an
    arbitrary place on this machine.
    """
    path = Path(workdir).expanduser()
    if not path.is_absolute():
        raise ValueError(f"The workdir must be an absolute path, got {workdir!r}")
    resolved = path.resolve()
    if not any(resolved == root or resolved.is_relative_to(root) for root in roots):
        allowed = ", ".join(str(root) for root in roots) or "none configured"
        raise ValueError(f"The workdir {resolved} is not under an allowed root ({allowed})")
    return resolved


def state_dir() -> Path:
    return Path(os.environ.get("PORT_CC_EXECUTOR_HOME", DEFAULT_STATE_DIR)).expanduser()


@cache
def agent_store() -> AgentStore:
    return AgentStore(state_dir() / "agents.json")


@cache
def session_store() -> SessionStore:
    return SessionStore(state_dir() / "sessions.json")


@cache
def session_manager() -> SessionManager:
    config = ocean.integration_config
    return SessionManager(
        claude_path=str(config.get("claude_path") or "claude"),
        state_dir=state_dir(),
        max_concurrent=int(config.get("max_concurrent_sessions") or 2),
        use_api_key=bool(config.get("use_anthropic_api_key")),
    )
