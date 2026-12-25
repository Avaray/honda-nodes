"""
"JSON Delete Key" - Schema V3 node definition.

Deletes a key from a JSON object using the 'jq' Python library.
"""

import json

from comfy_api.latest import io

from .utils import run_jq


class HondaJSONDeleteKey(io.ComfyNode):
    @classmethod
    def define_schema(cls) -> io.Schema:
        return io.Schema(
            node_id="Honda_JSONDeleteKey",
            display_name="📑 JSON Delete Key",
            category="⚡️ Honda Nodes/📑 JSON",
            description="Removes a specific key from a JSON object.",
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
                    default=".key_to_delete",
                    display_name="Key Path",
                    tooltip="The jq path for the key to remove, e.g., '.metadata.unwanted_tag'.",
                ),
            ],
            outputs=[
                io.String.Output(display_name="Result"),
            ],
        )

    @classmethod
    def execute(cls, json_data: str, key_path: str) -> io.NodeOutput:
        json_data = json_data or "{}"
        if not json_data.strip():
            return io.NodeOutput("{}")
            
        key_path = (key_path or "").strip()
        
        # Auto-prepend a dot if the user just typed a key name
        if key_path and key_path[0].isalnum():
            key_path = f".{key_path}"

        if not key_path:
            return io.NodeOutput(json_data)

        filter_expr = f"del({key_path})"

        try:
            results = run_jq(filter_expr, json_data)
            result = results[0] if results else None
            return io.NodeOutput(json.dumps(result, ensure_ascii=False, indent=2))
        except Exception as e:
            raise RuntimeError(f"jq failed: {e}") from e
