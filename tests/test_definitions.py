from pathlib import Path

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
    assert names == {"start_claude_session", "cancel_claude_session"}


def test_spec_is_valid() -> None:
    spec = build_definitions(ClaudeCodeIntegration, ROOT)["spec"].to_json_dict()
    assert spec["type"] == "port-cc-executor"
