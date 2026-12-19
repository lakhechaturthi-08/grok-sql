"""xAI OpenAI-compatible client for schema-only natural-language to parameterized SQL."""

from __future__ import annotations

import json
import os
import re
from typing import Any

from openai import BadRequestError, OpenAI

from grok_sql.models import DatabaseSchema, GeneratedQuery

DEFAULT_XAI_BASE_URL = "https://api.x.ai/v1"
DEFAULT_XAI_MODEL = "grok-4.3"

_RESPONSE_JSON_SCHEMA: dict[str, Any] = {
    "type": "json_schema",
    "json_schema": {
        "name": "parameterized_select_query",
        "strict": True,
        "schema": {
            "type": "object",
            "additionalProperties": False,
            "required": ["sql", "params", "explanation"],
            "properties": {
                "sql": {
                    "type": "string",
                    "description": (
                        "A single read-only SELECT (or WITH ... SELECT) query using named "
                        ":param_name placeholders for all user-provided filter values, limits, "
                        "dates, and patterns. Empty string if the request asks for writes."
                    ),
                },
                "params": {
                    "type": "array",
                    "description": "Bound values for every :param_name placeholder used in sql.",
                    "items": {
                        "type": "object",
                        "additionalProperties": False,
                        "required": ["name", "value"],
                        "properties": {
                            "name": {
                                "type": "string",
                                "description": "Placeholder name without leading colon.",
                            },
                            "value": {
                                "anyOf": [
                                    {"type": "string"},
                                    {"type": "number"},
                                    {"type": "integer"},
                                    {"type": "boolean"},
                                    {"type": "null"},
                                ]
                            },
                        },
                    },
                },
                "explanation": {
                    "type": "string",
                    "description": "Brief one-sentence explanation of what the query returns.",
                },
            },
        },
    },
}


class QueryGenerationError(RuntimeError):
    """Raised when xAI fails to generate a valid parameterized SQL payload."""


def resolve_api_key(api_key: str | None = None) -> str:
    """Resolve xAI API key from explicit option or environment variables."""
    key = api_key or os.environ.get("XAI_API_KEY") or os.environ.get("GROK_API_KEY")
    if not key or not key.strip():
        raise QueryGenerationError(
            "Missing xAI API key. Set XAI_API_KEY (or pass --api-key) before running."
        )
    return key.strip()


def build_messages(schema: DatabaseSchema, question: str) -> list[dict[str, str]]:
    """Build chat messages sending strictly table schemas (never row data) to xAI."""
    dialect_notes = (
        "Use valid SQLite syntax (e.g. strftime, LIKE, double-quoted identifiers for spaces/mixed case)."
        if schema.dialect == "sqlite"
        else "Use valid PostgreSQL syntax (e.g. ILIKE, DATE_TRUNC, EXTRACT, double-quoted identifiers for mixed case)."
    )

    system_prompt = (
        f"You are grok-sql, a strict read-only {schema.dialect.upper()} SQL assistant.\n"
        "You ONLY receive table schemas (no database row data is ever shared).\n\n"
        "Rules:\n"
        "1. Produce a single read-only SELECT (or WITH ... SELECT) statement answering the question.\n"
        "2. NEVER produce INSERT, UPDATE, DELETE, DROP, ALTER, CREATE, TRUNCATE, REPLACE INTO, "
        "PRAGMA, ATTACH, COPY, SELECT ... INTO, FOR UPDATE, or multiple statements.\n"
        "3. Parameterize ALL user-supplied literal values (names, strings, search patterns, numbers, "
        "dates, thresholds, and LIMIT counts) using named :param_name placeholders in `sql` and "
        "supply each bound value in `params` (with `name` without leading `:`).\n"
        "4. Only reference tables and columns present in the provided schema.\n"
        f"5. {dialect_notes}\n"
        "6. If the user asks to modify or delete data or schema, return an empty string for `sql` "
        "and explain in `explanation` that only read-only SELECT queries are permitted.\n"
        "7. Respond strictly with JSON containing keys `sql`, `params`, and `explanation`."
    )

    user_prompt = (
        f"Database Schema ({schema.dialect}):\n"
        f"```sql\n{schema.to_ddl()}\n```\n\n"
        f"Question: {question.strip()}"
    )

    return [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_prompt},
    ]


def _extract_json_payload(raw_text: str) -> dict[str, Any]:
    text = raw_text.strip()
    fence_match = re.match(r"^```(?:json)?\s*([\s\S]*?)\s*```$", text, re.IGNORECASE)
    if fence_match:
        text = fence_match.group(1).strip()

    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise QueryGenerationError(f"Model did not return valid JSON: {exc}") from exc

    if not isinstance(data, dict):
        raise QueryGenerationError("Model JSON payload must be an object.")
    return data


def _normalize_params(raw_params: Any) -> dict[str, Any]:
    if raw_params is None:
        return {}
    if isinstance(raw_params, dict):
        return {str(k).lstrip(":"): v for k, v in raw_params.items()}
    if isinstance(raw_params, list):
        result: dict[str, Any] = {}
        for item in raw_params:
            if not isinstance(item, dict) or "name" not in item or "value" not in item:
                raise QueryGenerationError(
                    "Each entry in `params` array must contain `name` and `value`."
                )
            name = str(item["name"]).lstrip(":")
            if name:
                result[name] = item["value"]
        return result
    raise QueryGenerationError("`params` must be an array of {name, value} objects or a dict.")


def generate_select_query(
    schema: DatabaseSchema,
    question: str,
    *,
    api_key: str | None = None,
    base_url: str = DEFAULT_XAI_BASE_URL,
    model: str = DEFAULT_XAI_MODEL,
    client: Any | None = None,
) -> GeneratedQuery:
    """Call xAI's OpenAI-compatible API with schema-only context to generate parameterized SQL."""
    if not question or not question.strip():
        raise QueryGenerationError("Question cannot be empty.")

    if client is None:
        resolved_key = resolve_api_key(api_key)
        client = OpenAI(api_key=resolved_key, base_url=base_url, timeout=60.0)

    messages = build_messages(schema, question)

    try:
        response = client.chat.completions.create(
            model=model,
            messages=messages,
            temperature=0,
            response_format=_RESPONSE_JSON_SCHEMA,
        )
    except BadRequestError as exc:
        # Fallback to json_object if a model/endpoint rejects json_schema strict mode.
        msg = str(exc).lower()
        if "json_schema" in msg or "response_format" in msg:
            response = client.chat.completions.create(
                model=model,
                messages=messages,
                temperature=0,
                response_format={"type": "json_object"},
            )
        else:
            raise QueryGenerationError(f"xAI API request failed: {exc}") from exc
    except Exception as exc:
        raise QueryGenerationError(f"xAI API request failed: {exc}") from exc

    choices = getattr(response, "choices", None) or []
    if not choices:
        raise QueryGenerationError("xAI API returned no completion choices.")

    content = getattr(choices[0].message, "content", None)
    if not content:
        raise QueryGenerationError("xAI API returned an empty message content.")

    payload = _extract_json_payload(content)
    sql = str(payload.get("sql") or "").strip()
    explanation = str(payload.get("explanation") or "").strip()
    params = _normalize_params(payload.get("params"))

    if not sql:
        reason = explanation or "Model declined to generate a non-SELECT query."
        raise QueryGenerationError(reason)

    return GeneratedQuery(
        sql=sql,
        params=params,
        explanation=explanation,
        dialect=schema.dialect,
        model=model,
    )
