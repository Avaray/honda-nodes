"""
"JSON Set Key" - Schema V3 node definition.

Sets or updates a key in a JSON object using the 'jq' Python library.
"""

import json

from comfy_api.latest import io

from .utils import run_jq


class HondaJSONSetKey(io.ComfyNode):
    @classmethod
    def define_schema(cls) -> io.Schema:
        return io.Schema(
            node_id="Honda_JSONSetKey",
            display_name="📑 JSON Set Key",
            category="⚡️ Honda Nodes/📑 JSON",
            description="Sets or updates a value at a specific key path in a JSON string.",
            inputs=[
                io.String.Input(
                    "json_data",
                    default="{}",
                    multiline=True,
                    display_name="JSON Data",
                    tooltip="The JSON string to modify.",
                ),
                io.String.Input(
                    "key_path",
                    default=".new_key",
                    display_name="Key Path",
                    tooltip="The jq path for the key, e.g., '.metadata.title' or '.name'.",
                ),
                io.String.Input(
                    "value",
                    default="my value",
                    multiline=True,
                    display_name="Value",
                    tooltip="The value to set.",
                ),
                io.Boolean.Input(
                    "is_json_value",
                    default=False,
                    display_name="Is JSON/Number?",
                    tooltip="Enable if the value is a number, boolean, or raw JSON object instead of a string.",
                ),
            ],
            outputs=[
                io.String.Output(display_name="Result"),
            ],
        )

    @classmethod
    def execute(cls, json_data: str, key_path: str, value: str, is_json_value: bool) -> io.NodeOutput:
        json_data = json_data or "{}"
        if not json_data.strip():
            json_data = "{}"
            
        key_path = (key_path or ".").strip()
        
        # Auto-prepend a dot if the user just typed a key name
        if key_path and key_path[0].isalnum():
            key_path = f".{key_path}"

        value = value or ""

        # If is_json_value is True, the value is parsed as JSON (defaulting
        # to null when empty); otherwise it is passed as a plain string.
        if is_json_value and not value.strip():
            value = "null"
        if is_json_value:
            try:
                parsed_value = json.loads(value)
            except json.JSONDecodeError as e:
                raise ValueError(f"Invalid JSON in Value input: {e}") from e
        else:
            parsed_value = value

        try:
            results = run_jq(f"{key_path} = $val", json_data, args={"val": parsed_value})
            result = results[0] if results else None
            return io.NodeOutput(json.dumps(result, ensure_ascii=False, indent=2))
        except Exception as e:
            raise RuntimeError(f"jq failed: {e}") from e
