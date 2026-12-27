"""The actions the factory calls: start (also resume) and cancel a Claude Code session."""

from __future__ import annotations

import uuid
from typing import Any

import httpx
from loguru import logger
from port_ocean.context.ocean import ocean
from port_ocean.core.handlers.actions.abstract_executor import AbstractExecutor
from port_ocean.core.handlers.actions.utils import get_run_access_token
from port_ocean.core.handlers.webhook.abstract_webhook_processor import (
    AbstractWebhookProcessor,
)
from port_ocean.core.models import IntegrationRun, WorkflowNodeRun

from port_cc_executor.config import allowed_workdir_roots, resolve_workdir, session_manager
from port_cc_executor.sessions import LaunchRequest, SessionError, SessionExit
from port_cc_executor.settings import CancelSessionInputs, StartSessionInputs

DEFAULT_PERMISSION_MODE = "acceptEdits"
REASON_LIMIT = 1500

HTTP_REPORT_PROMPT = """\
You run headless as a Port Software Factory executor; nobody watches this terminal.
Report to the factory over HTTP, as your instructions say, with curl:
  curl -sS -X POST "$PORT_REPORT_URL" -H "Authorization: $PORT_AUTHORIZATION" \\
    -H "Content-Type: application/json" -d '{"stage_run": "'"$PORT_STAGE_RUN"'", ...}'
$PORT_REPORT_URL, $PORT_AUTHORIZATION and $PORT_STAGE_RUN are already set. Never print
$PORT_AUTHORIZATION, and never write it to a file."""


class _ClaudeExecutor(AbstractExecutor):
    WEBHOOK_PROCESSOR_CLASS: type[AbstractWebhookProcessor] | None = None
    ACTION_EXECUTION_IDENTITIES = ("actor", "service_account")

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
        task = inputs.task or {}
        report = task.get("report") or {}
        stage_run = task.get("stage_run")

        resume = bool(inputs.sessionId)
        session_id = inputs.sessionId or str(uuid.uuid4())

        access_token = get_run_access_token(run)
        env: dict[str, str] = {}
        append_system_prompt = None
        mcp_url = mcp_authorization = None
        if access_token:
            # The stage has an execution identity: the agent reports through Port MCP,
            # as that identity.
            mcp_url = str(ocean.config.port.mcp_url) if ocean.config.port.mcp_url else None
            mcp_authorization = f"Bearer {access_token}"
            if mcp_url is None:
                raise SessionError("The run has an execution identity, but no Port MCP URL")
        elif report.get("url"):
            # No identity: the agent reports over HTTP with the integration's credentials.
            env = {
                "PORT_REPORT_URL": str(report["url"]),
                "PORT_AUTHORIZATION": await ocean.port_client.auth.token,
                "PORT_STAGE_RUN": str(stage_run or ""),
                "PORT_API_URL": ocean.port_client.auth.api_url,
            }
            append_system_prompt = HTTP_REPORT_PROMPT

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
        await manager.launch(request, _report_failure_on_exit(stage_run, report.get("url")))

        verb = "Resumed" if resume else "Started"
        await ocean.port_client.post_run_log(
            run,
            f"{verb} Claude Code session {session_id} in {workdir}. "
            f"Log: {manager.log_path(session_id)}",
            should_raise=False,
        )
        _set_output(run, {"sessionId": session_id})
        await ocean.port_client.report_run_completed(
            run, True, f"{verb} Claude Code session {session_id}", status_label="Session started"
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


def _report_failure_on_exit(stage_run: str | None, report_url: str | None) -> Any:
    """When claude crashes, tell the factory, so the stage fails now and not at its deadline.

    A clean exit is left alone: the agent has reported its outcome by itself, and the
    factory flags a try that ended without one.
    """

    async def on_exit(result: SessionExit) -> None:
        if result.cancelled or result.returncode == 0 or not (stage_run and report_url):
            return
        tail = result.log_tail.strip()[-REASON_LIMIT:]
        body = {
            "stage_run": stage_run,
            "outcome": "failed",
            "reason": f"Claude Code exited with code {result.returncode}.\n{tail}".strip(),
        }
        async with httpx.AsyncClient(timeout=30) as client:
            response = await client.post(
                report_url,
                json=body,
                headers={"Authorization": await ocean.port_client.auth.token},
            )
        if response.is_error:
            logger.warning(
                "Reporting the failed Claude session to the factory failed",
                session_id=result.session_id,
                status=response.status_code,
                body=response.text[:500],
            )

    return on_exit
