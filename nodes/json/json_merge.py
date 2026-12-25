"""
"JSON Merge" - Schema V3 node definition.

Merges two JSON objects together deeply using the 'jq' Python library.
"""

import json

from comfy_api.latest import io

from .utils import run_jq_value


class HondaJSONMerge(io.ComfyNode):
    @classmethod
    def define_schema(cls) -> io.Schema:
        return io.Schema(
            node_id="Honda_JSONMerge",
            display_name="📑 JSON Merge",
            category="⚡️ Honda Nodes/📑 JSON",
            description="Merges two JSON objects deeply.",
            inputs=[
                io.String.Input(
                    "json_a",
                    default="{}",
                    multiline=True,
                    display_name="JSON A",
                    tooltip="The first JSON object.",
                ),
                io.String.Input(
                    "json_b",
                    default="{}",
                    multiline=True,
                    display_name="JSON B",
                    tooltip="The second JSON object. Its keys will overwrite keys in JSON A.",
                ),
            ],
            outputs=[
                io.String.Output(display_name="Result"),
            ],
        )

    @classmethod
    def execute(cls, json_a: str, json_b: str) -> io.NodeOutput:
        json_a = json_a or "{}"
        json_b = json_b or "{}"
        
        if not json_a.strip():
            json_a = "{}"
        if not json_b.strip():
            json_b = "{}"

        try:
            result = run_jq_value(".[0] * .[1]", [json.loads(json_a), json.loads(json_b)])
            return io.NodeOutput(json.dumps(result, ensure_ascii=False, indent=2))
        except Exception as e:
            raise RuntimeError(f"jq failed: {e}") from e
