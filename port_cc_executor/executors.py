"""The actions the factory calls: start (also resume) and cancel a Claude Code session."""

from __future__ import annotations

import asyncio
import uuid
from typing import Any
from urllib.parse import quote

import httpx
from loguru import logger
from port_ocean.context.ocean import ocean
from port_ocean.core.handlers.actions.abstract_executor import AbstractExecutor
from port_ocean.core.handlers.actions.utils import get_run_access_token
from port_ocean.core.handlers.factory_executor.task import FactoryTaskEnvelope
from port_ocean.core.handlers.webhook.abstract_webhook_processor import (
    AbstractWebhookProcessor,
)
from port_ocean.core.models import IntegrationRun, WorkflowNodeRun

from port_cc_executor.config import allowed_workdir_roots, resolve_workdir, session_manager
from port_cc_executor.sessions import LaunchRequest, SessionError, SessionExit
from port_cc_executor.settings import CancelSessionInputs, StartSessionInputs

DEFAULT_PERMISSION_MODE = "acceptEdits"
REASON_LIMIT = 1500
BUSY_RETRY_DELAYS = (0.5, 1.0, 2.0, 4.0, 8.0)

HTTP_REPORT_PROMPT = """\
You run headless as a Port Software Factory executor; nobody watches this terminal.
Report to the factory over HTTP with curl, as your instructions say, but always to
$PORT_REPORT_URL, whatever URL the instructions name:
  curl -sS -X POST "$PORT_REPORT_URL" -H "Authorization: $PORT_AUTHORIZATION" \\
    -H "Content-Type: application/json" -d '{"stage_run": "'"$PORT_STAGE_RUN"'", ...}'
$PORT_REPORT_URL, $PORT_AUTHORIZATION and $PORT_STAGE_RUN are already set. A 409 with
"busy" means retry in a few seconds. Never print $PORT_AUTHORIZATION, and never write it
to a file."""


GIT_TOKEN_PROMPT = """\
git and gh authenticate to GitHub with $GH_TOKEN, a token for this session. Never print
it, never write it to a file, and never put it in a remote URL."""


def git_token_env(token: str) -> dict[str, str]:
    """Make git and gh in the session use the token, not the machine's GitHub login.

    gh reads GH_TOKEN. For git, the empty helper drops the helpers in the user's git config
    (such as the keychain), then the next one answers with the token. The token stays in
    the environment of the session's processes and is never written to disk.
    """
    return {
        "GH_TOKEN": token,
        "GITHUB_TOKEN": token,
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_CONFIG_COUNT": "2",
        "GIT_CONFIG_KEY_0": "credential.helper",
        "GIT_CONFIG_VALUE_0": "",
        "GIT_CONFIG_KEY_1": "credential.helper",
        "GIT_CONFIG_VALUE_1": (
            '!f() { test "$1" = get && echo username=x-access-token && '
            'echo "password=$GH_TOKEN"; }; f'
        ),
    }


def report_url(task: FactoryTaskEnvelope) -> str:
    """Where to report the work item, on Port's API.

    Not ``task.report.url``: it arrives as a run input, so it must never receive the
    integration's credentials.
    """
    work_item = quote(task.work_item.identifier, safe="")
    return f"{ocean.port_client.auth.api_url}/factory/work-items/{work_item}/report"


class _ClaudeExecutor(AbstractExecutor):
    WEBHOOK_PROCESSOR_CLASS: type[AbstractWebhookProcessor] | None = None
    ACTION_EXECUTION_IDENTITIES = ("actor", "service_account")

    async def _get_partition_key(self, run: IntegrationRun) -> str | None:
        # Runs of one session (resume, cancel) go one at a time.
        session_id = run.execution_properties.get("sessionId")
        return str(session_id) if session_id else None

    async def is_close_to_rate_limit(self, run: IntegrationRun) -> bool:
        return False

    async def get_remaining_seconds_until_rate_limit(self, run: IntegrationRun) -> float:
        return 0.0


class StartClaudeSessionExecutor(_ClaudeExecutor):
    """Starts a Claude Code session, or continues one when sessionId is set.

    Returns as soon as the process runs: the agent reports to the factory by itself,
    and this run's output carries the sessionId the factory resumes and cancels with.
    """

    ACTION_NAME = "start_claude_session"
    ACTION_DESCRIPTION = "Start or continue a Claude Code session on the integration's machine"
    ACTION_INPUTS = StartSessionInputs

    async def execute(self, run: IntegrationRun) -> None:
        inputs = StartSessionInputs.from_execution_properties(run.execution_properties)
        workdir = resolve_workdir(inputs.workdir, allowed_workdir_roots())
        task = inputs.task

        resume = bool(inputs.sessionId)
        session_id = inputs.sessionId or str(uuid.uuid4())

        access_token = get_run_access_token(run)
        env: dict[str, str] = {}
        append_system_prompt = None
        mcp_url = mcp_authorization = None
        if access_token:
            # The stage has an execution identity: the agent reports through Port MCP,
            # as that identity.
            if not ocean.config.port.mcp_url:
                raise SessionError("The run has an execution identity, but no Port MCP URL")
            mcp_url = str(ocean.config.port.mcp_url)
            mcp_authorization = f"Bearer {access_token}"
        elif task:
            # No identity: the agent reports over HTTP with the integration's credentials.
            env = {
                "PORT_REPORT_URL": report_url(task),
                "PORT_AUTHORIZATION": await ocean.port_client.auth.token,
                "PORT_STAGE_RUN": task.stage_run,
                "PORT_API_URL": ocean.port_client.auth.api_url,
            }
            append_system_prompt = HTTP_REPORT_PROMPT

        if inputs.gitAccessToken:
            env |= git_token_env(inputs.gitAccessToken)
            append_system_prompt = "\n\n".join(
                part for part in (append_system_prompt, GIT_TOKEN_PROMPT) if part
            )

        request = LaunchRequest(
            session_id=session_id,
            resume=resume,
            prompt=inputs.prompt,
            workdir=workdir,
            model=inputs.model,
            permission_mode=inputs.permissionMode or DEFAULT_PERMISSION_MODE,
            allowed_tools=inputs.tool_list(),
            max_turns=inputs.maxTurns,
            append_system_prompt=append_system_prompt,
            mcp_url=mcp_url,
            mcp_authorization=mcp_authorization,
            env=env,
        )
        manager = session_manager()
        await manager.launch(request, _report_failure_on_exit(task))

        verb = "Resumed" if resume else "Started"
        await ocean.port_client.post_run_log(
            run,
            f"{verb} Claude Code session {session_id} in {workdir}. "
            f"Log: {manager.log_path(session_id)}",
            should_raise=False,
        )
        _set_output(run, {"dispatched": True, "sessionId": session_id})
        await ocean.port_client.report_run_completed(
            run,
            True,
            f"{verb} Claude Code session {session_id}",
            status_label="Session dispatched",
        )


class CancelClaudeSessionExecutor(_ClaudeExecutor):
    ACTION_NAME = "cancel_claude_session"
    ACTION_DESCRIPTION = "Stop a Claude Code session running on the integration's machine"
    ACTION_INPUTS = CancelSessionInputs

    async def execute(self, run: IntegrationRun) -> None:
        inputs = CancelSessionInputs.from_execution_properties(run.execution_properties)
        stopped = await session_manager().cancel(inputs.sessionId)
        message = (
            f"Stopped Claude Code session {inputs.sessionId}"
            if stopped
            else f"Claude Code session {inputs.sessionId} was not running"
        )
        _set_output(run, {"sessionId": inputs.sessionId, "stopped": stopped})
        await ocean.port_client.report_run_completed(run, True, message)


def _set_output(run: IntegrationRun, output: dict[str, Any]) -> None:
    # The factory runs actions as workflow nodes, the only runs with an output.
    if isinstance(run, WorkflowNodeRun):
        run.output = output


async def report_work_item(task: FactoryTaskEnvelope, body: dict[str, Any]) -> httpx.Response:
    """Report to the factory as the integration, retrying while the work item is busy."""
    payload = {"stage_run": task.stage_run, **body}
    for delay in (*BUSY_RETRY_DELAYS, None):
        response = await ocean.port_client.client.post(
            report_url(task),
            json=payload,
            headers=await ocean.port_client.auth.headers(),
            extensions={"retryable": True},
        )
        busy = response.status_code == httpx.codes.CONFLICT and "busy" in response.text
        if not busy or delay is None:
            return response
        await asyncio.sleep(delay)
    raise AssertionError("unreachable")


def _report_failure_on_exit(task: FactoryTaskEnvelope | None) -> Any:
    """When claude crashes, tell the factory, so the stage fails now and not at its deadline.

    A clean exit is left alone: the agent has reported its outcome by itself, and the
    factory flags a try that ended without one.
    """

    async def on_exit(result: SessionExit) -> None:
        if result.cancelled or result.returncode == 0 or task is None:
            return
        tail = result.log_tail.strip()[-REASON_LIMIT:]
        response = await report_work_item(
            task,
            {
                "outcome": "failed",
                "reason": f"Claude Code exited with code {result.returncode}.\n{tail}".strip(),
            },
        )
        # 409: the try is already closed, for example the agent reported before crashing.
        if response.is_error and response.status_code != httpx.codes.CONFLICT:
            logger.warning(
                "Reporting the failed Claude session to the factory failed",
                session_id=result.session_id,
                status=response.status_code,
                body=response.text[:500],
            )

    return on_exit
