"""Machine-readable rubric loading and strict schema validation."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

DEFAULT_RUBRIC_PATH = Path(__file__).with_name("rubric.json")


class RubricError(ValueError):
    """Raised when a rubric definition is missing, malformed, or invalid."""


def validate_rubric(rubric: Any) -> dict[str, Any]:
    """Validate rubric structure, criterion bounds, unique IDs, and weight sum."""
    if not isinstance(rubric, dict):
        raise RubricError("Rubric must be a JSON object")

    version = rubric.get("version")
    name = rubric.get("name")
    criteria = rubric.get("criteria")

    if not isinstance(version, str) or not version.strip():
        raise RubricError("Rubric 'version' must be a non-empty string")
    if not isinstance(name, str) or not name.strip():
        raise RubricError("Rubric 'name' must be a non-empty string")
    if not isinstance(criteria, list) or not criteria:
        raise RubricError("Rubric 'criteria' must be a non-empty list")

    seen_ids: set[str] = set()
    total_weight = 0.0

    for idx, criterion in enumerate(criteria):
        if not isinstance(criterion, dict):
            raise RubricError(f"Criterion at index {idx} must be an object")

        cid = criterion.get("id")
        cname = criterion.get("name")
        weight = criterion.get("weight")
        max_score = criterion.get("max_score")
        description = criterion.get("description")

        if not isinstance(cid, str) or not cid.strip():
            raise RubricError(f"Criterion at index {idx} missing non-empty 'id'")
        if cid in seen_ids:
            raise RubricError(f"Duplicate criterion id: {cid}")
        seen_ids.add(cid)

        if not isinstance(cname, str) or not cname.strip():
            raise RubricError(f"Criterion '{cid}' missing non-empty 'name'")
        if not isinstance(weight, (int, float)) or isinstance(weight, bool) or weight <= 0:
            raise RubricError(f"Criterion '{cid}' weight must be a positive number")
        if not isinstance(max_score, (int, float)) or isinstance(max_score, bool) or max_score <= 0:
            raise RubricError(f"Criterion '{cid}' max_score must be a positive number")
        if not isinstance(description, str) or not description.strip():
            raise RubricError(f"Criterion '{cid}' missing non-empty 'description'")

        total_weight += float(weight)

    if abs(total_weight - 100.0) > 1e-6:
        raise RubricError(f"Rubric weights must sum to 100, got {total_weight}")

    return rubric


def load_rubric(path: Path | None = None) -> dict[str, Any]:
    """Load and validate a rubric JSON file."""
    target = path or DEFAULT_RUBRIC_PATH
    try:
        raw = json.loads(target.read_text(encoding="utf-8"))
    except OSError as exc:
        raise RubricError(f"Could not read rubric file '{target}': {exc}") from exc
    except json.JSONDecodeError as exc:
        raise RubricError(f"Invalid JSON in rubric file '{target}': {exc}") from exc
    return validate_rubric(raw)
