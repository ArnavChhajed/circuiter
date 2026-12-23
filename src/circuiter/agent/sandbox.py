"""Restricted AST-validated Python sandbox for executing LLM-generated CircuitBuilder code.

Security principle:
LLM output is untrusted code. Before executing it, we parse the AST and reject
imports, dunder attribute access, file/OS/network builtins, and exec/eval calls.
Only `CircuitBuilder`, `CircuitIR` schema helpers, and the verified parts library
are exposed in the execution namespace.
"""

from __future__ import annotations

import ast
import re
import signal
import threading
from typing import Any, Optional

from circuiter.builder.api import CircuitBuilder
from circuiter.builder.blocks import ALL_BLOCKS
from circuiter.ir.schema import CircuitIR, PartSourcing, PinElectricalType, PinSpec
from circuiter.parts.verified_library import list_verified_parts, resolve_verified_part


class SandboxError(RuntimeError):
    """Raised when LLM-generated code violates sandbox rules or fails to produce a CircuitIR."""


_MAX_CODE_BYTES = 128_000
_MAX_AST_NODES = 4000
_MAX_RANGE_LEN = 10_000


def _bounded_range(*args: int) -> range:
    r = range(*args)
    if len(r) > _MAX_RANGE_LEN:
        raise SandboxError(f"range() size {len(r)} exceeds sandbox limit ({_MAX_RANGE_LEN}).")
    return r


_FORBIDDEN_CALLS = {
    "__import__",
    "breakpoint",
    "bytearray",
    "compile",
    "delattr",
    "dir",
    "eval",
    "exec",
    "getattr",
    "globals",
    "input",
    "locals",
    "memoryview",
    "object",
    "open",
    "setattr",
    "super",
    "type",
    "vars",
}

_FORBIDDEN_ATTRS = {
    "format",
    "format_map",
}

_SAFE_BUILTINS: dict[str, Any] = {
    "None": None,
    "True": True,
    "False": False,
    "abs": abs,
    "all": all,
    "any": any,
    "bool": bool,
    "dict": dict,
    "enumerate": enumerate,
    "float": float,
    "int": int,
    "len": len,
    "list": list,
    "max": max,
    "min": min,
    "range": _bounded_range,
    "round": round,
    "set": set,
    "sorted": sorted,
    "str": str,
    "sum": sum,
    "tuple": tuple,
    "zip": zip,
}


def extract_python_code(text: str) -> str:
    """Extract Python source code from a ```python ... ``` block, or return trimmed text."""
    fenced = re.search(r"```(?:python|py)?\s*\n(.*?)```", text, flags=re.DOTALL | re.IGNORECASE)
    if fenced:
        return fenced.group(1).strip()
    return text.strip()


def validate_builder_ast(code: str) -> ast.Module:
    """Parse and validate that code contains no imports, dunder access, or forbidden calls."""
    if len(code.encode("utf-8")) > _MAX_CODE_BYTES:
        raise SandboxError(f"Generated builder code exceeds max size ({_MAX_CODE_BYTES} bytes).")
    try:
        tree = ast.parse(code, mode="exec")
    except SyntaxError as exc:
        raise SandboxError(f"Syntax error in generated builder code: {exc}") from exc

    node_count = 0
    for node in ast.walk(tree):
        node_count += 1
        if node_count > _MAX_AST_NODES:
            raise SandboxError(f"Generated builder code exceeds AST complexity limit ({_MAX_AST_NODES} nodes).")
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            raise SandboxError("Imports are not allowed in CircuitBuilder sandbox code.")
        if isinstance(node, ast.While):
            raise SandboxError("While loops are not allowed in CircuitBuilder sandbox code.")
        if isinstance(
            node,
            (
                ast.ClassDef,
                ast.AsyncFunctionDef,
                ast.Await,
                ast.Yield,
                ast.YieldFrom,
                ast.Global,
                ast.Nonlocal,
                ast.Delete,
                ast.With,
                ast.AsyncWith,
            ),
        ):
            raise SandboxError(f"Statement '{type(node).__name__}' is not allowed in CircuitBuilder sandbox code.")
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Pow):
            raise SandboxError("Exponentiation operator is not allowed in CircuitBuilder sandbox code.")
        if isinstance(node, ast.Attribute):
            if node.attr.startswith("__"):
                raise SandboxError(f"Dunder attribute access '{node.attr}' is forbidden in sandbox.")
            if node.attr in _FORBIDDEN_ATTRS:
                raise SandboxError(f"Attribute '{node.attr}' is forbidden in sandbox.")
        if isinstance(node, ast.Name) and node.id.startswith("__"):
            raise SandboxError(f"Dunder name '{node.id}' is forbidden in sandbox.")
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            if node.func.id in _FORBIDDEN_CALLS:
                raise SandboxError(f"Call to '{node.func.id}' is forbidden in sandbox.")

    return tree


def execute_builder_code(
    raw_code: str,
    *,
    existing_ir: Optional[CircuitIR] = None,
    timeout_s: float = 5.0,
) -> CircuitIR:
    """Execute LLM-generated CircuitBuilder code in a restricted sandbox and return CircuitIR."""
    code = extract_python_code(raw_code)
    if not code:
        raise SandboxError("LLM returned empty code.")

    tree = validate_builder_ast(code)

    safe_globals: dict[str, Any] = {
        "__builtins__": _SAFE_BUILTINS,
        "CircuitBuilder": CircuitBuilder,
        "CircuitIR": CircuitIR,
        "PinSpec": PinSpec,
        "PinElectricalType": PinElectricalType,
        "PartSourcing": PartSourcing,
        "list_verified_parts": list_verified_parts,
        "resolve_verified_part": resolve_verified_part,
        **ALL_BLOCKS,
    }
    if existing_ir is not None:
        safe_globals["existing_ir"] = existing_ir.model_copy(deep=True)

    safe_locals: dict[str, Any] = {}
    use_alarm = hasattr(signal, "SIGALRM") and threading.current_thread() is threading.main_thread() and timeout_s > 0
    prev_handler = None
    if use_alarm:
        def _timeout_handler(_signum: int, _frame: Any) -> None:
            raise SandboxError(f"Builder execution timed out after {timeout_s:.1f}s.")

        prev_handler = signal.signal(signal.SIGALRM, _timeout_handler)
        signal.setitimer(signal.ITIMER_REAL, timeout_s)
    try:
        exec(compile(tree, "<circuiter_agent>", "exec"), safe_globals, safe_locals)
    except SandboxError:
        raise
    except Exception as exc:
        raise SandboxError(f"Builder execution failed ({type(exc).__name__}): {exc}") from exc
    finally:
        if use_alarm:
            signal.setitimer(signal.ITIMER_REAL, 0)
            if prev_handler is not None:
                signal.signal(signal.SIGALRM, prev_handler)

    # Look for explicit `ir`, a `build_circuit()` function, or a `CircuitBuilder` instance
    if isinstance(safe_locals.get("ir"), CircuitIR):
        return safe_locals["ir"]

    build_fn = safe_locals.get("build_circuit")
    if callable(build_fn):
        result = build_fn(existing_ir) if existing_ir is not None else build_fn()
        if isinstance(result, CircuitIR):
            return result

    for val in reversed(list(safe_locals.values())):
        if isinstance(val, CircuitIR):
            return val
        if isinstance(val, CircuitBuilder):
            return val.build()

    raise SandboxError("Generated code did not produce a CircuitIR (`ir = b.build()`).")
