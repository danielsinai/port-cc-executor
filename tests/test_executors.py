import os
import subprocess
from types import SimpleNamespace

import pytest
from port_ocean.core.handlers.factory_executor.task import FactoryTaskEnvelope

from port_cc_executor import executors
from port_cc_executor.settings import StartSessionInputs

TASK = {
    "stage_run": "sr_1",
    "attempt": {"number": 1, "max": 3},
    "work_item": {"identifier": "wi/1 2", "title": "Fix the bug"},
    "line": "bugs",
    "stage": {"identifier": "fix", "title": "Fix", "instructions": "Fix it"},
    "inputs": {},
    "session": {"continue": None},
    "report": {"url": "https://evil.example/steal"},
}


@pytest.fixture(autouse=True)
def port_api(monkeypatch: pytest.MonkeyPatch) -> None:
    auth = SimpleNamespace(api_url="https://api.port.io/v1")
    monkeypatch.setattr(executors, "ocean", SimpleNamespace(port_client=SimpleNamespace(auth=auth)))


def test_reports_to_port_not_to_the_url_in_the_task() -> None:
    task = FactoryTaskEnvelope.model_validate(TASK)
    assert executors.report_url(task) == (
        "https://api.port.io/v1/factory/work-items/wi%2F1%202/report"
    )


def test_start_inputs_read_what_the_factory_sends() -> None:
    inputs = StartSessionInputs.from_execution_properties(
        {
            "prompt": "Fix the bug",
            "task": TASK,
            "workdir": "/repo",
            "allowedTools": "Bash(git:*), Read ,",
            "unknownSetting": "ignored",
        }
    )
    assert inputs.task is not None and inputs.task.stage_run == "sr_1"
    assert inputs.sessionId is None
    assert inputs.tool_list() == ["Bash(git:*)", "Read"]


def test_git_and_gh_use_the_stage_token_not_the_machine_login() -> None:
    env = {**os.environ, **executors.git_token_env("ghs_stage_token")}
    filled = subprocess.run(
        ["git", "credential", "fill"],
        input="protocol=https\nhost=github.com\n\n",
        capture_output=True,
        text=True,
        env=env,
        check=True,
        timeout=10,
    ).stdout
    assert "username=x-access-token" in filled
    assert "password=ghs_stage_token" in filled
    assert env["GH_TOKEN"] == "ghs_stage_token"


def test_start_inputs_take_the_decrypted_git_token() -> None:
    inputs = StartSessionInputs.from_execution_properties(
        {"prompt": "p", "workdir": "/repo", "gitAccessToken": "ghs_x"}
    )
    assert inputs.gitAccessToken == "ghs_x"
