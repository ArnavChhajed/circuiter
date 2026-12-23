"""Verified training-data pipeline, open-source KiCad miner, LoRA harness, and 20/50-task hardware benchmark."""

from circuiter.data.benchmark import (
    BENCHMARK_TASKS,
    BENCHMARK_TASKS_50,
    BenchmarkReport,
    BenchmarkTask,
    BenchmarkTaskResult,
    run_benchmark,
)
from circuiter.data.finetune import (
    LORA_MODEL_PRESETS,
    DatasetPreparationReport,
    LoRAConfig,
    prepare_sft_dataset,
)
from circuiter.data.miner import (
    PERMISSIVE_LICENSES,
    MinedProjectRecord,
    MiningReport,
    detect_permissive_license,
    ir_to_builder_code,
    mine_kicad_repositories,
)
from circuiter.data.synthetic import (
    SYNTHETIC_SEEDS,
    SyntheticGenerationReport,
    SyntheticSeedSpec,
    generate_synthetic_dataset,
)
from circuiter.data.traces import TraceLogger, VerifiedTraceRecord, export_sft_jsonl

__all__ = [
    "BENCHMARK_TASKS",
    "BENCHMARK_TASKS_50",
    "BenchmarkReport",
    "BenchmarkTask",
    "BenchmarkTaskResult",
    "DatasetPreparationReport",
    "LORA_MODEL_PRESETS",
    "LoRAConfig",
    "MinedProjectRecord",
    "MiningReport",
    "PERMISSIVE_LICENSES",
    "SYNTHETIC_SEEDS",
    "SyntheticGenerationReport",
    "SyntheticSeedSpec",
    "TraceLogger",
    "VerifiedTraceRecord",
    "detect_permissive_license",
    "export_sft_jsonl",
    "generate_synthetic_dataset",
    "ir_to_builder_code",
    "mine_kicad_repositories",
    "prepare_sft_dataset",
    "run_benchmark",
]
