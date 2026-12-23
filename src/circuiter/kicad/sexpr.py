"""Minimal, deterministic KiCad S-expression parser and formatter."""

from __future__ import annotations

from typing import Any, Union

SExpr = Union[str, list[Any]]


class QuotedString(str):
    """Marker subclass so the serializer always quotes this string."""


def tokenize(text: str) -> list[tuple[str, str]]:
    """Tokenize a KiCad S-expression string into (kind, value) tuples."""
    tokens: list[tuple[str, str]] = []
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if ch.isspace():
            i += 1
        elif ch == "(":
            tokens.append(("LPAREN", "("))
            i += 1
        elif ch == ")":
            tokens.append(("RPAREN", ")"))
            i += 1
        elif ch == '"':
            i += 1
            buf: list[str] = []
            while i < n:
                c = text[i]
                if c == "\\" and i + 1 < n:
                    nxt = text[i + 1]
                    if nxt == "n":
                        buf.append("\n")
                    elif nxt == "t":
                        buf.append("\t")
                    else:
                        buf.append(nxt)
                    i += 2
                elif c == '"':
                    i += 1
                    break
                else:
                    buf.append(c)
                    i += 1
            tokens.append(("STRING", "".join(buf)))
        else:
            start = i
            while i < n and not text[i].isspace() and text[i] not in "()":
                i += 1
            tokens.append(("ATOM", text[start:i]))
    return tokens


def parse_sexpr(text: str) -> SExpr:
    """Parse a KiCad S-expression string into nested Python lists and strings."""
    tokens = tokenize(text)
    if not tokens:
        raise ValueError("Empty S-expression input.")

    pos = 0

    def _parse() -> SExpr:
        nonlocal pos
        kind, val = tokens[pos]
        if kind == "LPAREN":
            pos += 1
            items: list[Any] = []
            while pos < len(tokens) and tokens[pos][0] != "RPAREN":
                items.append(_parse())
            if pos >= len(tokens):
                raise ValueError("Unclosed '(' in S-expression.")
            pos += 1  # consume RPAREN
            return items
        if kind == "STRING":
            pos += 1
            return QuotedString(val)
        if kind == "ATOM":
            pos += 1
            return val
        raise ValueError(f"Unexpected token: {kind} {val!r}")

    return _parse()


def quote_str(value: str) -> str:
    """Escape and double-quote a string for KiCad S-expression files."""
    escaped = (
        value.replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("\n", "\\n")
        .replace("\t", "\\t")
    )
    return f'"{escaped}"'


def find_children(node: SExpr, tag: str) -> list[list[Any]]:
    """Return all direct child lists whose first element equals `tag`."""
    if not isinstance(node, list):
        return []
    return [item for item in node[1:] if isinstance(item, list) and item and item[0] == tag]


def find_child(node: SExpr, tag: str) -> list[Any] | None:
    """Return the first direct child list whose first element equals `tag`."""
    matches = find_children(node, tag)
    return matches[0] if matches else None
