"""
"Copy Metadata" - Schema V3 node definition.

Copies all metadata from a source image file to a target image file
using the 'ime' Python module (read from source, sanitized for the
target format, merged into target).
"""

import json
import os

from comfy_api.latest import io

try:
    import ime
except ImportError:
    ime = None


class HondaCopyMetadata(io.ComfyNode):
    @classmethod
    def define_schema(cls) -> io.Schema:
        return io.Schema(
            node_id="Honda_CopyMetadata",
            display_name="🏷️ Copy Metadata",
            category="⚡️ Honda Nodes/🏷️ Metadata",
            description="Copies all metadata from a source image to a target image using the 'ime' Python module.",
            inputs=[
                io.String.Input(
                    "source_path",
                    default="",
                    display_name="Source Path",
                    tooltip="Absolute path to the image file to copy metadata from.",
                ),
                io.String.Input(
                    "target_path",
                    default="",
                    display_name="Target Path",
                    tooltip="Absolute path to the image file to copy metadata into (modified in-place).",
                ),
            ],
            outputs=[
                io.String.Output(display_name="Target Path"),
            ],
        )

    @classmethod
    def execute(cls, source_path: str, target_path: str) -> io.NodeOutput:
        source_path = (source_path or "").strip()
        target_path = (target_path or "").strip()
        if not source_path:
            raise ValueError("Source Path is empty. Please provide a valid path.")
        if not target_path:
            raise ValueError("Target Path is empty. Please provide a valid path.")
        if not os.path.exists(source_path):
            raise FileNotFoundError(f"Source file not found: {source_path}")
        if not os.path.exists(target_path):
            raise FileNotFoundError(f"Target file not found: {target_path}")

        if ime is None:
            raise FileNotFoundError(
                "The 'ime' Python module was not found. Install the 'image-metadata-editor-py' pip package into your ComfyUI Python environment."
            )

        from .format_translation import detect_format_from_file, sanitize_for_ime

        try:
            metadata = ime.read_metadata(source_path)
        except (RuntimeError, ValueError) as e:
            raise RuntimeError(f"ime failed reading source: {e}") from e

        target_format = detect_format_from_file(target_path)
        clean_meta = sanitize_for_ime(
            json.dumps(metadata), target_format if target_format != "unknown" else "jpg"
        )
        if not clean_meta:
            raise ValueError("Source file contains no metadata to copy.")

        try:
            ime.set_metadata(target_path, json.loads(clean_meta))
        except (RuntimeError, ValueError) as e:
            raise RuntimeError(f"ime failed writing target: {e}") from e

        return io.NodeOutput(target_path)
