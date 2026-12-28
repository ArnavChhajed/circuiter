"""Async background job runner with live Server-Sent Events (SSE) progress streaming."""

from __future__ import annotations

import asyncio
import json
import os
import threading
from concurrent.futures import ThreadPoolExecutor
from typing import Any, AsyncIterator, Callable, Optional

from circuiter.db.store import DatabaseStore

ProgressFn = Callable[[int, str, str], None]


class JobQueueFullError(RuntimeError):
    """Raised when too many background jobs are queued/running (backpressure guard)."""


class JobManager:
    """Runs long-running design/edit/routing tasks on a worker pool with DB-backed SSE streaming."""

    def __init__(
        self,
        db: DatabaseStore,
        *,
        max_workers: Optional[int] = None,
        max_pending_jobs: Optional[int] = None,
    ) -> None:
        self.db = db
        self.db.fail_stale_jobs()
        if max_workers is None:
            try:
                max_workers = max(1, min(16, int(os.environ.get("CIRCUITER_MAX_WORKERS", "4"))))
            except ValueError:
                max_workers = 4
        if max_pending_jobs is None:
            try:
                max_pending_jobs = max(4, min(200, int(os.environ.get("CIRCUITER_MAX_PENDING_JOBS", "32"))))
            except ValueError:
                max_pending_jobs = 32
        self._max_workers = max_workers
        self._max_pending_jobs = max_pending_jobs
        self._pool = ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="circuiter-job")
        self._cond_lock = threading.Lock()
        self._conditions: dict[str, threading.Condition] = {}
        self._active_count = 0

    def stats(self) -> dict[str, int]:
        with self._cond_lock:
            return {
                "active_or_queued": self._active_count,
                "max_workers": self._max_workers,
                "max_pending_jobs": self._max_pending_jobs,
            }

    def _cond_for(self, job_id: str) -> threading.Condition:
        with self._cond_lock:
            cond = self._conditions.get(job_id)
            if cond is None:
                cond = threading.Condition()
                self._conditions[job_id] = cond
            return cond

    def _notify(self, job_id: str) -> None:
        cond = self._cond_for(job_id)
        with cond:
            cond.notify_all()

    def submit(
        self,
        *,
        user_id: str,
        kind: str,
        fn: Callable[[ProgressFn], dict[str, Any]],
        board_id: Optional[str] = None,
        initial_message: str = "Queued job",
    ) -> dict[str, Any]:
        with self._cond_lock:
            if self._active_count >= self._max_pending_jobs:
                raise JobQueueFullError(
                    "Build queue is currently busy. Please wait a moment and try again."
                )
            self._active_count += 1
        try:
            job = self.db.create_job(user_id=user_id, kind=kind, board_id=board_id, message=initial_message)
        except Exception:
            with self._cond_lock:
                self._active_count = max(0, self._active_count - 1)
            raise
        job_id = str(job["job_id"])

        def _report_progress(pct: int, stage: str, message: str) -> None:
            clamped = max(0, min(99, int(pct)))
            self.db.update_job(job_id, status="running", progress_pct=clamped, stage=stage, message=message)
            self.db.append_job_event(
                job_id,
                "progress",
                {
                    "job_id": job_id,
                    "status": "running",
                    "progress_pct": clamped,
                    "stage": stage,
                    "message": message,
                },
            )
            self._notify(job_id)

        def _runner() -> None:
            try:
                _report_progress(5, "starting", "Starting worker...")
                result = fn(_report_progress)
                res_bid = str(result.get("board_id")) if isinstance(result, dict) and result.get("board_id") else board_id
                self.db.finish_job_atomically(
                    job_id,
                    status="completed",
                    progress_pct=100,
                    stage="completed",
                    message="Completed",
                    board_id=res_bid,
                    result=result,
                    event_type="completed",
                    event_payload={
                        "job_id": job_id,
                        "status": "completed",
                        "progress_pct": 100,
                        "stage": "completed",
                        "board_id": res_bid,
                        "result": result,
                    },
                )
            except Exception as exc:
                err_msg = getattr(exc, "detail", None) or str(exc) or exc.__class__.__name__
                self.db.finish_job_atomically(
                    job_id,
                    status="failed",
                    stage="failed",
                    message=str(err_msg),
                    error=str(err_msg),
                    event_type="failed",
                    event_payload={
                        "job_id": job_id,
                        "status": "failed",
                        "stage": "failed",
                        "error": str(err_msg),
                    },
                )
            finally:
                with self._cond_lock:
                    self._active_count = max(0, self._active_count - 1)
                    cond = self._conditions.pop(job_id, None)
                if cond is not None:
                    with cond:
                        cond.notify_all()

        try:
            self._pool.submit(_runner)
        except Exception:
            with self._cond_lock:
                self._active_count = max(0, self._active_count - 1)
                self._conditions.pop(job_id, None)
            raise
        return job

    async def stream_sse(self, job_id: str, *, poll_timeout_s: float = 15.0) -> AsyncIterator[str]:
        """Yield Server-Sent Events (`event: ...\ndata: ...\n\n`) until the job completes or fails."""
        last_id = 0

        def _wait_next() -> tuple[list[dict[str, Any]], Optional[dict[str, Any]]]:
            events = self.db.list_job_events(job_id, after_id=last_id)
            job = self.db.get_job(job_id)
            if events or job is None or job["status"] in ("completed", "failed"):
                return events, job
            cond = self._cond_for(job_id)
            with cond:
                # Re-check inside condition to avoid lost wakeups
                events = self.db.list_job_events(job_id, after_id=last_id)
                job = self.db.get_job(job_id)
                if events or job is None or job["status"] in ("completed", "failed"):
                    return events, job
                cond.wait(timeout=poll_timeout_s)
            return self.db.list_job_events(job_id, after_id=last_id), self.db.get_job(job_id)

        while True:
            events, job = await asyncio.to_thread(_wait_next)
            for ev in events:
                last_id = max(last_id, int(ev["id"]))
                yield f"id: {ev['id']}\nevent: {ev['event_type']}\ndata: {json.dumps(ev['payload'])}\n\n"
            if job is None:
                break
            if job["status"] in ("completed", "failed"):
                # Drain any final events emitted right before terminal status
                tail = self.db.list_job_events(job_id, after_id=last_id)
                for ev in tail:
                    last_id = max(last_id, int(ev["id"]))
                    yield f"id: {ev['id']}\nevent: {ev['event_type']}\ndata: {json.dumps(ev['payload'])}\n\n"
                break
            if not events:
                # SSE keepalive comment to prevent reverse-proxy timeouts
                yield ": keepalive\n\n"

    def shutdown(self) -> None:
        self._pool.shutdown(wait=False)
