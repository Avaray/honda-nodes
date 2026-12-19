"""
"Write Metadata" - Schema V3 node definition.

Uses the 'ime' Python module to inject metadata (key=value pairs) into an image file.
"""

import json
import os
import shutil

from comfy_api.latest import io

try:
    import ime
except ImportError:
    ime = None


class HondaWriteMetadata(io.ComfyNode):
    @classmethod
    def define_schema(cls) -> io.Schema:
        return io.Schema(
            node_id="Honda_WriteMetadata",
            display_name="🏷️ Write Metadata",
            category="⚡️ Honda Nodes/🏷️ Metadata",
            description=(
                "Injects metadata tags into an image file using the 'ime' Python module. "
                "Accepts a JSON object string where each key-value pair is written as metadata. "
                "Operates in-place by default; provide an Output Path to leave the original untouched."
            ),
            inputs=[
                io.String.Input(
                    "file_path",
                    default="",
                    display_name="File Path",
                    tooltip="Absolute path to the target JPEG or PNG file.",
                ),
                io.String.Input(
                    "metadata",
                    default="{}",
                    multiline=True,
                    display_name="Metadata (JSON)",
                    tooltip=(
                        "A JSON object to merge into the metadata via 'ime'.\n"
                        "Example: {\"exif\": {\"Artist\": \"John\"}, \"custom\": {\"UserComment\": {\"rating\": 5}}}\n"
                        "Use the correct structure for the image format (e.g. PngText for PNGs)."
                    ),
                ),
                io.String.Input(
                    "output_path",
                    default="",
                    optional=True,
                    display_name="Output Path (optional)",
                    tooltip=(
                        "If provided, ime writes the result to this path instead of modifying "
                        "the source file in-place. Leave empty to edit in-place."
                    ),
                ),
            ],
            outputs=[
                io.String.Output(display_name="Result Path"),
            ],
        )

    @classmethod
    def execute(cls, file_path: str, metadata: str, output_path: str = "") -> io.NodeOutput:
        file_path = (file_path or "").strip()
        if not file_path:
            raise ValueError("File Path is empty. Please provide a valid path.")
        if not os.path.exists(file_path):
            raise FileNotFoundError(f"File not found: {file_path}")

        # Parse the JSON input early to validate it
        metadata = (metadata or "{}").strip()
        try:
            data = json.loads(metadata)
        except json.JSONDecodeError as e:
            raise ValueError(f"Invalid JSON in Metadata input: {e}")

        if not isinstance(data, dict):
            raise ValueError("Metadata must be a JSON object (dict), not an array or scalar.")

        if not data:
            raise ValueError("The JSON object must not be empty.")

        from .format_translation import detect_format_from_file, sanitize_for_ime

        target_format = detect_format_from_file(file_path)
        clean_meta = sanitize_for_ime(metadata, target_format if target_format != "unknown" else "jpg")

        if not clean_meta:
            raise ValueError("Metadata contains no valid 'exif' or 'custom' keys after sanitization.")

        if ime is None:
            raise FileNotFoundError(
                "The 'ime' Python module was not found. Install the 'image-metadata-editor-py' pip package into your ComfyUI Python environment."
            )

        out = (output_path or "").strip()
        target_path = out if out else file_path
        if out:
            shutil.copy2(file_path, out)

        try:
            ime.set_metadata(target_path, json.loads(clean_meta))
        except (RuntimeError, ValueError) as e:
            raise RuntimeError(f"ime failed: {e}")

        return io.NodeOutput(target_path)

