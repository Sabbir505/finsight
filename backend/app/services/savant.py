"""SubQ Savant API client.

Uses the OpenAI-compatible ``/responses`` endpoint documented for SubQ:
    POST https://api.subq.ai/v1/responses
    {"model": "subq-savant-1.4", "input": ..., "instructions": ...}

The API key is read from ``SUBQ_API_KEY`` and never leaves the backend.
Token usage is taken from the API response whenever it is present; the
``estimated`` flag lets callers avoid presenting estimates as measured.
"""

from __future__ import annotations

import json
import math
import time

import httpx

from .. import config


class SavantError(RuntimeError):
    pass


class SavantFormatError(SavantError):
    """The model responded but the text was not valid JSON."""

    def __init__(self, message: str, raw_text: str):
        super().__init__(message)
        self.raw_text = raw_text


def estimate_tokens(text: str) -> int:
    """Rough token estimate (~4 chars/token). Always labelled as estimated."""
    return max(1, math.ceil(len(text) / 4))


def _headers() -> dict:
    if not config.SUBQ_API_KEY:
        raise SavantError("SUBQ_API_KEY is not set")
    return {
        "Authorization": f"Bearer {config.SUBQ_API_KEY}",
        "Content-Type": "application/json",
    }


LONG_REQUEST_S = 900.0  # observed server cutoff is ~1000s; don't retry requests that ran this long


def _json_schema_format(schema: dict, name: str) -> dict:
    return {"type": "json_schema", "name": name, "strict": True, "schema": schema}


def call(
    prompt: str | None = None,
    *,
    instructions: str | None = None,
    input_items: list | None = None,
    max_output_tokens: int | None = None,
    timeout: float = 300.0,
    retries: int = 2,
    response_schema: dict | None = None,
    schema_name: str = "response",
) -> dict:
    """Call the SubQ Responses API and return the raw JSON payload.

    ``response_schema`` requests native structured output (``text.format``
    with a strict json_schema). If the deployment rejects that field with an
    HTTP 400, the request is retried once without it so callers fall back to
    prompt-only JSON instead of failing.

    Retry policy: retryable HTTP statuses and *fast* transport failures are
    retried. A transport failure that happened after the request had already
    been running for a long time is not retried - the server-side limit that
    killed it will kill the retry too, so we fail fast with a message that
    tells the operator to lower the context budget.
    """
    payload: dict = {"model": config.SUBQ_MODEL}
    if instructions:
        payload["instructions"] = instructions
    payload["input"] = input_items if input_items is not None else prompt
    if max_output_tokens:
        # sent only when explicitly configured; the default request shape
        # mirrors the documented quickstart.
        payload["max_output_tokens"] = max_output_tokens
    if response_schema is not None:
        payload["text"] = {"format": _json_schema_format(response_schema, schema_name)}
    url = f"{config.SUBQ_BASE_URL.rstrip('/')}/responses"
    last_error: Exception | None = None
    attempt = 0
    with httpx.Client(timeout=timeout) as client:
        while attempt <= retries:
            attempt_start = time.time()
            try:
                response = client.post(url, json=payload, headers=_headers())
                if (response.status_code == 400 and "text" in payload
                        and "format" in (response.text or "").lower()):
                    # native structured output is not supported here: drop it
                    # and retry once, keeping prompt-only JSON instructions
                    payload.pop("text", None)
                    continue
                if response.status_code in (429, 500, 502, 503, 504) and attempt < retries:
                    time.sleep(2 * (attempt + 1))
                    attempt += 1
                    continue
                response.raise_for_status()
                return response.json()
            except httpx.HTTPStatusError as exc:
                detail = exc.response.text[:500]
                last_error = SavantError(f"SubQ HTTP {exc.response.status_code}: {detail}")
                if exc.response.status_code < 500:
                    break
            except httpx.HTTPError as exc:
                elapsed = time.time() - attempt_start
                kind = "timed out" if isinstance(exc, httpx.TimeoutException) else "connection dropped"
                message = f"SubQ request {kind} after {elapsed:.0f}s: {exc}"
                if elapsed > LONG_REQUEST_S:
                    raise SavantError(
                        message + " - the API appears to cut off very long requests "
                        "(~1000s). Retry with a smaller context budget."
                    ) from exc
                last_error = SavantError(message)
            if attempt < retries:
                time.sleep(2 * (attempt + 1))
            attempt += 1
    raise last_error or SavantError("SubQ request failed")


def extract_text(data: dict) -> str:
    if isinstance(data.get("output_text"), str) and data["output_text"]:
        return data["output_text"]
    parts: list[str] = []
    for item in data.get("output", []) or []:
        for content in item.get("content", []) or []:
            if content.get("type") in ("output_text", "text") and content.get("text"):
                parts.append(content["text"])
    return "\n".join(parts)


def extract_usage(data: dict) -> dict | None:
    usage = data.get("usage")
    if not usage:
        return None
    return {
        "input_tokens": usage.get("input_tokens"),
        "output_tokens": usage.get("output_tokens"),
        "total_tokens": usage.get("total_tokens"),
    }


def parse_json_response(text: str) -> dict:
    """Tolerantly parse a JSON object from a model response."""
    cleaned = text.strip()
    if cleaned.startswith("```"):
        cleaned = cleaned.split("\n", 1)[1] if "\n" in cleaned else cleaned
        if cleaned.rstrip().endswith("```"):
            cleaned = cleaned.rstrip()[:-3]
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start == -1 or end == -1 or end <= start:
        raise ValueError("no JSON object found in response")
    return json.loads(cleaned[start:end + 1])


def structured_call(
    prompt: str,
    *,
    instructions: str | None = None,
    timeout: float = 300.0,
    max_output_tokens: int | None = None,
    response_schema: dict | None = None,
    schema_name: str = "response",
) -> tuple[dict, dict, str]:
    """Call Savant and require a JSON object.

    Returns (parsed, raw_response, text). Retries once with a repair
    instruction when the first response is not valid JSON. ``response_schema``
    is forwarded to :func:`call` for native structured output.
    """
    raw = call(prompt, instructions=instructions, timeout=timeout,
               max_output_tokens=max_output_tokens,
               response_schema=response_schema, schema_name=schema_name)
    if raw.get("status") == "incomplete":
        reason = (raw.get("incomplete_details") or {}).get("reason", "unknown")
        raise SavantFormatError(
            f"model response was incomplete ({reason}); the response was truncated",
            raw_text=extract_text(raw),
        )
    text = extract_text(raw)
    try:
        return parse_json_response(text), raw, text
    except (ValueError, json.JSONDecodeError):
        repair_prompt = (
            "Your previous response was not valid JSON. Return ONLY a single JSON "
            "object that matches the requested schema, with no prose before or after it.\n\n"
            f"Previous response (truncated):\n{text[:4000]}"
        )
        raw = call(repair_prompt, instructions=instructions, timeout=timeout,
                   max_output_tokens=max_output_tokens,
                   response_schema=response_schema, schema_name=schema_name)
        text = extract_text(raw)
        try:
            return parse_json_response(text), raw, text
        except (ValueError, json.JSONDecodeError) as exc:
            raise SavantFormatError(
                f"model response was not valid JSON after one repair attempt: {exc}",
                raw_text=text,
            ) from exc
