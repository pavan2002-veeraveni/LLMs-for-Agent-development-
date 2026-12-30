"""Multi-vendor grading panel with strict validation, budgets, retries, and reconciliation."""

from __future__ import annotations

import json
import math
import os
import re
import time
from dataclasses import dataclass
from typing import Any, Callable
from urllib.parse import urlparse

from .config import DISAGREEMENT_THRESHOLD, STEP_CAP, TOKEN_BUDGET

PERMANENT_ERROR_MARKERS = (
    "not configured",
    "validation",
    "schema",
    "authentication",
    "invalid api key",
    "invalid_api_key",
    "unauthorized",
    "401",
    "403",
    "permission",
    "bad request",
    "invalid url",
    "unsupported scheme",
)

# Conservative approximate USD pricing per 1K input tokens (configurable estimation only).
EST_INPUT_COST_PER_1K_USD = {
    "openai": 0.00015,
    "anthropic": 0.0008,
    "opensource": 0.0,  # Self-hosted open-weights model (Ollama / vLLM / compatible)
    "reconciliation": 0.00015,
}


@dataclass
class Grade:
    score: float
    rationale: str
    evidence: list[str]
    remediation: str
    provider: str
    model: str
    latency_ms: int


class ProviderError(RuntimeError):
    """Raised when a grading provider fails or returns invalid output."""


def estimate_tokens(payload: Any) -> int:
    """Conservative character-to-token estimate (~4 chars/token)."""
    text = payload if isinstance(payload, str) else json.dumps(payload, ensure_ascii=False)
    return max(1, (len(text) + 3) // 4) if text else 0


def _extract_json_object(text: str) -> dict[str, Any]:
    """Parse a JSON object from raw provider output, tolerating fenced markdown blocks."""
    cleaned = text.strip()
    fence_match = re.search(r"```(?:json)?\s*(\{.*\})\s*```", cleaned, flags=re.DOTALL)
    if fence_match:
        cleaned = fence_match.group(1)
    try:
        parsed = json.loads(cleaned)
    except json.JSONDecodeError as exc:
        raise ProviderError(f"Provider output failed JSON schema validation: {exc}") from exc
    if not isinstance(parsed, dict):
        raise ProviderError("Provider output failed schema validation: expected JSON object")
    return parsed


def _prompt(criterion: dict[str, Any], evidence: dict[str, Any]) -> str:
    return (
        "Grade only from the supplied evidence. Return JSON with score (number from 0 to max_score), "
        "rationale, evidence (array of short exact references found in evidence), remediation. "
        "Do not infer unseen behavior.\n"
        + json.dumps({"criterion": criterion, "evidence": evidence}, ensure_ascii=False)
    )


def grade_openai(criterion: dict[str, Any], evidence: dict[str, Any]) -> Grade:
    key = os.getenv("OPENAI_API_KEY")
    if not key:
        raise ProviderError("OPENAI_API_KEY is not configured")
    from openai import OpenAI

    model = os.getenv("OPENAI_MODEL", "gpt-4o-mini")
    start = time.monotonic()
    client = OpenAI(api_key=key, timeout=25, max_retries=0)
    response = client.chat.completions.create(
        model=model,
        temperature=0,
        response_format={"type": "json_object"},
        messages=[{"role": "user", "content": _prompt(criterion, evidence)}],
        max_tokens=700,
    )
    raw = _extract_json_object(response.choices[0].message.content or "")
    latency_ms = int((time.monotonic() - start) * 1000)
    return validate_grade(raw, criterion, "openai", model, latency_ms)


def grade_anthropic(criterion: dict[str, Any], evidence: dict[str, Any]) -> Grade:
    key = os.getenv("ANTHROPIC_API_KEY")
    if not key:
        raise ProviderError("ANTHROPIC_API_KEY is not configured")
    import anthropic

    model = os.getenv("ANTHROPIC_MODEL", "claude-3-5-haiku-latest")
    start = time.monotonic()
    client = anthropic.Anthropic(api_key=key, timeout=25, max_retries=0)
    response = client.messages.create(
        model=model,
        max_tokens=700,
        temperature=0,
        messages=[
            {
                "role": "user",
                "content": _prompt(criterion, evidence) + " Return only a JSON object.",
            }
        ],
    )
    raw = _extract_json_object(response.content[0].text or "")
    latency_ms = int((time.monotonic() - start) * 1000)
    return validate_grade(raw, criterion, "anthropic", model, latency_ms)


def _validate_base_url(base_url: str) -> str:
    """Ensure open-source endpoint URL uses http(s) and includes a host."""
    cleaned = base_url.strip().rstrip("/")
    parsed = urlparse(cleaned)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ProviderError("OPENSOURCE_BASE_URL invalid url or unsupported scheme")
    return cleaned


def _extract_openai_compatible_content(response: Any) -> str:
    """Safely extract message content from an OpenAI-compatible HTTP response."""
    try:
        data = response.json()
    except ValueError as exc:
        raise ProviderError(
            f"Open-source output failed JSON schema validation; output quarantined: {exc}"
        ) from exc
    try:
        content = data["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError) as exc:
        raise ProviderError(
            "Open-source output failed schema validation; output quarantined"
        ) from exc
    if not isinstance(content, str):
        raise ProviderError(
            "Open-source output failed schema validation; output quarantined"
        )
    return content


def grade_opensource(criterion: dict[str, Any], evidence: dict[str, Any]) -> Grade:
    """Grade using a self-hosted open-source model via an OpenAI-compatible HTTP endpoint.

    Supports Ollama (`http://localhost:11434/v1`), vLLM, llama.cpp server, or any
    OpenAI-compatible open-weights deployment.
    """
    raw_url = os.getenv("OPENSOURCE_BASE_URL", "").strip()
    if not raw_url:
        raise ProviderError("OPENSOURCE_BASE_URL is not configured")
    base_url = _validate_base_url(raw_url)
    import httpx

    model = os.getenv("OPENSOURCE_MODEL", "llama3.1:8b")
    api_key = os.getenv("OPENSOURCE_API_KEY", "").strip()
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    payload = {
        "model": model,
        "temperature": 0,
        "max_tokens": 700,
        "messages": [
            {
                "role": "user",
                "content": _prompt(criterion, evidence) + " Return only a JSON object.",
            }
        ],
    }
    start = time.monotonic()
    with httpx.Client(timeout=25.0) as client:
        response = client.post(f"{base_url}/chat/completions", headers=headers, json=payload)
        response.raise_for_status()
        content = _extract_openai_compatible_content(response)
    raw = _extract_json_object(content)
    latency_ms = int((time.monotonic() - start) * 1000)
    return validate_grade(raw, criterion, "opensource", model, latency_ms)


def reconcile_opensource(
    criterion: dict[str, Any], evidence: dict[str, Any], grades: list[Grade]
) -> dict[str, Any]:
    """Reconcile panel disagreements using a configured open-source model endpoint."""
    raw_url = os.getenv("OPENSOURCE_BASE_URL", "").strip()
    if not raw_url:
        raise ProviderError("OPENSOURCE_BASE_URL is not configured for reconciliation")
    base_url = _validate_base_url(raw_url)
    import httpx

    model = os.getenv("OPENSOURCE_MODEL", "llama3.1:8b")
    api_key = os.getenv("OPENSOURCE_API_KEY", "").strip()
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    prompt = {
        "instruction": (
            "Reconcile the independent grades. Inspect only supplied evidence. "
            "Return JSON with score, rationale, evidence, remediation. Choose the best "
            "evidence-supported score; explain why the graders differed."
        ),
        "criterion": criterion,
        "evidence": evidence,
        "grades": [g.__dict__ for g in grades],
    }
    payload = {
        "model": model,
        "temperature": 0,
        "max_tokens": 700,
        "messages": [{"role": "user", "content": json.dumps(prompt, ensure_ascii=False)}],
    }
    with httpx.Client(timeout=25.0) as client:
        response = client.post(f"{base_url}/chat/completions", headers=headers, json=payload)
        response.raise_for_status()
        content = _extract_openai_compatible_content(response)
    return _extract_json_object(content)


def get_configured_graders() -> list[Callable[..., Grade]]:
    """Return active grading adapters from env vars (closed-source + optional open-source)."""
    graders: list[Callable[..., Grade]] = []
    if os.getenv("OPENAI_API_KEY"):
        graders.append(grade_openai)
    if os.getenv("ANTHROPIC_API_KEY"):
        graders.append(grade_anthropic)
    if os.getenv("OPENSOURCE_BASE_URL", "").strip():
        graders.append(grade_opensource)
    # Keep deterministic fail-fast adapters when nothing is configured so reports trace clearly.
    return graders or [grade_openai, grade_anthropic]


def get_configured_reconciler() -> Callable[..., dict[str, Any]]:
    """Select OpenAI reconciler when configured, else fall back to open-source reconciler."""
    if os.getenv("OPENAI_API_KEY"):
        return reconcile_openai
    if os.getenv("OPENSOURCE_BASE_URL", "").strip():
        return reconcile_opensource
    return reconcile_openai


def reconcile_openai(
    criterion: dict[str, Any], evidence: dict[str, Any], grades: list[Grade]
) -> dict[str, Any]:
    key = os.getenv("OPENAI_API_KEY")
    if not key:
        raise ProviderError("OPENAI_API_KEY is not configured for reconciliation")
    from openai import OpenAI

    model = os.getenv("OPENAI_MODEL", "gpt-4o-mini")
    prompt = {
        "instruction": (
            "Reconcile the two independent grades. Inspect only supplied evidence. "
            "Return JSON with score, rationale, evidence, remediation. Choose the best "
            "evidence-supported score; explain why the graders differed."
        ),
        "criterion": criterion,
        "evidence": evidence,
        "grades": [g.__dict__ for g in grades],
    }
    response = OpenAI(api_key=key, timeout=25, max_retries=0).chat.completions.create(
        model=model,
        temperature=0,
        response_format={"type": "json_object"},
        messages=[{"role": "user", "content": json.dumps(prompt, ensure_ascii=False)}],
        max_tokens=700,
    )
    return _extract_json_object(response.choices[0].message.content or "")


def validate_grade(
    raw: Any, criterion: dict[str, Any], provider: str, model: str, latency: int
) -> Grade:
    """Strictly validate provider JSON before returning any score to callers."""
    if not isinstance(raw, dict):
        raise ProviderError("Grade output failed schema validation; output quarantined")
    score = raw.get("score")
    if (
        not isinstance(score, (int, float))
        or isinstance(score, bool)
        or not math.isfinite(score)
        or not 0 <= score <= criterion["max_score"]
    ):
        raise ProviderError("Grade score failed bounds validation; output quarantined")
    if (
        not isinstance(raw.get("rationale"), str)
        or not isinstance(raw.get("remediation"), str)
        or not isinstance(raw.get("evidence"), list)
    ):
        raise ProviderError("Grade output failed schema validation; output quarantined")
    return Grade(
        round(float(score), 2),
        raw["rationale"][:1200],
        [str(x)[:300] for x in raw["evidence"][:10]],
        raw["remediation"][:1000],
        provider,
        model,
        max(0, int(latency)),
    )


def grade_panel(
    criterion: dict[str, Any],
    evidence: dict[str, Any],
    graders: list[Callable[..., Grade]],
    reconciler: Callable[..., dict[str, Any]] | None = None,
    threshold: float = DISAGREEMENT_THRESHOLD,
    trace: Callable[..., Any] | None = None,
    max_hops: int = STEP_CAP,
) -> dict[str, Any]:
    """Run up to three independent graders with budget, retry, hop cap, and reconciliation."""
    est_tokens = estimate_tokens(evidence)
    if est_tokens > TOKEN_BUDGET:
        if trace:
            trace(
                "budget_rejection",
                estimated_tokens=est_tokens,
                token_budget=TOKEN_BUDGET,
            )
        return {
            "status": "budget_rejected",
            "score": None,
            "error": (
                f"Evidence exceeds configured input budget "
                f"({est_tokens} > {TOKEN_BUDGET} estimated tokens)"
            ),
            "grades": [],
            "provider_errors": [],
            "reconciled": False,
            "hops_used": 0,
            "estimated_tokens": est_tokens,
            "estimated_cost_usd": 0.0,
        }

    grades: list[Grade] = []
    errors: list[str] = []
    hops = 0

    for grader in graders[:3]:
        provider = getattr(grader, "__name__", "provider")
        if hops >= max_hops:
            errors.append("Step cap reached before provider call")
            if trace:
                trace("step_cap_reached", provider=provider, limit=max_hops, hops_used=hops)
            break
        if trace:
            trace("provider_call_started", provider=provider, attempt=1)
        for attempt in range(3):
            if hops >= max_hops:
                errors.append("Step cap reached before provider retry")
                if trace:
                    trace("step_cap_reached", provider=provider, limit=max_hops, hops_used=hops)
                break
            hops += 1
            try:
                grade = grader(criterion, evidence)
                grades.append(grade)
                if trace:
                    trace(
                        "provider_call_completed",
                        provider=provider,
                        attempt=attempt + 1,
                        status="validated",
                        latency_ms=grade.latency_ms,
                    )
                if attempt and trace:
                    trace("provider_retry_succeeded", provider=provider, attempt=attempt + 1)
                break
            except Exception as exc:
                message = str(exc)[:300]
                lower = message.lower()
                if trace and "timeout" in lower:
                    trace("provider_timeout", provider=provider, attempt=attempt + 1, error=message)
                if trace and ("schema" in lower or "validation" in lower or "quarantined" in lower):
                    trace(
                        "quarantined_invalid_output",
                        provider=provider,
                        attempt=attempt + 1,
                        error=message,
                    )
                permanent = any(marker in lower for marker in PERMANENT_ERROR_MARKERS)
                if permanent or attempt == 2:
                    errors.append(message)
                    if trace and attempt:
                        trace(
                            "provider_retry_exhausted",
                            provider=provider,
                            attempt=attempt + 1,
                            error=message,
                        )
                    break
                delay = 0.25 * (2**attempt)
                if trace:
                    trace(
                        "provider_retry",
                        provider=provider,
                        attempt=attempt + 1,
                        delay_seconds=delay,
                        error=message,
                    )
                time.sleep(delay)

    est_cost = sum(
        (est_tokens / 1000.0) * EST_INPUT_COST_PER_1K_USD.get(g.provider, 0.00015)
        for g in grades
    )
    base: dict[str, Any] = {
        "grades": [g.__dict__ for g in grades],
        "provider_errors": errors,
        "reconciled": False,
        "hops_used": hops,
        "estimated_tokens": est_tokens,
        "estimated_cost_usd": round(est_cost, 6),
    }

    if not grades:
        return {
            **base,
            "status": "unavailable",
            "score": None,
            "error": "No provider produced a valid grade",
        }

    if len(grades) >= 2:
        scores = [g.score for g in grades]
        difference = (max(scores) - min(scores)) / max(1, criterion["max_score"])
        base["disagreement_ratio"] = round(difference, 4)
        if difference > threshold:
            if reconciler:
                try:
                    if hops >= max_hops:
                        raise ProviderError("Step cap reached before reconciliation call")
                    hops += 1
                    base["hops_used"] = hops
                    if trace:
                        trace(
                            "reconciliation_started",
                            disagreement_ratio=base["disagreement_ratio"],
                            threshold=threshold,
                        )
                    rec_start = time.monotonic()
                    raw_rec = reconciler(criterion, evidence, grades)
                    rec_latency = int((time.monotonic() - rec_start) * 1000)
                    if reconciler is reconcile_openai:
                        rec_model = os.getenv("OPENAI_MODEL", "gpt-4o-mini")
                        rec_cost_rate = EST_INPUT_COST_PER_1K_USD["reconciliation"]
                    elif reconciler is reconcile_opensource:
                        rec_model = os.getenv("OPENSOURCE_MODEL", "llama3.1:8b")
                        rec_cost_rate = 0.0
                    else:
                        rec_model = getattr(reconciler, "__name__", "configured")
                        rec_cost_rate = EST_INPUT_COST_PER_1K_USD["reconciliation"]
                    final = validate_grade(
                        raw_rec,
                        criterion,
                        "reconciliation",
                        rec_model,
                        rec_latency,
                    )
                    base["estimated_cost_usd"] = round(
                        base["estimated_cost_usd"] + (est_tokens / 1000.0) * rec_cost_rate,
                        6,
                    )
                    if trace:
                        trace(
                            "reconciliation_completed",
                            score=final.score,
                            latency_ms=final.latency_ms,
                        )
                    return {
                        **base,
                        "status": "graded",
                        "score": final.score,
                        "rationale": final.rationale,
                        "evidence": final.evidence,
                        "remediation": final.remediation,
                        "reconciled": True,
                    }
                except Exception as exc:
                    if trace:
                        trace("reconciliation_failed", error=str(exc)[:250])
                    return {
                        **base,
                        "status": "unresolved_disagreement",
                        "score": None,
                        "error": str(exc)[:300],
                    }
            return {
                **base,
                "status": "unresolved_disagreement",
                "score": None,
                "error": "Disagreement threshold exceeded; reconciliation provider unavailable",
            }

        # Providers agreed within threshold: blend mean score and preserve all raw records.
        mean_score = round(sum(scores) / len(scores), 2)
        combined_evidence = list(
            dict.fromkeys(ev for g in grades for ev in g.evidence)
        )[:10]
        return {
            **base,
            "status": "graded",
            "score": mean_score,
            "rationale": grades[0].rationale,
            "evidence": combined_evidence,
            "remediation": grades[0].remediation,
        }

    chosen = grades[0]
    return {
        **base,
        "status": "graded",
        "score": chosen.score,
        "rationale": chosen.rationale,
        "evidence": chosen.evidence,
        "remediation": chosen.remediation,
    }
