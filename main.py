"""Port Software Factory executor that runs Claude Code on this machine.

All the work happens in the actions (see integration.py); there is nothing to resync.
"""

from loguru import logger
from port_ocean.context.ocean import ocean


@ocean.on_start()
async def on_start() -> None:
    logger.info("Claude Code executor is ready for factory runs")
