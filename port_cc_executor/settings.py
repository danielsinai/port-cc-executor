"""What a factory stage can set when it runs on this executor, and the action inputs."""

from __future__ import annotations

from typing import Literal

from port_ocean.config.base import sensitive_field
from port_ocean.core.handlers.actions.action_input import AbstractActionInput
from port_ocean.core.handlers.factory_executor.task import FactoryTaskEnvelope
from pydantic import BaseModel, Field

PermissionMode = Literal["default", "acceptEdits", "plan", "bypassPermissions"]


class ClaudeStageSettings(BaseModel):
    """Settings of a factory stage, shown in the stage editor."""

    workdir: str = Field(
        title="Working directory",
        description=(
            "Absolute path of the repository Claude Code works in, on the machine that "
            "runs this integration. Must be under one of its allowed workdir roots."
        ),
    )
    model: str | None = Field(
        default=None,
        title="Model",
        description="Claude model, for example opus or sonnet. Empty: the CLI default.",
    )
    permissionMode: PermissionMode | None = Field(
        default=None,
        title="Permission mode",
        description=(
            "How Claude Code asks for permission. Nobody can answer a prompt in a "
            "background session, so the default is acceptEdits."
        ),
    )
    allowedTools: str | None = Field(
        default=None,
        title="Allowed tools",
        description=(
            "Comma-separated tools Claude Code may use without asking, for example "
            '"Bash(git:*),Bash(npm test:*)".'
        ),
    )
    maxTurns: int | None = Field(
        default=None,
        ge=1,
        title="Max turns",
        description="Stop the session after this many agent turns.",
    )
    gitAccessToken: str | None = sensitive_field(
        default=None,
        title="Git access token",
        description=(
            "The name of a Port organization secret holding a GitHub token. The session's "
            "git and gh use it instead of the machine's own GitHub login."
        ),
    )


class StartSessionInputs(AbstractActionInput):
    """start receives each setting, the prompt and the task; a resume also gets sessionId."""

    prompt: str = Field(min_length=1)
    sessionId: str | None = Field(
        default=None, description="Session to continue. Empty: start a new one."
    )
    task: FactoryTaskEnvelope | None = Field(
        default=None, description="The factory task envelope behind the prompt."
    )
    workdir: str
    model: str | None = None
    permissionMode: PermissionMode | None = None
    allowedTools: str | None = None
    maxTurns: int | None = Field(default=None, ge=1)
    gitAccessToken: str | None = sensitive_field(default=None)

    def tool_list(self) -> list[str]:
        if not self.allowedTools:
            return []
        return [tool.strip() for tool in self.allowedTools.split(",") if tool.strip()]


class CancelSessionInputs(AbstractActionInput):
    sessionId: str = Field(min_length=1)
