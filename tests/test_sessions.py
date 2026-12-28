import asyncio
import json
import os
import stat
from pathlib import Path

import pytest

from port_cc_executor.sessions import LaunchRequest, SessionError, SessionExit, SessionManager

# Stands in for claude: records its arguments and stdin, then exits or sleeps.
FAKE_CLAUDE = """#!/bin/sh
printf '%s\\n' "$@" > "$FAKE_OUT/args"
env > "$FAKE_OUT/env"
cat > "$FAKE_OUT/stdin"
[ -n "$MCP_FILE_CHECK" ] && cp "$MCP_FILE_CHECK" "$FAKE_OUT/mcp.json"
case "$FAKE_MODE" in
  sleep) sleep 30 ;;
  fail) echo "boom" ; exit 3 ;;
esac
echo '{"type":"result"}'
"""


@pytest.fixture
def fake_claude(tmp_path: Path) -> Path:
    path = tmp_path / "claude"
    path.write_text(FAKE_CLAUDE)
    path.chmod(path.stat().st_mode | stat.S_IEXEC)
    return path


@pytest.fixture
def manager(tmp_path: Path, fake_claude: Path) -> SessionManager:
    return SessionManager(str(fake_claude), tmp_path / "state", max_concurrent=1)


def _request(tmp_path: Path, mode: str = "ok", **overrides: object) -> LaunchRequest:
    fields: dict[str, object] = {
        "session_id": "s-1",
        "resume": False,
        "prompt": "Fix the bug",
        "workdir": tmp_path,
        "env": {"FAKE_OUT": str(tmp_path), "FAKE_MODE": mode},
    }
    fields.update(overrides)
    return LaunchRequest(**fields)  # type: ignore[arg-type]


async def _launch(manager: SessionManager, request: LaunchRequest) -> asyncio.Future[SessionExit]:
    done: asyncio.Future[SessionExit] = asyncio.get_running_loop().create_future()

    async def on_exit(result: SessionExit) -> None:
        done.set_result(result)

    await manager.launch(request, on_exit)
    return done


async def test_starts_a_new_session(manager: SessionManager, tmp_path: Path) -> None:
    result = await asyncio.wait_for(await _launch(manager, _request(tmp_path)), 10)

    assert result.returncode == 0 and not result.cancelled
    args = (tmp_path / "args").read_text().split("\n")
    assert args[args.index("--session-id") + 1] == "s-1"
    assert "--resume" not in args
    # The prompt goes on stdin, so it never shows in the process list.
    assert "Fix the bug" not in args
    assert (tmp_path / "stdin").read_text() == "Fix the bug"
    assert '{"type":"result"}' in result.log_tail
    assert not manager.is_running("s-1")


async def test_resumes_a_session(manager: SessionManager, tmp_path: Path) -> None:
    request = _request(
        tmp_path,
        resume=True,
        model="opus",
        max_turns=5,
        permission_mode="acceptEdits",
        allowed_tools=["Bash(git:*)"],
    )
    await asyncio.wait_for(await _launch(manager, request), 10)

    args = (tmp_path / "args").read_text().split("\n")
    assert args[args.index("--resume") + 1] == "s-1"
    assert args[args.index("--model") + 1] == "opus"
    assert args[args.index("--max-turns") + 1] == "5"
    assert args[args.index("--permission-mode") + 1] == "acceptEdits"
    assert args[args.index("--allowedTools") + 1] == "Bash(git:*)"


async def test_writes_a_private_mcp_config_and_removes_it(
    manager: SessionManager, tmp_path: Path
) -> None:
    mcp_path = tmp_path / "state" / "sessions" / "s-1.mcp.json"
    request = _request(
        tmp_path,
        mcp_url="https://mcp.example/v1",
        mcp_authorization="Bearer secret",
        env={"FAKE_OUT": str(tmp_path), "FAKE_MODE": "ok", "MCP_FILE_CHECK": str(mcp_path)},
    )
    done = await _launch(manager, request)
    assert stat.S_IMODE(os.stat(mcp_path).st_mode) == 0o600
    await asyncio.wait_for(done, 10)

    seen = json.loads((tmp_path / "mcp.json").read_text())
    assert seen["mcpServers"]["port"] == {
        "type": "http",
        "url": "https://mcp.example/v1",
        "headers": {"Authorization": "Bearer secret"},
    }
    args = (tmp_path / "args").read_text().split("\n")
    assert "mcp__port" in args[args.index("--allowedTools") + 1]
    assert not mcp_path.exists()


async def test_reports_a_crash(manager: SessionManager, tmp_path: Path) -> None:
    result = await asyncio.wait_for(await _launch(manager, _request(tmp_path, "fail")), 10)
    assert result.returncode == 3
    assert "boom" in result.log_tail


async def test_cancels_a_running_session(manager: SessionManager, tmp_path: Path) -> None:
    done = await _launch(manager, _request(tmp_path, "sleep"))
    assert manager.is_running("s-1")

    assert await manager.cancel("s-1")
    result = await asyncio.wait_for(done, 10)
    assert result.cancelled
    assert not await manager.cancel("s-1")


async def test_refuses_a_second_run_of_the_same_session(
    manager: SessionManager, tmp_path: Path
) -> None:
    done = await _launch(manager, _request(tmp_path, "sleep"))
    with pytest.raises(SessionError, match="still running"):
        await manager.launch(_request(tmp_path), lambda _: asyncio.sleep(0))
    await manager.cancel("s-1")
    await asyncio.wait_for(done, 10)


async def test_limits_concurrent_sessions(manager: SessionManager, tmp_path: Path) -> None:
    done = await _launch(manager, _request(tmp_path, "sleep"))
    with pytest.raises(SessionError, match="already running"):
        await manager.launch(_request(tmp_path, session_id="s-2"), lambda _: asyncio.sleep(0))
    await manager.cancel("s-1")
    await asyncio.wait_for(done, 10)


async def test_rejects_a_missing_binary(tmp_path: Path) -> None:
    manager = SessionManager(str(tmp_path / "nope"), tmp_path / "state")
    with pytest.raises(SessionError, match="Could not run"):
        await manager.launch(_request(tmp_path), lambda _: asyncio.sleep(0))


async def test_uses_the_claude_login_not_an_api_key(
    manager: SessionManager, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test")
    monkeypatch.setenv("CLAUDECODE", "1")
    await asyncio.wait_for(await _launch(manager, _request(tmp_path)), 10)

    env = (tmp_path / "env").read_text()
    assert "ANTHROPIC_API_KEY" not in env
    assert "CLAUDECODE" not in env


async def test_keeps_the_api_key_when_configured(
    tmp_path: Path, fake_claude: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test")
    manager = SessionManager(str(fake_claude), tmp_path / "state", use_api_key=True)
    await asyncio.wait_for(await _launch(manager, _request(tmp_path)), 10)

    assert "ANTHROPIC_API_KEY=sk-test" in (tmp_path / "env").read_text()
