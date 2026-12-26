"""Few-Shot Verified Board RAG retriever.

Retrieves the most relevant KiCad-verified (0 ERC / 0 DRC / 0 datasheet errors)
reference board designs and edit pairs from the verified seed corpus (and any
optional opt-in verified trace JSONL files) to inject into CircuitAgent prompts.
"""

from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Optional

_STOPWORDS = {
    "a",
    "an",
    "the",
    "and",
    "or",
    "for",
    "with",
    "to",
    "of",
    "in",
    "on",
    "by",
    "from",
    "that",
    "this",
    "board",
    "pcb",
    "circuit",
    "design",
    "make",
    "build",
    "create",
    "new",
    "add",
    "using",
    "use",
    "please",
}

_TOKEN_RE = re.compile(r"[a-z0-9]+")


def _tokenize(text: str) -> list[str]:
    return [t for t in _TOKEN_RE.findall(text.lower()) if len(t) >= 2 and t not in _STOPWORDS]


@dataclass(frozen=True)
class VerifiedBoardExample:
    """A single KiCad-verified board design or edit example."""

    example_id: str
    mode: str  # "design" | "edit"
    prompt: str
    builder_code: str
    tags: tuple[str, ...]
    source: str = "synthetic_verified"


@dataclass(frozen=True)
class RetrievedBoardExample:
    """A scored match returned by the Few-Shot Verified Board RAG retriever."""

    example: VerifiedBoardExample
    score: float


def _load_examples(
    *,
    extra_trace_paths: Optional[Iterable[str | Path]] = None,
) -> list[VerifiedBoardExample]:
    from circuiter.data.synthetic import get_all_synthetic_seeds

    examples: list[VerifiedBoardExample] = []
    for seed in get_all_synthetic_seeds(include_expanded=True):
        examples.append(
            VerifiedBoardExample(
                example_id=seed.seed_id,
                mode=seed.mode,
                prompt=seed.prompt,
                builder_code=seed.builder_code.strip(),
                tags=tuple(seed.tags),
                source="synthetic_verified",
            )
        )

    if extra_trace_paths:
        for p in extra_trace_paths:
            path = Path(p)
            if not path.is_file():
                continue
            for line_no, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
                raw = raw.strip()
                if not raw:
                    continue
                try:
                    obj = json.loads(raw)
                except json.JSONDecodeError:
                    continue
                if not obj.get("verified"):
                    continue
                if int(obj.get("erc_errors", 1)) != 0 or int(obj.get("drc_errors", 1)) != 0 or int(obj.get("datasheet_errors", 1)) != 0:
                    continue
                prompt = str(obj.get("prompt") or "").strip()
                code = str(obj.get("builder_code") or "").strip()
                mode = str(obj.get("mode") or "design").strip()
                if not prompt or not code:
                    continue
                examples.append(
                    VerifiedBoardExample(
                        example_id=f"trace:{path.stem}:{line_no}",
                        mode=mode,
                        prompt=prompt,
                        builder_code=code,
                        tags=tuple(str(t) for t in (obj.get("tags") or [])),
                        source="verified_trace",
                    )
                )
    return examples


def retrieve_verified_boards(
    query: str,
    *,
    mode: str = "design",
    top_k: int = 2,
    extra_trace_paths: Optional[Iterable[str | Path]] = None,
) -> list[RetrievedBoardExample]:
    """Rank KiCad-verified board examples using lightweight BM25-style TF-IDF scoring."""
    q_tokens = _tokenize(query)
    if not q_tokens or top_k <= 0:
        return []

    all_examples = [ex for ex in _load_examples(extra_trace_paths=extra_trace_paths) if ex.mode == mode]
    if not all_examples:
        return []

    docs_tokens: list[list[str]] = []
    df: dict[str, int] = {}
    for ex in all_examples:
        # Weight prompt + tags more heavily than raw code tokens
        doc_text = f"{ex.prompt} {ex.prompt} {' '.join(ex.tags)} {' '.join(ex.tags)} {ex.builder_code}"
        toks = _tokenize(doc_text)
        docs_tokens.append(toks)
        for tok in set(toks):
            df[tok] = df.get(tok, 0) + 1

    n_docs = len(all_examples)
    avg_dl = sum(len(t) for t in docs_tokens) / max(n_docs, 1)
    k1 = 1.4
    b = 0.65

    q_set = set(q_tokens)
    scored: list[RetrievedBoardExample] = []
    for ex, toks in zip(all_examples, docs_tokens):
        dl = len(toks)
        tf: dict[str, int] = {}
        for t in toks:
            if t in q_set:
                tf[t] = tf.get(t, 0) + 1
        if not tf:
            continue
        score = 0.0
        for qt, freq in tf.items():
            idf = math.log(1.0 + (n_docs - df.get(qt, 0) + 0.5) / (df.get(qt, 0) + 0.5))
            denom = freq + k1 * (1.0 - b + b * (dl / max(avg_dl, 1.0)))
            score += idf * (freq * (k1 + 1.0)) / max(denom, 1e-6)
        # Boost exact tag hits
        tag_hits = sum(1 for tag in ex.tags if tag.lower() in q_set)
        score += tag_hits * 0.75
        if score > 0.0:
            scored.append(RetrievedBoardExample(example=ex, score=round(score, 4)))

    scored.sort(key=lambda item: (-item.score, item.example.example_id))
    return scored[:top_k]


def build_board_rag_context(
    query: str,
    *,
    mode: str = "design",
    top_k: int = 2,
    extra_trace_paths: Optional[Iterable[str | Path]] = None,
) -> str:
    """Format top-K KiCad-verified board examples as few-shot reference context for LLM prompts."""
    matches = retrieve_verified_boards(
        query,
        mode=mode,
        top_k=top_k,
        extra_trace_paths=extra_trace_paths,
    )
    if not matches:
        return ""

    blocks = [
        "=== VERIFIED REFERENCE BOARDS (0 ERC / 0 DRC / 0 DATASHEET ERRORS) ===",
        "Follow these proven CircuitBuilder patterns, pin names, and rail conventions when applicable:",
    ]
    for idx, m in enumerate(matches, start=1):
        ex = m.example
        blocks.append(
            f"\n--- Example {idx} ({ex.example_id}) ---\n"
            f"Prompt: {ex.prompt}\n"
            f"```python\n{ex.builder_code}\n```"
        )
    return "\n".join(blocks)
