"""Read-only, deliberately limited evidence for recorded migration functions.

A matching final function body supports the current schema state. It does not
prove an earlier migration ran, or that every side effect of that migration
exists. Never use this evidence to append migration history.
"""
from __future__ import annotations

import re

_FUNCTION = re.compile(
    r"CREATE\s+(?:OR\s+REPLACE\s+)?FUNCTION\s+"
    r"((?:\w+\.)?\w+)\s*\(([\s\S]*?)\)"
    r"[\s\S]*?\bAS\s+(\$[\w]*\$)([\s\S]*?)\3",
    re.IGNORECASE,
)


def function_key(name: str, args: str) -> tuple[str, str]:
    if "." not in name:
        name = "public." + name
    return name.lower(), re.sub(r"\s+", "", args).lower()


def normalize_body(body: str) -> str:
    return "\n".join(line.rstrip() for line in body.strip().splitlines())


def audit_function_bodies(sources, live_functions):
    """Compare parsed top-level function statements; classify superseded versions."""
    versions = []
    for migration_id, statement in sources:
        match = _FUNCTION.match(statement.strip())
        if match:
            name, args, _, body = match.groups()
            versions.append((migration_id, function_key(name, args), body))

    latest = {key: (mid, body) for mid, key, body in versions}
    live = {}
    for row in live_functions:
        key = function_key(row["schema"] + "." + row["name"], row["args"])
        live.setdefault(key, []).append(row["body"])

    report = {}
    for mid, key, body in versions:
        last_mid, last_body = latest[key]
        candidates = live.get(key, [])
        if len(candidates) != 1:
            result = "missing-or-ambiguous"
        elif normalize_body(candidates[0]) != normalize_body(last_body):
            result = "final-body-mismatch"
        elif (mid, body) != (last_mid, last_body):
            result = "superseded-final-body-matches"
        else:
            result = "final-body-matches"
        report.setdefault(mid, []).append({
            "function": key[0],
            "arguments": key[1],
            "final_migration_id": last_mid,
            "evidence": result,
        })
    return report
