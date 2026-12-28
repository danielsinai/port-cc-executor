from typing import ClassVar, Literal

from port_ocean.core.handlers.actions.abstract_executor import AbstractExecutor
from port_ocean.core.handlers.factory_executor.models import FactoryExecutor
from port_ocean.core.handlers.port_app_config.api import APIPortAppConfig
from port_ocean.core.handlers.port_app_config.models import (
    PortAppConfig,
    ResourceConfig,
    Selector,
)
from port_ocean.core.integrations.base import BaseIntegration
from pydantic.v1 import Field

from port_cc_executor.agent_executors import (
    ArchiveClaudeAgentExecutor,
    CreateClaudeAgentExecutor,
    UpdateClaudeAgentExecutor,
)
from port_cc_executor.executors import CancelClaudeSessionExecutor, StartClaudeSessionExecutor
from port_cc_executor.settings import ClaudeStageSettings

INSTRUCTIONS = """\
You are Claude Code, running headless on a developer's machine inside the stage's working \
directory. Nobody can answer a permission prompt: if a tool you need is denied, report \
needs_info and say which tool to allow. Commit your work on a branch; never push to the \
default branch."""


class AgentResourceConfig(ResourceConfig):
    kind: Literal["agent"] = Field(title="Agent", description="Claude Code agents")
    selector: Selector = Field(title="Agent selector", description="Which agents to sync")


class SessionResourceConfig(ResourceConfig):
    kind: Literal["session"] = Field(title="Session", description="Claude Code sessions")
    selector: Selector = Field(title="Session selector", description="Which sessions to sync")


class ClaudeCodePortAppConfig(PortAppConfig):
    resources: list[AgentResourceConfig | SessionResourceConfig] = Field(  # type: ignore[assignment]
        default_factory=list, title="Resources", description="Agents and sessions to sync"
    )


class ClaudeCodeIntegration(BaseIntegration):
    class AppConfigHandlerClass(APIPortAppConfig):
        CONFIG_CLASS = ClaudeCodePortAppConfig

    action_executors: ClassVar[list[type[AbstractExecutor]]] = [
        StartClaudeSessionExecutor,
        CancelClaudeSessionExecutor,
        CreateClaudeAgentExecutor,
        UpdateClaudeAgentExecutor,
        ArchiveClaudeAgentExecutor,
    ]
    # No resume action: start continues a session when the factory sends a sessionId.
    factory_executor = FactoryExecutor(
        title="Claude Code (local)",
        start=StartClaudeSessionExecutor,
        cancel=CancelClaudeSessionExecutor,
        settings=ClaudeStageSettings,
        instructions=INSTRUCTIONS,
    )
