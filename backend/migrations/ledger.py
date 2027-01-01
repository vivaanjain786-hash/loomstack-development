"""Utilities for the deployed schema_migrations SQL ledger."""

from __future__ import annotations

import hashlib
import re
from pathlib import Path


def migration_checksum(path: Path) -> str:
    """Return exact raw-byte SHA-256 hex digest of a migration SQL file."""
    return hashlib.sha256(path.read_bytes()).hexdigest()


def normalized_lf_checksum(path: Path) -> str:
    """Return LF-normalized SHA-256 hex digest for cross-platform drift diagnostics."""
    return hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def migration_action(stored_checksum: str | None, expected_checksum: str) -> str:
    if stored_checksum is None:
        return "apply"
    if stored_checksum.strip() != expected_checksum:
        raise ValueError("Recorded migration checksum differs from the committed source.")
    return "skip"


def split_sql_statements(source: str) -> list[str]:
    """Split SQL at top-level semicolons, preserving quoted/dollar-quoted text."""
    statements: list[str] = []
    buffer: list[str] = []
    single_quote = False
    double_quote = False
    line_comment = False
    block_depth = 0
    dollar_tag: str | None = None
    index = 0

    while index < len(source):
        char = source[index]
        next_char = source[index + 1] if index + 1 < len(source) else ""

        if line_comment:
            if char == "\n":
                line_comment = False
                buffer.append(char)
            index += 1
            continue
        if block_depth:
            if char == "/" and next_char == "*":
                block_depth += 1
                index += 2
            elif char == "*" and next_char == "/":
                block_depth -= 1
                index += 2
            else:
                index += 1
            continue
        if dollar_tag is not None:
            if source.startswith(dollar_tag, index):
                buffer.append(dollar_tag)
                index += len(dollar_tag)
                dollar_tag = None
            else:
                buffer.append(char)
                index += 1
            continue
        if single_quote:
            buffer.append(char)
            if char == "'" and next_char == "'":
                buffer.append(next_char)
                index += 2
            else:
                if char == "'":
                    single_quote = False
                index += 1
            continue
        if double_quote:
            buffer.append(char)
            if char == '"' and next_char == '"':
                buffer.append(next_char)
                index += 2
            else:
                if char == '"':
                    double_quote = False
                index += 1
            continue

        if char == "-" and next_char == "-":
            line_comment = True
            index += 2
            continue
        if char == "/" and next_char == "*":
            block_depth = 1
            index += 2
            continue
        if char == "'":
            single_quote = True
            buffer.append(char)
            index += 1
            continue
        if char == '"':
            double_quote = True
            buffer.append(char)
            index += 1
            continue
        if char == "$":
            match = re.match(r"\$[A-Za-z_0-9]*\$", source[index:])
            if match:
                dollar_tag = match.group(0)
                buffer.append(dollar_tag)
                index += len(dollar_tag)
                continue
        if char == ";":
            statement = "".join(buffer).strip()
            if statement and statement.upper() not in {"BEGIN", "COMMIT"}:
                statements.append(statement)
            buffer.clear()
            index += 1
            continue

        buffer.append(char)
        index += 1

    if single_quote or double_quote or block_depth or dollar_tag is not None:
        raise ValueError("Migration SQL has an unterminated quoted string or comment.")
    statement = "".join(buffer).strip()
    if statement and statement.upper() not in {"BEGIN", "COMMIT"}:
        statements.append(statement)
    return statements
