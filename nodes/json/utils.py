import json

import jq as _jq


def run_jq(filter_expr: str, json_text: str, args: dict | None = None) -> list:
    """Run a jq filter against JSON text using the jq Python bindings.

    Returns every output value produced by the filter.
    Raises ValueError on an invalid filter or invalid JSON input.
    """
    program = _jq.compile(filter_expr, args=args or {})
    return program.input_text(json_text).all()


def run_jq_value(filter_expr: str, value, args: dict | None = None):
    """Run a jq filter against an already-parsed Python value, returning the first output."""
    program = _jq.compile(filter_expr, args=args or {})
    results = program.input_value(value).all()
    return results[0] if results else None


def format_jq_results(results: list, raw: bool = False) -> str:
    lines = []
    for value in results:
        if raw and isinstance(value, str):
            lines.append(value)
        else:
            lines.append(json.dumps(value, ensure_ascii=False, indent=2))
    return "\n".join(lines).strip()
