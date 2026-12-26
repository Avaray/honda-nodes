"""ComfyUI node previewing SVG strings as a thumbnail grid."""

from __future__ import annotations

import base64
import os
from io import BytesIO
from typing import Any

import numpy as np
from comfy_api.latest import io
from PIL import Image


def _first(value: Any, default: Any) -> Any:
    if isinstance(value, list):
        return value[0] if value else default
    return default if value is None else value


def _string_list(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        return [value]
    if isinstance(value, (list, tuple)):
        return [str(item) for item in value if item is not None]
    return [str(value)]


def _image_frames(value: Any) -> list[Any]:
    if value is None:
        return []
    # With is_input_list=True, one IMAGE batch arrives as [tensor].
    if isinstance(value, list):
        if len(value) == 1 and getattr(value[0], "ndim", None) == 4:
            return list(value[0])
        frames = []
        for item in value:
            if getattr(item, "ndim", None) == 4:
                frames.extend(list(item))
            elif item is not None:
                frames.append(item)
        return frames
    if getattr(value, "ndim", None) == 4:
        return list(value)
    return [value]


def _frame_data_uri(frame: Any) -> str:
    array = frame.cpu().numpy() if hasattr(frame, "cpu") else np.asarray(frame)
    array = np.clip(255.0 * array, 0, 255).astype(np.uint8)
    if array.ndim == 2:
        image = Image.fromarray(array, mode="L")
    elif array.shape[2] == 1:
        image = Image.fromarray(array[:, :, 0], mode="L")
    elif array.shape[2] >= 4:
        image = Image.fromarray(array[:, :, :4], mode="RGBA")
    else:
        image = Image.fromarray(array[:, :, :3], mode="RGB")
    buffer = BytesIO()
    image.save(buffer, format="PNG")
    encoded = base64.b64encode(buffer.getvalue()).decode("ascii")
    return f"data:image/png;base64,{encoded}"


def _path_list(value: Any) -> list[str]:
    # With is_input_list=True, an ARRAY input arrives wrapped in the
    # scheduling list: [[path1, path2, ...]].
    if isinstance(value, list) and len(value) == 1 and isinstance(value[0], (list, tuple)):
        value = value[0]
    return _string_list(value)


class HondaSVGPreview(io.ComfyNode):
    @classmethod
    def define_schema(cls) -> io.Schema:
        return io.Schema(
            node_id="Honda_SVGPreview",
            display_name="🖼 SVG Preview",
            category="⚡️ Honda Nodes/🖼 Image",
            description=(
                "Displays one or more SVG strings as a real vector thumbnail grid. "
                "Connect the SVG list and optional SVG Paths from Mono Pictogram to SVG."
            ),
            is_output_node=True,
            is_input_list=True,
            inputs=[
                io.String.Input(
                    "svg",
                    force_input=True,
                    display_name="SVG",
                    tooltip="One SVG string or a list of SVG strings.",
                ),
                io.Array.Input(
                    "svg_paths",
                    optional=True,
                    display_name="SVG Paths",
                    tooltip="Optional saved SVG paths shown as filenames under thumbnails.",
                ),
                io.Combo.Input(
                    "background",
                    options=["white", "black", "transparent"],
                    default="white",
                    display_name="Background",
                ),
                io.Int.Input(
                    "thumbnail_size",
                    default=160,
                    min=48,
                    max=512,
                    step=8,
                    display_name="Thumbnail Size",
                ),
                io.Boolean.Input(
                    "show_small_sizes",
                    default=False,
                    display_name="Show 24-128 px Sizes",
                ),
                io.Boolean.Input(
                    "show_filenames",
                    default=True,
                    display_name="Show Filenames",
                ),
                io.Image.Input(
                    "original_image",
                    optional=True,
                    display_name="Original Image",
                    tooltip="Optional original image batch for side-by-side comparison.",
                ),
                io.Boolean.Input(
                    "show_originals",
                    default=False,
                    display_name="Show Originals Side by Side",
                ),
            ],
            outputs=[
                io.String.Output(display_name="SVG", is_output_list=True),
            ],
        )

    @classmethod
    def execute(
        cls,
        svg: Any,
        svg_paths: Any = None,
        background: Any = "white",
        thumbnail_size: Any = 160,
        show_small_sizes: Any = False,
        show_filenames: Any = True,
        original_image: Any = None,
        show_originals: Any = False,
    ) -> io.NodeOutput:
        svgs = _string_list(svg)
        paths = _path_list(svg_paths)
        show_originals_value = bool(_first(show_originals, False))
        originals = _image_frames(original_image) if show_originals_value else []
        items = []
        for index, svg_text in enumerate(svgs):
            path = paths[index] if index < len(paths) else ""
            items.append(
                {
                    "svg": svg_text,
                    "filename": os.path.basename(path) if path else f"SVG {index + 1}",
                    "path": path,
                    "original": (
                        _frame_data_uri(originals[index])
                        if index < len(originals)
                        else ""
                    ),
                }
            )
        payload = {
            "items": items,
            "background": str(_first(background, "white")),
            "thumbnail_size": int(_first(thumbnail_size, 160)),
            "show_small_sizes": bool(_first(show_small_sizes, False)),
            "show_filenames": bool(_first(show_filenames, True)),
            "show_originals": show_originals_value,
        }
        return io.NodeOutput(svgs, ui={"honda_svg_preview": [payload]})
