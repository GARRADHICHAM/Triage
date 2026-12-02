"""Queue worker: N concurrent loops that claim tickets and run the agent.

Graceful shutdown: on SIGTERM/SIGINT (Kubernetes pod stop) no new ticket is claimed and
in-flight tickets finish. A ticket interrupted by a hard kill is reclaimed by another
worker after the visibility timeout; the agent resumes from its last checkpoint.
"""

import asyncio
import contextlib
import os
import signal
import socket
from typing import Protocol

from triage.logging import get_logger
from triage.tickets.repository import TicketView

logger = get_logger(__name__)


class TicketProcessor(Protocol):
    async def process_next(self, worker_id: str) -> TicketView | None: ...


def default_worker_id() -> str:
    return f"{socket.gethostname()}-{os.getpid()}"


class Worker:
    def __init__(
        self,
        processor: TicketProcessor,
        *,
        worker_id: str | None = None,
        concurrency: int = 2,
        idle_sleep_s: float = 1.0,
        error_sleep_s: float = 5.0,
        stop_when_idle: bool = False,
    ) -> None:
        self._processor = processor
        self.worker_id = worker_id or default_worker_id()
        self._concurrency = concurrency
        self._idle_sleep_s = idle_sleep_s
        self._error_sleep_s = error_sleep_s
        self._stop_when_idle = stop_when_idle  # batch / demo mode
        self.processed = 0

    async def _loop(self, slot: int, stop: asyncio.Event) -> None:
        worker_id = f"{self.worker_id}/{slot}"
        while not stop.is_set():
            try:
                ticket = await self._processor.process_next(worker_id)
            except Exception as exc:  # e.g. database briefly unavailable: back off, keep going
                logger.error("worker_loop_error", worker=worker_id, error=repr(exc))
                await self._sleep(stop, self._error_sleep_s)
                continue
            if ticket is None:
                if self._stop_when_idle:
                    stop.set()
                    return
                await self._sleep(stop, self._idle_sleep_s)
            else:
                self.processed += 1
                logger.info(
                    "ticket_processed",
                    worker=worker_id,
                    ticket_ref=ticket.row.ticket_ref,
                    status=ticket.row.status.value,
                )

    @staticmethod
    async def _sleep(stop: asyncio.Event, seconds: float) -> None:
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(stop.wait(), timeout=seconds)

    async def run(self, stop: asyncio.Event) -> None:
        logger.info("worker_started", worker=self.worker_id, concurrency=self._concurrency)
        await asyncio.gather(*(self._loop(i, stop) for i in range(self._concurrency)))
        logger.info("worker_stopped", worker=self.worker_id, processed=self.processed)


def install_signal_handlers(stop: asyncio.Event) -> None:
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, stop.set)
