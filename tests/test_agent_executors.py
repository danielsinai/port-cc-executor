from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from port_cc_executor import agent_executors
from port_cc_executor.catalog import AgentRecord, AgentStore


class _Run:
    def __init__(self, properties: dict[str, Any]) -> None:
        self.execution_properties = properties


@pytest.fixture
def store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> AgentStore:
    agents = AgentStore(tmp_path / "agents.json")
    monkeypatch.setattr(agent_executors, "agent_store", lambda: agents)
    published: list[dict[str, Any]] = []

    async def publish(kind: str, raw: dict[str, Any]) -> None:
        published.append(raw)

    async def completed(run: Any, success: bool, *args: Any, **kwargs: Any) -> None:
        assert success

    monkeypatch.setattr(agent_executors, "publish", publish)
    monkeypatch.setattr(
        agent_executors,
        "ocean",
        SimpleNamespace(port_client=SimpleNamespace(report_run_completed=completed)),
    )
    return agents


async def test_creates_an_agent(store: AgentStore) -> None:
    await agent_executors.CreateClaudeAgentExecutor().execute(
        _Run({"name": "Bug fixer", "model": "opus", "allowedTools": "Bash(git:*)"})  # type: ignore[arg-type]
    )
    agent = store.get("bug-fixer")
    assert agent is not None
    assert (agent.model, agent.allowedTools) == ("opus", "Bash(git:*)")


async def test_update_keeps_blank_fields_and_clears_empty_strings(store: AgentStore) -> None:
    store.put(AgentRecord(id="a", name="A", model="opus", instructions="Be brief", maxTurns=5))
    await agent_executors.UpdateClaudeAgentExecutor().execute(
        _Run({"agentId": "a", "model": "sonnet", "instructions": "", "maxTurns": None})  # type: ignore[arg-type]
    )
    agent = store.get("a")
    assert agent is not None
    assert (agent.model, agent.instructions, agent.maxTurns) == ("sonnet", None, 5)


async def test_archives_an_agent(store: AgentStore) -> None:
    store.put(AgentRecord(id="a", name="A"))
    await agent_executors.ArchiveClaudeAgentExecutor().execute(_Run({"agentId": "a"}))  # type: ignore[arg-type]
    agent = store.get("a")
    assert agent is not None and agent.status == "archived"
