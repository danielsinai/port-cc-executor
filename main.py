"""Port Software Factory executor that runs Claude Code on this machine.

The actions are in integration.py. A resync sends Port every agent and session that
this machine knows.
"""

from loguru import logger
from port_ocean.context.ocean import ocean
from port_ocean.core.ocean_types import ASYNC_GENERATOR_RESYNC_TYPE

from port_cc_executor.catalog import ObjectKind, now
from port_cc_executor.config import agent_store, session_manager, session_store


@ocean.on_start()
async def on_start() -> None:
    agent_store().ensure_default()
    logger.info("Claude Code executor is ready for factory runs")


@ocean.on_resync(ObjectKind.AGENT)
async def on_resync_agents(kind: str) -> ASYNC_GENERATOR_RESYNC_TYPE:
    agent_store().ensure_default()
    yield [agent.raw() for agent in agent_store().all()]


@ocean.on_resync(ObjectKind.SESSION)
async def on_resync_sessions(kind: str) -> ASYNC_GENERATOR_RESYNC_TYPE:
    store, manager = session_store(), session_manager()
    sessions = []
    for record in store.all():
        # The process is gone without this integration seeing it end, for example after
        # a restart: its outcome is unknown, so it is only marked as no longer running.
        if record.status == "running" and not manager.is_running(record.id):
            record.status, record.ended_at = "ended", record.ended_at or now()
            store.put(record)
        sessions.append(record.raw())
    yield sessions
