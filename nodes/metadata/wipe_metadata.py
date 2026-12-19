"""
"Wipe Metadata" - Schema V3 node definition.

Removes all metadata (EXIF, custom keys, ICC profile, ancillary chunks)
from an image file using the 'ime' Python module. Counterpart to
Write Metadata; selective key removal is available there via Wipe Keys.
"""

import os
import shutil

from comfy_api.latest import io

try:
    import ime
except ImportError:
    ime = None


class HondaWipeMetadata(io.ComfyNode):
    @classmethod
    def define_schema(cls) -> io.Schema:
        return io.Schema(
            node_id="Honda_WipeMetadata",
            display_name="🏷️ Wipe Metadata",
            category="⚡️ Honda Nodes/🏷️ Metadata",
            description="Removes all metadata from an image file using the 'ime' Python module.",
            inputs=[
                io.String.Input(
                    "file_path",
                    default="",
                    display_name="File Path",
                    tooltip="Absolute path to the image file to wipe.",
                ),
                io.String.Input(
                    "output_path",
                    default="",
                    optional=True,
                    display_name="Output Path (optional)",
                    tooltip=(
                        "If provided, a wiped copy is written to this path and the "
                        "original is left untouched. Leave empty to wipe in-place."
                    ),
                ),
                io.Boolean.Input(
                    "dry_run",
                    default=False,
                    display_name="Dry Run",
                    tooltip="If enabled, validates the file but does not modify anything.",
                ),
            ],
            outputs=[
                io.String.Output(display_name="Result Path"),
            ],
        )

    @classmethod
    def execute(cls, file_path: str, output_path: str = "", dry_run: bool = False) -> io.NodeOutput:
        file_path = (file_path or "").strip()
        if not file_path:
            raise ValueError("File Path is empty. Please provide a valid path.")
        if not os.path.exists(file_path):
            raise FileNotFoundError(f"File not found: {file_path}")

        if ime is None:
            raise FileNotFoundError(
                "The 'ime' Python module was not found. Install the 'image-metadata-editor-py' pip package into your ComfyUI Python environment."
            )

        if dry_run:
            try:
                ime.wipe_metadata(file_path, dry_run=True)
            except (RuntimeError, ValueError) as e:
                raise RuntimeError(f"ime failed: {e}") from e
            return io.NodeOutput(file_path)

        out = (output_path or "").strip()
        target_path = out if out else file_path
        if out:
            shutil.copy2(file_path, out)

        try:
            ime.wipe_metadata(target_path)
        except (RuntimeError, ValueError) as e:
            raise RuntimeError(f"ime failed: {e}") from e

        return io.NodeOutput(target_path)
