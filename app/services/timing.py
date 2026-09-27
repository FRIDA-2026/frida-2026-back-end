import json
import logging
import os
import time
from contextlib import contextmanager
from datetime import UTC, datetime

import psutil

logger = logging.getLogger("app.pipeline_timing")


def utc_now() -> str:
    return datetime.now(UTC).isoformat()


def current_rss_bytes() -> int | None:
    try:
        return psutil.Process().memory_info().rss
    except (psutil.Error, OSError):
        return None


class JobTiming:
    def __init__(self, job_id: str, dataset_id: int, data: dict | None = None):
        self.data = data or {
            "job_id": job_id,
            "dataset_id": dataset_id,
            "start": utc_now(),
            "phases": {},
        }
        self._phase_durations = {name: phase["duration_ms"] for name, phase in self.data["phases"].items()}

    @contextmanager
    def phase(self, name: str):
        start = utc_now()
        tick = time.perf_counter_ns()
        rss_start_bytes = current_rss_bytes()
        outcome = "failure"
        try:
            yield
        except BaseException:
            raise
        else:
            outcome = "success"
        finally:
            end = utc_now()
            duration_ms = (time.perf_counter_ns() - tick) / 1_000_000
            self.record(name, start, end, duration_ms, outcome, rss_start_bytes, current_rss_bytes())

    def record(
        self,
        name: str,
        start: str,
        end: str,
        duration_ms: float,
        outcome: str = "success",
        rss_start_bytes: int | None = None,
        rss_end_bytes: int | None = None,
    ):
        previous = self.data["phases"].get(name)
        accumulated_duration_ms = self._phase_durations.get(name, 0.0) + duration_ms
        self._phase_durations[name] = accumulated_duration_ms
        phase = {
            "start": previous["start"] if previous else start,
            "end": end,
            "duration_ms": round(accumulated_duration_ms, 3),
            "outcome": outcome,
        }
        if rss_start_bytes is not None and rss_end_bytes is not None:
            sample = {
                "process_id": os.getpid(),
                "rss_start_bytes": rss_start_bytes,
                "rss_end_bytes": rss_end_bytes,
                "rss_delta_bytes": rss_end_bytes - rss_start_bytes,
            }
            phase["rss_measurements"] = [*(previous.get("rss_measurements", []) if previous else []), sample]
        self.data["phases"][name] = phase
        logger.info(json.dumps({"event": "phase_finished", **self._identity(), "phase": name, **phase}))

    def record_queue_wait(self):
        queued_at = self.data.pop("queued_at", None)
        if queued_at:
            end = utc_now()
            duration_ms = (datetime.fromisoformat(end) - datetime.fromisoformat(queued_at)).total_seconds() * 1000
            self.record("queue_wait", queued_at, end, max(0, duration_ms))

    def finish(self, outcome: str):
        self.data["end"] = utc_now()
        total_ms = (
            datetime.fromisoformat(self.data["end"]) - datetime.fromisoformat(self.data["start"])
        ).total_seconds() * 1000
        self.data["duration_ms"] = round(total_ms, 3)
        self.data["overhead_ms"] = round(total_ms - sum(p["duration_ms"] for p in self.data["phases"].values()), 3)
        self.data["outcome"] = outcome
        logger.info(json.dumps({"event": "job_finished", **self._identity(), "timing": self.data}))

    def _identity(self):
        fields = ("job_id", "dataset_id", "algorithm", "params", "format", "encryption_enabled")
        return {key: self.data[key] for key in fields if key in self.data}
