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
            is_output_node=True,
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
                io.String.Input(
                    "wipe_keys",
                    default="[]",
                    multiline=True,
                    optional=True,
                    display_name="Wipe Keys (JSON list)",
                    tooltip=(
                        "JSON array of dot-notation metadata paths to remove before writing, "
                        "e.g. [\"custom.PngText.workflow\", \"exif.Artist\"]. Empty list = no wiping."
                    ),
                ),
            ],
            outputs=[
                io.String.Output(display_name="Result Path"),
            ],
        )

    @classmethod
    def execute(cls, file_path: str, metadata: str, output_path: str = "", wipe_keys: str = "[]") -> io.NodeOutput:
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
            raise ValueError(f"Invalid JSON in Metadata input: {e}") from e

        if not isinstance(data, dict):
            raise ValueError("Metadata must be a JSON object (dict), not an array or scalar.")

        if not data:
            raise ValueError("The JSON object must not be empty.")

        wipe_raw = (wipe_keys or "[]").strip()
        try:
            wipe_list = json.loads(wipe_raw)
        except json.JSONDecodeError as e:
            raise ValueError(f"Invalid JSON in Wipe Keys input: {e}") from e
        if not isinstance(wipe_list, list) or not all(isinstance(x, str) for x in wipe_list):
            raise ValueError("Wipe Keys must be a JSON array of strings (dot-notation paths).")

        from .format_translation import (
            delete_metadata_paths,
            detect_format_from_file,
            sanitize_for_ime,
        )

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

        if wipe_list:
            # ime.wipe_metadata removes everything (no per-key mode), so
            # selective wiping = read, delete paths, wipe, write back rest.
            try:
                existing = ime.read_metadata(target_path)
                cleaned = delete_metadata_paths(existing, wipe_list)
                ime.wipe_metadata(target_path)
                if cleaned:
                    ime.set_metadata(target_path, cleaned)
            except (RuntimeError, ValueError) as e:
                raise RuntimeError(f"ime failed wiping keys: {e}") from e

        try:
            ime.set_metadata(target_path, json.loads(clean_meta))
        except (RuntimeError, ValueError) as e:
            raise RuntimeError(f"ime failed: {e}") from e

        return io.NodeOutput(target_path)

