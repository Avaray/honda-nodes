"""
ComfyUI workflow embedding nodes.

Extract: reads a ComfyUI workflow JSON embedded in an image's metadata
(PNG text "workflow", or inside the JPEG/WebP UserComment JSON blob).
Embed: writes a workflow JSON into an image's metadata in the format
convention for the target file type. Both go through the 'ime' module.
"""

import json
import os
import shutil

from comfy_api.latest import io

try:
    import ime
except ImportError:
    ime = None


def _check_file(file_path: str) -> str:
    file_path = (file_path or "").strip()
    if not file_path:
        raise ValueError("File Path is empty. Please provide a valid path.")
    if not os.path.exists(file_path):
        raise FileNotFoundError(f"File not found: {file_path}")
    if ime is None:
        raise FileNotFoundError(
            "The 'ime' Python module was not found. Install the 'image-metadata-editor-py' pip package into your ComfyUI Python environment."
        )
    return file_path


def _extract_workflow_from_metadata(metadata: dict) -> str:
    custom = metadata.get("custom", {}) if isinstance(metadata, dict) else {}
    if not isinstance(custom, dict):
        return ""
    png_text = custom.get("PngText", {})
    if isinstance(png_text, dict):
        wf = png_text.get("workflow")
        # ime parses JSON-looking chunk values on read, so this may already
        # be a dict rather than the raw JSON string.
        if isinstance(wf, str) and wf.strip():
            return wf
        if isinstance(wf, (dict, list)):
            return json.dumps(wf, indent=2, ensure_ascii=False)
    user_comment = custom.get("UserComment")
    if isinstance(user_comment, dict):
        wf = user_comment.get("workflow")
        if wf is not None:
            return wf if isinstance(wf, str) else json.dumps(wf, indent=2, ensure_ascii=False)
    if isinstance(user_comment, str) and user_comment.strip():
        try:
            blob = json.loads(user_comment)
        except json.JSONDecodeError:
            return ""
        if isinstance(blob, dict) and isinstance(blob.get("workflow"), str):
            return blob["workflow"]
    return ""


class HondaExtractComfyuiWorkflow(io.ComfyNode):
    @classmethod
    def define_schema(cls) -> io.Schema:
        return io.Schema(
            node_id="Honda_ExtractComfyuiWorkflow",
            display_name="🏷️ Extract ComfyUI Workflow",
            category="⚡️ Honda Nodes/🏷️ Metadata",
            description="Extracts the embedded ComfyUI workflow JSON from an image file (empty string if none).",
            inputs=[
                io.String.Input(
                    "file_path",
                    default="",
                    display_name="File Path",
                    tooltip="Absolute path to an image with an embedded ComfyUI workflow.",
                ),
            ],
            outputs=[
                io.String.Output(display_name="Workflow (JSON)"),
            ],
        )

    @classmethod
    def execute(cls, file_path: str) -> io.NodeOutput:
        file_path = _check_file(file_path)
        try:
            metadata = ime.read_metadata(file_path)
        except (RuntimeError, ValueError) as e:
            raise RuntimeError(f"ime failed: {e}") from e
        return io.NodeOutput(_extract_workflow_from_metadata(metadata))


class HondaEmbedComfyuiWorkflow(io.ComfyNode):
    @classmethod
    def define_schema(cls) -> io.Schema:
        return io.Schema(
            node_id="Honda_EmbedComfyuiWorkflow",
            display_name="🏷️ Embed ComfyUI Workflow",
            category="⚡️ Honda Nodes/🏷️ Metadata",
            description="Embeds a ComfyUI workflow JSON into an image file's metadata using the 'ime' Python module.",
            inputs=[
                io.String.Input(
                    "file_path",
                    default="",
                    display_name="File Path",
                    tooltip="Absolute path to the target image file.",
                ),
                io.String.Input(
                    "workflow",
                    default="{}",
                    multiline=True,
                    display_name="Workflow (JSON)",
                    tooltip="The workflow JSON to embed (as saved by ComfyUI's Save/Export workflow).",
                ),
                io.String.Input(
                    "output_path",
                    default="",
                    optional=True,
                    display_name="Output Path (optional)",
                    tooltip=(
                        "If provided, the result is written to this path and the "
                        "original is left untouched. Leave empty to embed in-place."
                    ),
                ),
            ],
            outputs=[
                io.String.Output(display_name="Result Path"),
            ],
        )

    @classmethod
    def execute(cls, file_path: str, workflow: str, output_path: str = "") -> io.NodeOutput:
        file_path = _check_file(file_path)

        workflow = (workflow or "").strip()
        if not workflow:
            raise ValueError("Workflow is empty. Please provide a workflow JSON.")
        try:
            parsed = json.loads(workflow)
        except json.JSONDecodeError as e:
            raise ValueError(f"Invalid JSON in Workflow input: {e}") from e
        if not isinstance(parsed, dict):
            raise ValueError("Workflow must be a JSON object (dict), not an array or scalar.")
        # store the canonical compact form so extraction round-trips stably
        workflow_text = json.dumps(parsed, ensure_ascii=False, separators=(",", ":"))

        from .format_translation import detect_format_from_file, sanitize_for_ime

        target_format = detect_format_from_file(file_path)
        if target_format == "png":
            payload = {"custom": {"PngText": {"workflow": workflow_text}}}
        else:
            payload = {"custom": {"UserComment": {"workflow": workflow_text}}}
        clean_meta = sanitize_for_ime(
            json.dumps(payload), target_format if target_format != "unknown" else "jpg"
        )
        if not clean_meta:
            raise ValueError("Workflow could not be prepared for this file format.")

        out = (output_path or "").strip()
        target_path = out if out else file_path
        if out:
            shutil.copy2(file_path, out)

        try:
            ime.set_metadata(target_path, json.loads(clean_meta))
        except (RuntimeError, ValueError) as e:
            raise RuntimeError(f"ime failed: {e}") from e

        return io.NodeOutput(target_path)
