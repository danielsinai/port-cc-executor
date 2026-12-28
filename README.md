# port-cc-executor

**Run Port's software factory on your own machine.** Every stage of a factory line, from
triage and planning to building and reviewing, becomes a Claude Code session on your
laptop. It works in your clone, with your tools and your `claude` login, and reports back
to Port as it goes.

<p align="center">
  <img src="docs/how-it-works.svg" alt="Port's factory line on the left, with Triage, Plan, Build, Review PR and Wait for PR merge stages. On the right, your machine runs port-cc-executor, its Claude Code agents, and one Claude session per stage. Between them: the integration polls Port for runs, Port sends start, resume and cancel, the agent reports progress and outcome through Port MCP, and agents and sessions sync to Port's catalog." width="100%">
</p>

## How it works

It's an [Ocean](https://github.com/port-labs/ocean) integration that publishes a
`factory-executor` definition. A factory stage whose executor is `external_worker`, and
that points at this integration's installation, runs on your machine:

1. **Port asks.** The factory runs the integration's `start_claude_session` action, with
   the prompt, the task and the stage's settings. The integration picks the run up by
   polling Port, so nothing has to reach your machine from outside.
2. **Claude works.** The integration starts `claude -p` in the background, in the stage's
   working directory and with the stage's agent, and returns its `sessionId` at once.
3. **Claude reports.** Progress and artifacts go to the factory while it works, then an
   outcome: `success`, `needs_info`, `changes_requested` or `failed`.
4. **The line moves on.** Answers, feedback and retries resume the same session
   (`claude --resume`). Cancelling the work item stops the session and every tool it
   started.
5. **Port sees it all.** Agents and sessions, with status, tokens, cost, branches and pull
   requests, sync to Port's catalog.

### One work item, end to end

```mermaid
sequenceDiagram
    autonumber
    actor You
    participant Port as Port factory
    participant Exec as port-cc-executor<br/>(your machine)
    participant Claude as Claude Code<br/>session
    participant GH as GitHub

    You->>Port: File a work item on the line
    Note over Port: Triage stage → external_worker
    Exec->>Port: Poll for runs (outbound)
    Port-->>Exec: start_claude_session(prompt, task, settings)
    Exec->>Claude: claude -p --session-id … (in your clone)
    Exec-->>Port: sessionId
    Claude->>Port: report: questions (needs_info)
    Port->>You: Ask in Port / Slack
    You->>Port: Answer
    Port-->>Exec: start_claude_session(sessionId)
    Exec->>Claude: claude -p --resume …
    Claude->>Port: report: triage ✓ (success)
    Note over Port: Plan → your approval → Build
    Port-->>Exec: start_claude_session (Build agent)
    Exec->>Claude: claude -p … acceptEdits
    Claude->>GH: git push · gh pr create
    Claude->>Port: report: pr_url ✓
    Exec->>Port: Sync session: tokens, cost, branch, PR
    Note over Port: Review PR → Wait for PR merge → done
```

### Many stages, many agents

| Stage of the line | Runs as | Typical agent |
| --- | --- | --- |
| Triage, Plan | A read-only session that reads the repo and asks questions | `Claude Code`, default permissions |
| Build | Edits, tests, pushes a branch, opens the PR | `Builder`: `acceptEdits`, `Bash(npm:*)`, `Bash(gh:*)` |
| Review PR | Reads the diff and comments on the PR | `Reviewer`: read-only, `sonnet` |

Each stage names its agent with `agentId`, and agents are created and changed from Port.
Several work items can run at once, up to `maxConcurrentSessions`.

## How the agent reports

- **The stage has an execution identity** (actor or service account): Claude gets Port
  MCP, authenticated as that identity, and reports with `report_work_item`. The MCP config
  holding the token is written with mode 0600 and deleted when the session ends.
- **No execution identity**: Claude reports over HTTP with the integration's Port token,
  which it reads from `$PORT_AUTHORIZATION`. The integration builds the report URL from
  Port's API URL and never uses `task.report.url`, which arrives as a run input, so the
  token can't be sent elsewhere. The token belongs to your org credentials, so use this
  mode only on a machine you trust.

If `claude` exits with an error, the integration reports `failed` for the stage itself,
with the end of the session log, so the stage doesn't wait for its deadline.

## Stage settings

| Setting          | Required | Meaning                                                                   |
| ---------------- | -------- | ------------------------------------------------------------------------- |
| `workdir`        | yes      | Absolute path of the repo Claude works in; must be under `allowedWorkdirRoots` |
| `model`          |          | `opus`, `sonnet`, ... (default: the CLI default)                          |
| `permissionMode` |          | `default`, `acceptEdits` (default), `plan`, `bypassPermissions`           |
| `allowedTools`   |          | Comma-separated, e.g. `Bash(git:*),Bash(npm test:*)`                      |
| `maxTurns`       |          | Stop after this many agent turns                                          |
| `gitAccessToken` |          | Name of a Port org secret with a GitHub token; the session's `git` and `gh` use it instead of your login |

Nobody can answer a permission prompt in a background session. Allow the tools a
stage needs in `allowedTools`, or in the repo's `.claude/settings.json`.

## Setup

Requirements: [uv](https://docs.astral.sh/uv/), and the `claude` CLI logged in.

Sessions run on your `claude` login, exactly like `claude` in your terminal:
`ANTHROPIC_API_KEY` and `ANTHROPIC_AUTH_TOKEN` are dropped from their environment. Set
`OCEAN__INTEGRATION__CONFIG__USE_ANTHROPIC_API_KEY=true` to bill an API key instead.

1. Your Port org needs the `FACTORY_CUSTOM_EXECUTORS` feature flag.
2. Configure:

   ```sh
   cp .env.example .env   # fill in your Port client id/secret and allowed workdir roots
   uv sync
   ```

3. Run:

   ```sh
   uv run ocean sail      # or: uv run python debug.py
   ```

   On start the integration publishes its definitions. Port then lists it in
   `GET /v1/factory/executor-installations`.

4. In a factory line, give a stage:

   ```json
   {
     "executor": "external_worker",
     "executor_settings": {
       "installation_id": "port-cc-executor-macbook",
       "config": { "workdir": "/Users/you/src/my-project", "model": "opus" }
     }
   }
   ```

   Add `"execution_identity"` to have the agent act and report as a user or service
   account.

### Integration configuration

| Env var                                          | Default  |                                       |
| ------------------------------------------------ | -------- | ------------------------------------- |
| `OCEAN__INTEGRATION__CONFIG__ALLOWED_WORKDIR_ROOTS` | required | Comma-separated folders           |
| `OCEAN__INTEGRATION__CONFIG__CLAUDE_PATH`         | `claude` | The CLI to run                        |
| `OCEAN__INTEGRATION__CONFIG__MAX_CONCURRENT_SESSIONS` | `2`  | Sessions that may run at once         |
| `OCEAN__INTEGRATION__CONFIG__USE_ANTHROPIC_API_KEY` | `false` | Let sessions use `ANTHROPIC_API_KEY` |
| `PORT_CC_EXECUTOR_HOME`                           | `~/.port-cc-executor` | Session logs and process ids |

Session logs (Claude's `stream-json` output) are at
`~/.port-cc-executor/sessions/<sessionId>.log`.

## Agents and sessions in Port's catalog

**Agents** are named Claude Code configurations: model, instructions (added to the system
prompt), permission mode, allowed tools and max turns. They are stored on this machine in
`~/.port-cc-executor/agents.json`. A stage picks one with its `agentId` setting, and any
setting the stage sets itself wins. Stages that name no agent run on the default agent,
`claude-code`.

Manage them from Port through the integration's actions, for example from Port workflows
with a self-service trigger and an integration action node
(`integrationProvider: port-cc-executor`):

| Action | Inputs |
| --- | --- |
| `create_claude_agent` | `name`, and optionally `model`, `instructions`, `permissionMode`, `allowedTools`, `maxTurns` |
| `update_claude_agent` | `agentId`, and the fields to change. A null field is left as is, and `""` clears it |
| `archive_claude_agent` | `agentId`. Stages can no longer run on an archived agent |

**Sessions** are recorded with their agent, work item, status (`running`, `ended`,
`failed`, `cancelled`), repository, branch, the pull requests they touched, and token
usage and cost from Claude's `stream-json` result.

Both are written to Port as `_agent` and `_agent_session` entities when they change, and
on each resync (`OCEAN__SCHEDULED_RESYNC_INTERVAL`), with provider `claude_code` and
identifiers `claude_code:<id>`. The factory links a stage run to its session by
`external_id`, which is the `sessionId`.

> Port only accepts six built-in providers on `_agent` and `_agent_session` until
> port-labs/Port#26422 ships and the factory blueprints of the org are migrated. Until
> then Port rejects these entities. The integration logs it and keeps working.

## Known limits

- Without an execution identity, the agent's token is an org token that expires. A
  session that runs longer than the token's lifetime can't report at the end; give long
  stages an execution identity.

## Development

```sh
uv run pytest
uv run ruff check . && uv run ruff format --check .
uv run mypy port_cc_executor integration.py main.py
```
