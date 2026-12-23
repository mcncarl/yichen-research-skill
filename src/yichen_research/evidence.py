"""Offline review of a small claim ledger. No retrieval, ranking or truth verdict."""

from __future__ import annotations

from collections import defaultdict
from datetime import date
import json
from pathlib import Path
import re
import sys
import unicodedata

from .core.provenance import enforce, nested_limits

# Compare printed values, not substrings (5 != 50). Conversions need human review.
# A dash after a digit joins a range such as 3-5. It is not the sign of the second number.
_NUMBER = re.compile(r"(?:(?<!\d)[-+])?\d+(?:,\d{3})*(?:\.\d+)?%?")


def _numbers(text):
    return {token.replace(",", "") for token in _NUMBER.findall(unicodedata.normalize("NFKC", text))}


def _text(value):
    return value.strip() if isinstance(value, str) else ""


def _axis(data, key):
    values = data.get(key)
    if not isinstance(values, list) or not values or not all(_text(v) for v in values):
        raise ValueError(f"{key} must be a nonempty list of labels.")
    labels = [v.strip() for v in values]
    if len(set(labels)) != len(labels):
        raise ValueError(f"Duplicate label in {key}.")
    return labels


def _day(value, name):
    try:
        parsed = date.fromisoformat(_text(value))
        if parsed.isoformat() == value:
            return parsed
    except ValueError:
        pass
    raise ValueError(f"{name} must be YYYY-MM-DD.")


def review(data, *, commercial=False):
    """List missing cells and line-specific checks. Input row numbers start at one."""
    if not isinstance(data, dict) or not _text(data.get("decision")):
        raise ValueError("Supply a decision and its evidence matrix.")
    limits = nested_limits(data)
    enforce(limits, commercial)
    subjects = _axis(data, "subjects")
    criteria = _axis(data, "criteria")
    if len(subjects) * len(criteria) > 1000:
        raise ValueError("Split this ledger into at most 1000 comparison cells per review.")
    end = _day(data.get("as_of"), "as_of")
    start = _day(data["start_date"], "start_date") if "start_date" in data else None
    if start and start > end:
        raise ValueError("start_date cannot follow as_of.")
    rows = data.get("evidence")
    if not isinstance(rows, list):
        raise ValueError("evidence must be an array, possibly empty.")

    grouped = defaultdict(list)
    for index, row in enumerate(rows, 1):
        if not isinstance(row, dict):
            raise ValueError(f"Row {index} must be an object.")
        subject, criterion = (_text(row.get(key)) for key in ("subject", "criterion"))
        if subject not in subjects or criterion not in criteria:
            raise ValueError(f"Row {index} is outside the declared matrix.")
        findings = []
        for field in ("finding", "source", "locator", "excerpt", "source_group"):
            if not _text(row.get(field)):
                findings.append("missing_" + field)
        if row.get("checked") is not True:
            findings.append("unverified")
        if row.get("relation") not in ("supports", "contradicts"):
            raise ValueError(f"Row {index} needs relation supports or contradicts.")
        for field in ("event_date", "published_at"):
            if not _text(row.get(field)):
                findings.append("missing_" + field)
                continue
            day = _day(row[field], f"Row {index} {field}")
            if day > end or (field == "event_date" and start and day < start):
                findings.append(field + "_outside_window")
        missing_numbers = _numbers(_text(row.get("finding"))) - _numbers(_text(row.get("excerpt")))
        if missing_numbers:
            findings.append("number_not_in_excerpt")
        grouped[subject, criterion].append({
            "row": index, "issues": findings, "unmatched_numbers": sorted(missing_numbers),
            "relation": row["relation"],
        })

    cells = []
    for subject in subjects:
        for criterion in criteria:
            entries = grouped[subject, criterion]
            support = [r for r in entries if r["relation"] == "supports" and not r["issues"]]
            groups = {_text(rows[r["row"] - 1]["source_group"]) for r in support}
            counter = any(r["relation"] == "contradicts" and not r["issues"] for r in entries)
            excluded = [r["row"] for r in entries
                        if any(issue.endswith("_outside_window") for issue in r["issues"])]
            if not entries:
                status = "missing"
            elif counter:
                status = "conflict_review" if support else "counterevidence_only"
            elif len(support) != len(entries):
                status = "check_rows"
            else:
                status = "needs_judgment"
            cells.append({"subject": subject, "criterion": criterion, "status": status,
                          "support_groups": len(groups), "excluded_by_date": excluded, "rows": entries})
    return {"decision": data["decision"], "as_of": end.isoformat(),
            "status": "needs_judgment" if all(c["status"] == "needs_judgment" for c in cells)
            else "needs_evidence_review", "cells": cells, "restrictions": limits,
            "limitations": ["Only declared evidence was checked. Verify quotations, units, context, "
                            "source independence and whether each source actually supports the finding."]}


def run(args):
    text = sys.stdin.read() if args.file == "-" else Path(args.file).read_text(encoding="utf-8-sig")
    return review(json.loads(text), commercial=args.commercial)
