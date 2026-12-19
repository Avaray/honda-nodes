"""
"Metadata Diff" - Schema V3 node definition.

Compares two metadata JSON strings and returns a structural diff
(added / removed / changed keys with dot-notation paths).
"""

import json

from comfy_api.latest import io

from .format_translation import diff_metadata


def _parse(name: str, text: str):
    text = (text or "").strip()
    if not text:
        return {}
    try:
        return json.loads(text)
    except json.JSONDecodeError as e:
        raise ValueError(f"Invalid JSON in {name}: {e}") from e


class HondaMetadataDiff(io.ComfyNode):
    @classmethod
    def define_schema(cls) -> io.Schema:
        return io.Schema(
            node_id="Honda_MetadataDiff",
            display_name="🏷️ Metadata Diff",
            category="⚡️ Honda Nodes/🏷️ Metadata",
            description="Compares two metadata JSON strings and returns added/removed/changed keys as JSON.",
            inputs=[
                io.String.Input(
                    "metadata_a",
                    default="{}",
                    multiline=True,
                    display_name="Metadata A (old)",
                    tooltip="The base ('old') metadata JSON to compare from.",
                ),
                io.String.Input(
                    "metadata_b",
                    default="{}",
                    multiline=True,
                    display_name="Metadata B (new)",
                    tooltip="The target ('new') metadata JSON to compare against.",
                ),
            ],
            outputs=[
                io.String.Output(display_name="Diff (JSON)"),
            ],
        )

    @classmethod
    def execute(cls, metadata_a: str, metadata_b: str) -> io.NodeOutput:
        a = _parse("Metadata A", metadata_a)
        b = _parse("Metadata B", metadata_b)
        diff = diff_metadata(a, b)
        return io.NodeOutput(json.dumps(diff, indent=2, ensure_ascii=False))
