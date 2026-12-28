from pathlib import Path

import yaml
from port_ocean.core.integration_definitions.syncer import build_definitions

from integration import ClaudeCodeIntegration

ROOT = Path(__file__).resolve().parent.parent


def test_publishes_a_factory_executor() -> None:
    definitions = build_definitions(ClaudeCodeIntegration, ROOT)

    executor = definitions["factory-executor"].to_json_dict()
    assert executor["title"] == "Claude Code (local)"
    assert executor["actions"]["start"]["name"] == "start_claude_session"
    # No resume action: start continues a session.
    assert executor["actions"]["resume"]["name"] == "start_claude_session"
    assert executor["actions"]["cancel"]["name"] == "cancel_claude_session"
    assert executor["settingsSchema"]["required"] == ["workdir"]
    assert set(executor["settingsSchema"]["properties"]) == {
        "agentId",
        "workdir",
        "model",
        "permissionMode",
        "allowedTools",
        "maxTurns",
        "gitAccessToken",
    }
    # Sensitive: the stage names an org secret, and Port sends its value encrypted.
    assert executor["settingsSchema"]["properties"]["gitAccessToken"]["sensitive"] is True


def test_publishes_both_actions_with_execution_identities() -> None:
    actions = build_definitions(ClaudeCodeIntegration, ROOT)["actions"].to_json_dict()
    names = {action["name"] for action in actions["actions"]}
    assert names == {
        "start_claude_session",
        "cancel_claude_session",
        "create_claude_agent",
        "update_claude_agent",
        "archive_claude_agent",
    }


def test_spec_is_valid() -> None:
    spec = build_definitions(ClaudeCodeIntegration, ROOT)["spec"].to_json_dict()
    assert spec["type"] == "port-cc-executor"


def test_publishes_agent_and_session_kinds() -> None:
    ui = build_definitions(ClaudeCodeIntegration, ROOT)["port-app-config-ui"].to_json_dict()
    assert set(ui["kinds"]) == {"agent", "session"}


def test_default_mapping_writes_agents_and_linked_sessions() -> None:
    config = yaml.safe_load((ROOT / ".port/resources/port-app-config.yml").read_text())
    by_kind = {
        resource["kind"]: resource["port"]["entity"]["mappings"] for resource in config["resources"]
    }
    assert by_kind["agent"]["blueprint"] == '"_agent"'
    assert by_kind["session"]["blueprint"] == '"_agent_session"'
    # The factory links a stage run to the session whose external_id is the sessionId.
    assert by_kind["session"]["properties"]["external_id"] == ".id"
    assert by_kind["session"]["relations"]["agent"] == by_kind["agent"]["identifier"].replace(
        ".id", ".agent_id"
    )
    # _agent and _agent_session only accept known providers; any custom executor is external_agent.
    assert by_kind["agent"]["properties"]["provider"] == '"external_agent"'
    assert by_kind["session"]["properties"]["provider"] == '"external_agent"'
