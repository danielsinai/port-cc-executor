import json
from pathlib import Path

from port_cc_executor.catalog import (
    DEFAULT_AGENT_ID,
    AgentRecord,
    AgentStore,
    SessionRecord,
    SessionStore,
    read_usage,
)


def _result(input_tokens: int, output_tokens: int, cost: float) -> str:
    return json.dumps(
        {
            "duration_ms": 10,
            "usage": {
                "input_tokens": input_tokens,
                "output_tokens": output_tokens,
                "cache_read_input_tokens": 100,
                "cache_creation_input_tokens": 10,
            },
            "total_cost_usd": cost,
            "type": "result",
        },
        separators=(",", ":"),
    )


def test_sums_usage_over_every_run_of_the_session(tmp_path: Path) -> None:
    log = tmp_path / "s.log"
    log.write_text(
        "\n".join(
            [
                '{"type":"assistant","message":"see https://github.com/acme/api/pull/42"}',
                _result(10, 5, 0.01),
                "not json",
                _result(20, 7, 0.02),
            ]
        )
    )
    session = SessionRecord(id="s", agent_id="a", title="t", workdir="/w")
    read_usage(log, session)
    assert (session.input_tokens, session.output_tokens) == (30, 12)
    assert (session.cache_read_tokens, session.cache_write_tokens) == (200, 20)
    assert session.cost_usd == 0.03
    assert session.pull_request_urls == ["https://github.com/acme/api/pull/42"]


def test_agents_get_unique_ids_and_a_default(tmp_path: Path) -> None:
    store = AgentStore(tmp_path / "agents.json")
    assert store.ensure_default().id == DEFAULT_AGENT_ID
    store.put(AgentRecord(id=store.new_id("Bug Fixer!"), name="Bug Fixer!"))
    assert store.new_id("bug fixer") == "bug-fixer-2"
    assert {agent.id for agent in store.all()} == {DEFAULT_AGENT_ID, "bug-fixer"}


def test_agent_and_session_raw_carry_provider_and_status(tmp_path: Path) -> None:
    agent = AgentRecord(id="a", name="A", archived_at="2026-12-28T10:00:00Z")
    assert agent.raw()["status"] == "archived"
    assert agent.raw()["provider"] == "claude_code"

    store = SessionStore(tmp_path / "sessions.json")
    session = store.put(
        SessionRecord(
            id="s",
            agent_id="a",
            title="t",
            workdir="/w",
            started_at="2026-12-28T10:00:00Z",
            ended_at="2026-12-28T10:01:30Z",
            status="ended",
        )
    )
    assert store.get("s") == session
    assert session.raw()["duration_seconds"] == 90
