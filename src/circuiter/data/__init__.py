"""Day 5: Opt-in verified training-trace logger and 20-task hardware benchmark suite."""

from circuiter.data.benchmark import (
    BENCHMARK_TASKS,
    BenchmarkReport,
    BenchmarkTask,
    BenchmarkTaskResult,
    run_benchmark,
)
from circuiter.data.traces import TraceLogger, VerifiedTraceRecord, export_sft_jsonl

__all__ = [
    "BENCHMARK_TASKS",
    "BenchmarkReport",
    "BenchmarkTask",
    "BenchmarkTaskResult",
    "TraceLogger",
    "VerifiedTraceRecord",
    "export_sft_jsonl",
    "run_benchmark",
]
