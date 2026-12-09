"""Background queue for memory_add, which is slow on Cloud (10-30 s) and may return nothing."""
from __future__ import annotations

import time
from concurrent.futures import Future, ThreadPoolExecutor, TimeoutError as FutureTimeout

from handover.events import EventLog
from handover.meko.ops import MekoOps

# NOTE: Meko does not deduplicate memory_add, so a retried or repeated add may be
# duplicated server-side. No dedupe is done here on purpose.


class MemoryQueue:
    def __init__(self, ops: MekoOps, log: EventLog, timeout_s: float = 60.0):
        self.ops = ops
        self.log = log
        self.timeout_s = timeout_s
        self._pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="memory-queue")
        self._jobs: list[tuple[Future, dict, float]] = []

    def submit(
        self, datapack_id: str, conversation_id: str, text: str, metadata: dict, *, agent_id: str | None = None
    ) -> None:
        """Queue a memory_add. ``agent_id`` is the conversation's creator (real Meko ties them together)."""
        info = {"datapack_id": datapack_id, "conversation_id": conversation_id, "text": text[:120]}
        fut = self._pool.submit(self.ops.add_memory, datapack_id, conversation_id, text, metadata,
                                agent_id=agent_id)
        self._jobs.append((fut, info, time.monotonic()))

    def drain(self) -> None:
        jobs, self._jobs = self._jobs, []
        for fut, info, started in jobs:
            remaining = max(0.0, self.timeout_s - (time.monotonic() - started))
            try:
                ids = fut.result(timeout=remaining)
            except FutureTimeout:
                fut.cancel()
                self.log.record("memory_timeout", timeout_s=self.timeout_s, **info)
            except Exception as exc:  # noqa: BLE001 - memory writes must never break the pipeline
                self.log.record("memory_failed", error=str(exc), **info)
            else:
                if ids:
                    self.log.record("memory_added", memory_ids=ids, **info)
                else:
                    self.log.record("memory_empty", **info)
