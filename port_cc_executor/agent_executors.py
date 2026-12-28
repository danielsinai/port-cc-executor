"""Actions that manage Claude Code agents from Port: create, update and archive."""

from __future__ import annotations

from port_ocean.context.ocean import ocean
from port_ocean.core.handlers.actions.abstract_executor import AbstractExecutor
from port_ocean.core.handlers.webhook.abstract_webhook_processor import (
    AbstractWebhookProcessor,
)
from port_ocean.core.models import IntegrationRun, WorkflowNodeRun

from port_cc_executor.catalog import AgentRecord, ObjectKind, now, publish
from port_cc_executor.config import agent_store
from port_cc_executor.settings import (
    AgentFields,
    ArchiveAgentInputs,
    CreateAgentInputs,
    UpdateAgentInputs,
)

AGENT_FIELDS = tuple(AgentFields.model_fields)


class _AgentExecutor(AbstractExecutor):
    WEBHOOK_PROCESSOR_CLASS: type[AbstractWebhookProcessor] | None = None
    ACTION_EXECUTION_IDENTITIES = ("actor", "service_account")

    async def is_close_to_rate_limit(self, run: IntegrationRun) -> bool:
        return False

    async def get_remaining_seconds_until_rate_limit(self, run: IntegrationRun) -> float:
        return 0.0

    async def _done(self, run: IntegrationRun, agent: AgentRecord, verb: str) -> None:
        await publish(ObjectKind.AGENT, agent.raw())
        if isinstance(run, WorkflowNodeRun):
            run.output = {"agentId": agent.id}
        await ocean.port_client.report_run_completed(
            run, True, f"{verb} Claude Code agent {agent.id}", status_label=f"Agent {verb.lower()}"
        )


class CreateClaudeAgentExecutor(_AgentExecutor):
    """Create an agent that factory stages select with their agentId setting."""

    ACTION_NAME = "create_claude_agent"
    ACTION_DESCRIPTION = "Create a Claude Code agent that factory stages can run on"
    ACTION_INPUTS = CreateAgentInputs

    async def execute(self, run: IntegrationRun) -> None:
        inputs = CreateAgentInputs.from_execution_properties(run.execution_properties)
        store = agent_store()
        agent = AgentRecord(
            id=store.new_id(inputs.name),
            name=inputs.name,
            **inputs.model_dump(include=set(AGENT_FIELDS)),
        )
        await self._done(run, store.put(agent), "Created")


class UpdateClaudeAgentExecutor(_AgentExecutor):
    """Change an agent. Empty fields are left as they are; an empty string clears one."""

    ACTION_NAME = "update_claude_agent"
    ACTION_DESCRIPTION = "Change a Claude Code agent"
    ACTION_INPUTS = UpdateAgentInputs

    async def execute(self, run: IntegrationRun) -> None:
        inputs = UpdateAgentInputs.from_execution_properties(run.execution_properties)
        store = agent_store()
        agent = store.get(inputs.agentId)
        if agent is None:
            raise ValueError(f"There is no Claude Code agent {inputs.agentId!r}")
        # A form sends every field: null means "leave it", and "" clears it.
        for name in ("name", *AGENT_FIELDS):
            value = getattr(inputs, name)
            if value is not None:
                setattr(agent, name, None if value == "" else value)
        agent.updated_at = now()
        await self._done(run, store.put(agent), "Updated")


class ArchiveClaudeAgentExecutor(_AgentExecutor):
    """Archive an agent: it stays in the catalog, and stages can no longer run on it."""

    ACTION_NAME = "archive_claude_agent"
    ACTION_DESCRIPTION = "Archive a Claude Code agent"
    ACTION_INPUTS = ArchiveAgentInputs

    async def execute(self, run: IntegrationRun) -> None:
        inputs = ArchiveAgentInputs.from_execution_properties(run.execution_properties)
        store = agent_store()
        agent = store.get(inputs.agentId)
        if agent is None:
            raise ValueError(f"There is no Claude Code agent {inputs.agentId!r}")
        agent.archived_at = agent.archived_at or now()
        agent.updated_at = now()
        await self._done(run, store.put(agent), "Archived")
