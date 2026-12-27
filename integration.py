from typing import ClassVar

from port_ocean.core.handlers.actions.abstract_executor import AbstractExecutor
from port_ocean.core.handlers.factory_executor.models import FactoryExecutor
from port_ocean.core.integrations.base import BaseIntegration

from port_cc_executor.executors import CancelClaudeSessionExecutor, StartClaudeSessionExecutor
from port_cc_executor.settings import ClaudeStageSettings

INSTRUCTIONS = """\
You are Claude Code, running headless on a developer's machine inside the stage's working \
directory. Nobody can answer a permission prompt: if a tool you need is denied, report \
needs_info and say which tool to allow. Commit your work on a branch; never push to the \
default branch."""


class ClaudeCodeIntegration(BaseIntegration):
    action_executors: ClassVar[list[type[AbstractExecutor]]] = [
        StartClaudeSessionExecutor,
        CancelClaudeSessionExecutor,
    ]
    # No resume action: start continues a session when the factory sends a sessionId.
    factory_executor = FactoryExecutor(
        title="Claude Code (local)",
        start=StartClaudeSessionExecutor,
        cancel=CancelClaudeSessionExecutor,
        settings=ClaudeStageSettings,
        instructions=INSTRUCTIONS,
    )
