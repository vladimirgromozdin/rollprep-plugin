#!/usr/bin/env python3
"""
Small static check for the Lightroom Lua files.

This is not a Lua interpreter. It catches the failures that have cost us time:
unbalanced `function`/`if`/`for`/`while`/`do`/`repeat` blocks, mismatched
parentheses/braces/brackets, and use of APIs that already proved unavailable in
the target Lightroom runtime.
"""

from __future__ import annotations

import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, List, Optional, Tuple


ROOT = Path(__file__).resolve().parents[1]
PLUGIN = ROOT / "RollPrep.lrplugin"

DISALLOWED = {
    "LrJson": "Lightroom on the test machine did not expose this namespace.",
    "xpcall": "Lightroom's Lua runtime did not expose xpcall.",
    "debug.traceback": "Only useful with xpcall, which is unavailable here.",
    "require": "Module search paths were unreliable in Lightroom; use plugin-relative dofile.",
}


@dataclass
class Token:
    value: str
    line: int


def strip_comments_and_strings(source: str) -> str:
    output: List[str] = []
    i = 0
    n = len(source)

    while i < n:
        ch = source[i]
        nxt = source[i + 1] if i + 1 < n else ""

        if ch == "-" and nxt == "-":
            if source.startswith("--[[", i):
                end = source.find("]]", i + 4)
                chunk = source[i : n if end == -1 else end + 2]
                output.append("\n" * chunk.count("\n"))
                i = n if end == -1 else end + 2
            else:
                end = source.find("\n", i + 2)
                if end == -1:
                    break
                output.append("\n")
                i = end + 1
            continue

        if ch in ("'", '"'):
            quote = ch
            output.append(" ")
            i += 1
            while i < n:
                current = source[i]
                if current == "\n":
                    output.append("\n")
                    i += 1
                elif current == "\\":
                    output.append(" ")
                    if i + 1 < n and source[i + 1] == "\n":
                        output.append("\n")
                    i += 2
                elif current == quote:
                    output.append(" ")
                    i += 1
                    break
                else:
                    output.append(" ")
                    i += 1
            continue

        if source.startswith("[[", i):
            end = source.find("]]", i + 2)
            chunk = source[i : n if end == -1 else end + 2]
            output.append("\n" * chunk.count("\n"))
            i = n if end == -1 else end + 2
            continue

        output.append(ch)
        i += 1

    return "".join(output)


def tokens(stripped: str) -> List[Token]:
    result: List[Token] = []
    for match in re.finditer(r"\b[A-Za-z_][A-Za-z0-9_]*\b|[(){}\[\]]", stripped):
        result.append(Token(match.group(0), stripped.count("\n", 0, match.start()) + 1))
    return result


def check_blocks(path: Path, toks: List[Token]) -> List[str]:
    errors: List[str] = []
    block_stack: List[Tuple[str, int]] = []
    symbol_stack: List[Tuple[str, int]] = []
    previous_word: Optional[str] = None
    symbol_pairs = {")": "(", "}": "{", "]": "["}

    for token in toks:
        value = token.value

        if value in ("(", "{", "["):
            symbol_stack.append((value, token.line))
        elif value in symbol_pairs:
            if not symbol_stack:
                errors.append(f"{path}:{token.line}: unexpected '{value}'")
            else:
                open_value, open_line = symbol_stack.pop()
                if open_value != symbol_pairs[value]:
                    errors.append(
                        f"{path}:{token.line}: '{value}' closes '{open_value}' from line {open_line}"
                    )

        if re.match(r"^[A-Za-z_]", value):
            if value in ("function", "if", "for", "while", "repeat"):
                block_stack.append((value, token.line))
            elif value == "do":
                # The plugin does not use standalone `do ... end` blocks. In
                # `for`/`while` statements the opener is already counted at the
                # `for`/`while` token, and tracking standalone `do` accurately
                # requires statement-level parsing.
                pass
            elif value == "end":
                if not block_stack:
                    errors.append(f"{path}:{token.line}: unexpected 'end'")
                else:
                    opener, open_line = block_stack.pop()
                    if opener == "repeat":
                        errors.append(
                            f"{path}:{token.line}: 'end' closes repeat block from line {open_line}; expected 'until'"
                        )
            elif value == "until":
                if not block_stack:
                    errors.append(f"{path}:{token.line}: unexpected 'until'")
                else:
                    opener, open_line = block_stack.pop()
                    if opener != "repeat":
                        errors.append(
                            f"{path}:{token.line}: 'until' closes {opener} block from line {open_line}; expected 'end'"
                        )

            previous_word = value

    for opener, line in block_stack:
        errors.append(f"{path}:{line}: unclosed '{opener}' block")

    for opener, line in symbol_stack:
        errors.append(f"{path}:{line}: unclosed '{opener}'")

    return errors


def check_disallowed(path: Path, source: str) -> List[str]:
    errors = []
    for term, reason in DISALLOWED.items():
        if re.search(r"\b" + re.escape(term) + r"\b", source):
            errors.append(f"{path}: disallowed '{term}': {reason}")
    return errors


def main() -> int:
    errors: List[str] = []
    for path in sorted(PLUGIN.glob("*.lua")):
        source = path.read_text(encoding="utf-8")
        stripped = strip_comments_and_strings(source)
        errors.extend(check_blocks(path.relative_to(ROOT), tokens(stripped)))
        errors.extend(check_disallowed(path.relative_to(ROOT), stripped))

    if errors:
        print("Lua static checks failed:")
        for error in errors:
            print("  " + error)
        return 1

    print("Lua static checks passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
