"""
"Rename by Metadata" - Schema V3 node definition.

Renames matching files in a directory using a filename template whose
{placeholders} are filled from each file's metadata, e.g.
"{custom.PngText.Client}_{counter}.{ext}". Also supports {name}
(original stem), {parent} (immediate parent folder name) and {counter}
(1-based sequence). Collisions and missing placeholders are reported
per file instead of aborting the batch.
"""

import fnmatch
import hashlib
import json
import os
import re

from comfy_api.latest import io

try:
    import ime
except ImportError:
    ime = None


def _sanitize_segment(text: str) -> str:
    return "".join("_" if ch in '\\/:*?"<>|' else ch for ch in text).strip()


def _render_pattern(pattern: str, values: dict) -> str:
    """Substitute {placeholders} from values; dotted keys stay literal.

    str.format() would read {a.b} as attribute access, so render manually.
    Raises KeyError with the missing placeholder name.
    """

    def repl(match):
        key = match.group(1)
        if key not in values:
            raise KeyError(key)
        return values[key]

    return re.sub(r"\{([^{}]+)\}", repl, pattern)


class HondaRenameByMetadata(io.ComfyNode):
    @classmethod
    def define_schema(cls) -> io.Schema:
        return io.Schema(
            node_id="Honda_RenameByMetadata",
            display_name="📂 Rename by Metadata",
            category="⚡️ Honda Nodes/📂 File System",
            description="Renames files in a folder using a template filled from each file's metadata.",
            inputs=[
                io.String.Input(
                    "directory",
                    default="",
                    display_name="Directory",
                    tooltip="Absolute path to the folder with files to rename.",
                ),
                io.String.Input(
                    "pattern",
                    default="{counter}_{name}.{ext}",
                    display_name="Name Pattern",
                    tooltip=(
                        "Filename template. Placeholders: {counter}, {name}, {ext}, {parent}, "
                        "and dot-notation metadata paths like {custom.PngText.Client}."
                    ),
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
                io.Boolean.Input(
                    "dry_run",
                    default=False,
                    display_name="Dry Run",
                    tooltip="If enabled, reports planned renames without changing any files.",
                ),
            ],
            outputs=[
                io.String.Output(display_name="Report (JSON)"),
                io.Int.Output(display_name="Renamed Count"),
            ],
        )

    @classmethod
    def fingerprint_inputs(cls, directory: str = "", pattern: str = "", file_filter: str = "*", recursive: bool = False, dry_run: bool = False, **kwargs) -> str:
        # Re-run when the folder contents or the template change (renames
        # depend on file metadata, which is external state).
        from .watch_folder import _signature

        h = hashlib.sha256()
        h.update(_signature(directory, file_filter, recursive).encode())
        h.update(f"|{pattern}|{recursive}|{dry_run}".encode())
        return h.hexdigest()

    @classmethod
    def execute(
        cls,
        directory: str,
        pattern: str,
        file_filter: str = "*",
        recursive: bool = False,
        dry_run: bool = False,
    ) -> io.NodeOutput:
        directory = (directory or "").strip()
        if not directory:
            raise ValueError("Directory is empty. Please provide a valid path.")
        if not os.path.isdir(directory):
            raise FileNotFoundError(f"Directory not found: {directory}")
        pattern = (pattern or "").strip()
        if not pattern:
            raise ValueError("Name Pattern is empty. Please provide a template.")

        if ime is None:
            raise FileNotFoundError(
                "The 'ime' Python module was not found. Install the 'image-metadata-editor-py' pip package into your ComfyUI Python environment."
            )

        from ..metadata.format_translation import flatten_metadata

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

        renamed: list[dict] = []
        errors: list[dict] = []
        counter = 0
        for path in files:
            counter += 1
            try:
                metadata = ime.read_metadata(path)
            except (RuntimeError, ValueError) as e:
                errors.append({"file": path, "error": str(e)})
                continue

            values = {
                "counter": str(counter),
                "name": os.path.splitext(os.path.basename(path))[0],
                "ext": os.path.splitext(path)[1].lstrip("."),
                "parent": os.path.basename(os.path.dirname(path)),
            }
            for key, value in flatten_metadata(metadata).items():
                values[key] = "" if value is None else str(value)

            try:
                rendered = _render_pattern(pattern, values)
            except KeyError as e:
                errors.append({"file": path, "error": f"Missing placeholder: {e}"})
                continue

            new_name = _sanitize_segment(rendered)
            if not new_name or new_name in (".", ".."):
                errors.append({"file": path, "error": f"Rendered filename is empty or invalid: {rendered!r}"})
                continue

            target = os.path.join(os.path.dirname(path), new_name)
            if target == path:
                continue
            if os.path.exists(target):
                errors.append({"file": path, "error": f"Target already exists: {target}"})
                continue

            if not dry_run:
                try:
                    os.rename(path, target)
                except OSError as e:
                    errors.append({"file": path, "error": str(e)})
                    continue
            renamed.append({"from": path, "to": target})

        report = {"renamed": renamed, "errors": errors}
        return io.NodeOutput(json.dumps(report, indent=2, ensure_ascii=False), len(renamed))
