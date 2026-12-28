"""Runs Claude Code sessions as background processes on this machine.

A session is one `claude -p` process. It starts in the background and the action that
started it returns at once: the agent reports to the factory by itself while it works.
Each session leaves files under the state directory: the process id, the log, and (for
the length of the run) its MCP config. Cancel works from the process id file, so it
still works after the integration restarts.
"""

from __future__ import annotations

import asyncio
import json
import os
import signal
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path

from loguru import logger

DEFAULT_STATE_DIR = Path.home() / ".port-cc-executor"
LOG_TAIL_BYTES = 4000
# Set when the integration itself runs inside a Claude Code session. A child claude that
# inherits them would act as a nested session of that one.
PARENT_SESSION_ENV = (
    "CLAUDECODE",
    "CLAUDE_PID",
    "CLAUDE_CODE_ENTRYPOINT",
    "CLAUDE_CODE_EXECPATH",
    "CLAUDE_CODE_SESSION_ID",
    "CLAUDE_CODE_CHILD_SESSION",
    "CLAUDE_CODE_CHILD_NOTES_DIR",
    "CLAUDE_CODE_SESSION_ATTENDED",
    "CLAUDE_CODE_MESSAGING_SOCKET",
    "CLAUDE_CODE_MESSAGING_TOKEN",
)
# Claude Code prefers these to your `claude` login. Dropped unless the integration is
# configured to bill an API key, so sessions run on your subscription like your terminal.
API_KEY_ENV = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN")


class SessionError(Exception):
    """A session can't be started, resumed or found."""


@dataclass(frozen=True)
class LaunchRequest:
    session_id: str
    resume: bool
    prompt: str
    workdir: Path
    model: str | None = None
    permission_mode: str | None = None
    allowed_tools: list[str] = field(default_factory=list)
    max_turns: int | None = None
    append_system_prompt: str | None = None
    # Port MCP: the URL and the Authorization header value of the run's identity.
    mcp_url: str | None = None
    mcp_authorization: str | None = None
    env: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class SessionExit:
    session_id: str
    returncode: int
    cancelled: bool
    log_tail: str


ExitHandler = Callable[[SessionExit], Awaitable[None]]


class SessionManager:
    def __init__(
        self,
        claude_path: str = "claude",
        state_dir: Path = DEFAULT_STATE_DIR,
        max_concurrent: int = 2,
        use_api_key: bool = False,
    ) -> None:
        self._claude_path = claude_path
        self._state_dir = state_dir
        self._max_concurrent = max_concurrent
        self._use_api_key = use_api_key
        self._processes: dict[str, asyncio.subprocess.Process] = {}
        self._cancelled: set[str] = set()
        self._watchers: set[asyncio.Task[None]] = set()

    # Files of a session -------------------------------------------------------------

    def _dir(self) -> Path:
        path = self._state_dir / "sessions"
        path.mkdir(parents=True, exist_ok=True, mode=0o700)
        return path

    def log_path(self, session_id: str) -> Path:
        return self._dir() / f"{_safe(session_id)}.log"

    def _pid_path(self, session_id: str) -> Path:
        return self._dir() / f"{_safe(session_id)}.pid"

    def _mcp_path(self, session_id: str) -> Path:
        return self._dir() / f"{_safe(session_id)}.mcp.json"

    # Queries ------------------------------------------------------------------------

    def running_count(self) -> int:
        return sum(1 for process in self._processes.values() if process.returncode is None)

    def is_running(self, session_id: str) -> bool:
        process = self._processes.get(session_id)
        if process is not None:
            return process.returncode is None
        pid = self._read_pid(session_id)
        return pid is not None and _alive(pid)

    def command(self, request: LaunchRequest) -> list[str]:
        """The claude command line of a session. The prompt goes on stdin, not here."""
        command = [self._claude_path, "-p", "--output-format", "stream-json", "--verbose"]
        if request.resume:
            command += ["--resume", request.session_id]
        else:
            command += ["--session-id", request.session_id]
        if request.model:
            command += ["--model", request.model]
        if request.permission_mode:
            command += ["--permission-mode", request.permission_mode]
        if request.max_turns:
            command += ["--max-turns", str(request.max_turns)]
        allowed = list(request.allowed_tools)
        if request.mcp_url:
            command += ["--mcp-config", str(self._mcp_path(request.session_id))]
            allowed.append("mcp__port")
        if allowed:
            command += ["--allowedTools", ",".join(allowed)]
        if request.append_system_prompt:
            command += ["--append-system-prompt", request.append_system_prompt]
        return command

    # Actions ------------------------------------------------------------------------

    async def launch(self, request: LaunchRequest, on_exit: ExitHandler) -> None:
        """Start the session in the background. Returns once the process is running."""
        if self.is_running(request.session_id):
            raise SessionError(f"Session {request.session_id} is still running")
        if self.running_count() >= self._max_concurrent:
            raise SessionError(
                f"{self._max_concurrent} Claude sessions are already running on this machine"
            )
        if not request.workdir.is_dir():
            raise SessionError(f"The workdir {request.workdir} does not exist")

        if request.mcp_url:
            self._write_mcp_config(request)
        log = self.log_path(request.session_id).open("ab")
        try:
            process = await asyncio.create_subprocess_exec(
                *self.command(request),
                cwd=request.workdir,
                env=self._env(request),
                stdin=asyncio.subprocess.PIPE,
                stdout=log,
                stderr=asyncio.subprocess.STDOUT,
                # Its own process group, so cancel stops the tools it started too.
                start_new_session=True,
            )
        except FileNotFoundError as error:
            log.close()
            self._remove_mcp_config(request.session_id)
            raise SessionError(f"Could not run {self._claude_path}: {error}") from error

        assert process.stdin is not None
        process.stdin.write(request.prompt.encode())
        await process.stdin.drain()
        process.stdin.close()

        self._processes[request.session_id] = process
        self._pid_path(request.session_id).write_text(str(process.pid))
        logger.info(
            "Started Claude session",
            session_id=request.session_id,
            resume=request.resume,
            pid=process.pid,
            workdir=str(request.workdir),
        )
        watcher = asyncio.create_task(self._watch(request.session_id, process, log, on_exit))
        self._watchers.add(watcher)
        watcher.add_done_callback(self._watchers.discard)

    async def cancel(self, session_id: str) -> bool:
        """Stop the session and the tools it started. False when it isn't running."""
        process = self._processes.get(session_id)
        pid = process.pid if process is not None else self._read_pid(session_id)
        if pid is None or not _alive(pid):
            return False
        self._cancelled.add(session_id)
        _signal_group(pid, signal.SIGTERM)
        for _ in range(50):
            if not _alive(pid):
                break
            await asyncio.sleep(0.1)
        else:
            _signal_group(pid, signal.SIGKILL)
        logger.info("Cancelled Claude session", session_id=session_id, pid=pid)
        return True

    # Internals ----------------------------------------------------------------------

    async def _watch(
        self,
        session_id: str,
        process: asyncio.subprocess.Process,
        log: object,
        on_exit: ExitHandler,
    ) -> None:
        returncode = await process.wait()
        close = getattr(log, "close", None)
        if close:
            close()
        self._remove_mcp_config(session_id)
        self._pid_path(session_id).unlink(missing_ok=True)
        self._processes.pop(session_id, None)
        cancelled = session_id in self._cancelled
        self._cancelled.discard(session_id)
        logger.info(
            "Claude session ended",
            session_id=session_id,
            returncode=returncode,
            cancelled=cancelled,
        )
        try:
            await on_exit(SessionExit(session_id, returncode, cancelled, self._tail(session_id)))
        except Exception:  # noqa: BLE001 - a failed report must not kill the watcher
            logger.exception("Handling the end of a Claude session failed", session_id=session_id)

    def _env(self, request: LaunchRequest) -> dict[str, str]:
        dropped = PARENT_SESSION_ENV if self._use_api_key else PARENT_SESSION_ENV + API_KEY_ENV
        env = {k: v for k, v in os.environ.items() if k not in dropped}
        return {**env, **request.env}

    def _write_mcp_config(self, request: LaunchRequest) -> None:
        server: dict[str, object] = {"type": "http", "url": request.mcp_url}
        if request.mcp_authorization:
            server["headers"] = {"Authorization": request.mcp_authorization}
        path = self._mcp_path(request.session_id)
        # Holds the run's token: readable by this user only, and removed when the run ends.
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as file:
            json.dump({"mcpServers": {"port": server}}, file)

    def _remove_mcp_config(self, session_id: str) -> None:
        self._mcp_path(session_id).unlink(missing_ok=True)

    def _read_pid(self, session_id: str) -> int | None:
        try:
            return int(self._pid_path(session_id).read_text().strip())
        except (FileNotFoundError, ValueError):
            return None

    def _tail(self, session_id: str) -> str:
        try:
            with self.log_path(session_id).open("rb") as file:
                file.seek(0, os.SEEK_END)
                file.seek(max(0, file.tell() - LOG_TAIL_BYTES))
                return file.read().decode(errors="replace")
        except FileNotFoundError:
            return ""


def _safe(session_id: str) -> str:
    return "".join(c if c.isalnum() or c in "-_" else "_" for c in session_id)


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _signal_group(pid: int, sig: signal.Signals) -> None:
    try:
        os.killpg(os.getpgid(pid), sig)
    except ProcessLookupError:
        pass
