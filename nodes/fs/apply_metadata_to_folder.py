"""
"Apply Metadata to Folder" - Schema V3 node definition.

Batch-writes the same metadata JSON into every matching file in a
directory using the 'ime' Python module, with a JSON report of
applied files and per-file errors.
"""

import fnmatch
import hashlib
import json
import os

from comfy_api.latest import io

try:
    import ime
except ImportError:
    ime = None


class HondaApplyMetadataToFolder(io.ComfyNode):
    @classmethod
    def define_schema(cls) -> io.Schema:
        return io.Schema(
            node_id="Honda_ApplyMetadataToFolder",
            display_name="📂 Apply Metadata to Folder",
            category="⚡️ Honda Nodes/📂 File System",
            description="Batch-writes metadata JSON into all matching files in a folder (in-place) and reports the result.",
            inputs=[
                io.String.Input(
                    "directory",
                    default="",
                    display_name="Directory",
                    tooltip="Absolute path to the folder with files to process.",
                ),
                io.String.Input(
                    "metadata",
                    default="{}",
                    multiline=True,
                    display_name="Metadata (JSON)",
                    tooltip="Metadata JSON to merge into every matching file (same format as Write Metadata).",
                ),
                io.String.Input(
                    "file_filter",
                    default="*",
                    display_name="Filter",
                    tooltip="Glob pattern to filter files (e.g., *.png).",
                ),
                io.Boolean.Input(
                    "recursive",
                    default=False,
                    display_name="Recursive",
                    tooltip="If enabled, also processes files in subdirectories.",
                ),
            ],
            outputs=[
                io.String.Output(display_name="Report (JSON)"),
                io.Int.Output(display_name="Applied Count"),
            ],
        )

    @classmethod
    def fingerprint_inputs(cls, directory: str = "", metadata: str = "", file_filter: str = "*", recursive: bool = False, **kwargs) -> str:
        # Re-run when the folder contents or the payload change (files are
        # external state; input-value caching would otherwise go stale).
        from .watch_folder import _signature

        h = hashlib.sha256()
        h.update(_signature(directory, file_filter, recursive).encode())
        h.update(f"|{metadata}|{recursive}".encode())
        return h.hexdigest()

    @classmethod
    def execute(
        cls,
        directory: str,
        metadata: str,
        file_filter: str = "*",
        recursive: bool = False,
    ) -> io.NodeOutput:
        directory = (directory or "").strip()
        if not directory:
            raise ValueError("Directory is empty. Please provide a valid path.")
        if not os.path.isdir(directory):
            raise FileNotFoundError(f"Directory not found: {directory}")

        metadata = (metadata or "").strip()
        try:
            data = json.loads(metadata)
        except json.JSONDecodeError as e:
            raise ValueError(f"Invalid JSON in Metadata input: {e}") from e
        if not isinstance(data, dict):
            raise ValueError("Metadata must be a JSON object (dict), not an array or scalar.")
        if not data:
            raise ValueError("The JSON object must not be empty.")

        if ime is None:
            raise FileNotFoundError(
                "The 'ime' Python module was not found. Install the 'image-metadata-editor-py' pip package into your ComfyUI Python environment."
            )

        from ..metadata.format_translation import detect_format_from_file, sanitize_for_ime

        file_filter = (file_filter or "*").strip()
        files: list[str] = []
        if recursive:
            for root, dirs, names in os.walk(directory):
                dirs.sort()
                for name in sorted(names):
                    if fnmatch.fnmatch(name, file_filter):
                        files.append(os.path.join(root, name))
        else:
            for entry in sorted(os.scandir(directory), key=lambda e: e.name):
                if entry.is_file() and fnmatch.fnmatch(entry.name, file_filter):
                    files.append(entry.path)

        applied: list[str] = []
        errors: list[dict] = []
        for path in files:
            target_format = detect_format_from_file(path)
            clean_meta = sanitize_for_ime(
                json.dumps(data), target_format if target_format != "unknown" else "jpg"
            )
            if not clean_meta:
                errors.append({"file": path, "error": "Metadata contains no valid 'exif' or 'custom' keys after sanitization."})
                continue
            try:
                ime.set_metadata(path, json.loads(clean_meta))
                applied.append(path)
            except (RuntimeError, ValueError) as e:
                errors.append({"file": path, "error": str(e)})

        report = {"applied": applied, "errors": errors}
        return io.NodeOutput(json.dumps(report, indent=2, ensure_ascii=False), len(applied))
