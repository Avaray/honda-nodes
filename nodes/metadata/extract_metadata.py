import json
import os

from comfy_api.latest import io

from .format_translation import file_signature

try:
    import ime
except ImportError:
    ime = None

class HondaExtractMetadata(io.ComfyNode):
    @classmethod
    def define_schema(cls) -> io.Schema:
        return io.Schema(
            node_id="Honda_ExtractMetadata",
            display_name="🏷️ Extract Metadata",
            category="⚡️ Honda Nodes/🏷️ Metadata",
            description="Extracts metadata from image and video files using the 'ime' Python module.",
            # Output node: runs even when nothing is connected to "Output",
            # so the in-node preview always works.
            is_output_node=True,
            inputs=[
                io.String.Input(
                    "file_path",
                    default="",
                    display_name="File Path",
                    tooltip="Path to the image or video file.",
                ),
            ],
            outputs=[
                io.String.Output(display_name="Output"),
                io.String.Output(display_name="Info"),
            ],
        )

    @classmethod
    def fingerprint_inputs(cls, file_path: str = "", **kwargs) -> str:
        return file_signature(file_path or "")

    @classmethod
    def execute(cls, file_path: str, **kwargs) -> io.NodeOutput:
        if not file_path:
            raise ValueError("File path is empty. Please provide a valid file path.")
            
        file_path = file_path.strip()
        if not os.path.exists(file_path):
            raise FileNotFoundError(f"File not found: {file_path}")

        if ime is None:
            raise FileNotFoundError(
                "The 'ime' Python module was not found. Install the 'image-metadata-editor-py' pip package into your ComfyUI Python "
                "environment."
            )

        try:
            metadata = ime.read_metadata(file_path)
        except (RuntimeError, ValueError) as e:
            raise RuntimeError(f"Error executing ime: {e}") from e

        text = json.dumps(metadata, indent=2, ensure_ascii=False)

        try:
            info_text = json.dumps(ime.info(file_path), indent=2, ensure_ascii=False, default=str)
        except Exception:
            info_text = "{}"

        # The frontend (extract_metadata.js) reads these keys in onExecuted():
        #   resolved_path  -> the path this run actually used (also when it came from a link)
        #   metadata_text  -> what goes into the preview box
        return io.NodeOutput(
            text,
            info_text,
            ui={
                "resolved_path": (file_path,),
                "metadata_text": (text,),
            },
        )
