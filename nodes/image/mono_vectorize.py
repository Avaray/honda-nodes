"""ComfyUI node converting mono-pictogram image batches to SVG."""

from __future__ import annotations

import json
import os
import re

import folder_paths
import numpy as np
import torch
from comfy_api.latest import io
from PIL import Image

from .mono_vectorize_logic import (
    ALGORITHM_NAME,
    MonoVectorizeConfig,
    vectorize_mono_image,
)


def _safe_prefix(value: str) -> str:
    prefix = re.sub(r"[^A-Za-z0-9._-]+", "-", (value or "").strip()).strip("-._")
    return prefix or "mono-pictogram"


def _next_counter(directory: str, prefix: str) -> int:
    counter = 1
    pattern = re.compile(rf"^{re.escape(prefix)}_(\d+)\.svg$")
    try:
        names = os.listdir(directory)
    except OSError:
        return counter
    for name in names:
        match = pattern.match(name)
        if match:
            counter = max(counter, int(match.group(1)) + 1)
    return counter


class HondaMonoPictogramToSVG(io.ComfyNode):
    @classmethod
    def define_schema(cls) -> io.Schema:
        return io.Schema(
            node_id="Honda_MonoPictogramToSVG",
            display_name="🖼 Mono Pictogram to SVG",
            category="⚡️ Honda Nodes/🖼 Image",
            description=(
                "Vectorizes a black-on-white or transparent mono-pictogram "
                "image batch into normalized currentColor SVG files. "
                "Uses the Makumba Algorithm; defaults are cleanup 12 and epsilon 1.0."
            ),
            is_output_node=True,
            inputs=[
                io.Image.Input("image", display_name="Image"),
                io.String.Input(
                    "filename_prefix",
                    default="mono-pictogram",
                    display_name="Filename Prefix",
                    tooltip="Saved as PREFIX_00001.svg, PREFIX_00002.svg, and so on. Connect Batch ID text here to stamp a whole run.",
                ),
                io.String.Input(
                    "output_directory",
                    default="",
                    optional=True,
                    force_input=True,
                    display_name="Output Directory",
                    tooltip="Absolute directory for SVG files. Empty uses the ComfyUI output directory.",
                ),
                io.Boolean.Input("save_svg", default=True, display_name="Save SVG"),
                io.Int.Input(
                    "cleanup",
                    default=12,
                    min=0,
                    max=10000,
                    display_name="Cleanup Area",
                    tooltip="Remove foreground components and fill holes smaller than this many source pixels.",
                ),
                io.Float.Input(
                    "epsilon",
                    default=1.0,
                    min=0.0,
                    max=10.0,
                    step=0.05,
                    display_name="Simplify Epsilon",
                    tooltip="Contour simplification strength. Higher values make smaller files but round and distort details.",
                ),
                io.Combo.Input(
                    "threshold_mode",
                    options=["auto (Otsu)", "fixed"],
                    default="auto (Otsu)",
                    display_name="Threshold Mode",
                ),
                io.Int.Input(
                    "threshold",
                    default=128,
                    min=1,
                    max=255,
                    display_name="Fixed Threshold",
                    tooltip="Used only when Threshold Mode is fixed.",
                ),
                io.Int.Input(
                    "canvas_size",
                    default=512,
                    min=24,
                    max=4096,
                    display_name="Canvas Size",
                    tooltip="Square SVG viewBox size.",
                ),
                io.Float.Input(
                    "padding_percent",
                    default=6.25,
                    min=0.0,
                    max=49.0,
                    step=0.25,
                    display_name="Padding %",
                    tooltip="Padding on each side as a percentage of the canvas.",
                ),
                io.Boolean.Input("smooth", default=True, display_name="Smooth Curves"),
                io.Boolean.Input(
                    "corner_detection", default=True, display_name="Corner Detection",
                    tooltip="Preserve sharp corners instead of rounding them.",
                ),
                io.Float.Input(
                    "corner_angle", default=115.0, min=30.0, max=175.0, step=1.0,
                    display_name="Corner Angle",
                    tooltip="Vertices at or below this interior angle are treated as corners.",
                ),
                io.Boolean.Input(
                    "limit_curve_offset", default=True, display_name="Limit Curve Offset",
                    tooltip="Prevent smoothing curves from pulling large shapes inward.",
                ),
                io.Float.Input(
                    "max_curve_offset", default=2.0, min=0.0, max=20.0, step=0.25,
                    display_name="Max Curve Offset",
                ),
                io.Boolean.Input(
                    "segment_length_smoothing", default=True,
                    display_name="Segment-Length Smoothing",
                    tooltip="Round short arc segments more than long straight walls.",
                ),
                io.Boolean.Input(
                    "bezier_fitting", default=True, display_name="Bezier Fitting",
                    tooltip="Fit cubic Bezier curves to the original dense contour.",
                ),
                io.Boolean.Input(
                    "render_back_selection", default=True,
                    display_name="Render-Back Selection",
                    tooltip="Render candidates back to masks and keep the most faithful path per contour.",
                ),
            ],
            outputs=[
                io.String.Output(display_name="SVG", is_output_list=True),
                io.Array.Output(display_name="SVG Paths"),
                io.String.Output(display_name="Report JSON"),
            ],
        )

    @classmethod
    def execute(
        cls,
        image: torch.Tensor,
        filename_prefix: str = "mono-pictogram",
        output_directory: str = "",
        save_svg: bool = True,
        cleanup: int = 12,
        epsilon: float = 1.0,
        threshold_mode: str = "auto (Otsu)",
        threshold: int = 128,
        canvas_size: int = 512,
        padding_percent: float = 6.25,
        smooth: bool = True,
        corner_detection: bool = True,
        corner_angle: float = 115.0,
        limit_curve_offset: bool = True,
        max_curve_offset: float = 2.0,
        segment_length_smoothing: bool = True,
        bezier_fitting: bool = True,
        render_back_selection: bool = True,
    ) -> io.NodeOutput:
        config = MonoVectorizeConfig(
            canvas_size=int(canvas_size),
            padding_ratio=float(padding_percent) / 100.0,
            threshold=int(threshold) if threshold_mode == "fixed" else None,
            min_component_area=int(cleanup),
            min_hole_area=int(cleanup),
            simplify_epsilon=float(epsilon),
            smooth=bool(smooth),
            corner_detection=bool(corner_detection),
            corner_angle=float(corner_angle),
            limit_curve_offset=bool(limit_curve_offset),
            max_curve_offset=float(max_curve_offset),
            segment_length_smoothing=bool(segment_length_smoothing),
            bezier_fitting=bool(bezier_fitting),
            render_back_selection=bool(render_back_selection),
        )
        prefix = _safe_prefix(filename_prefix)
        directory = (output_directory or folder_paths.get_output_directory()).strip()
        if save_svg:
            os.makedirs(directory, exist_ok=True)
            counter = _next_counter(directory, prefix)
        else:
            counter = 1

        svgs: list[str] = []
        paths: list[str] = []
        files: list[dict] = []
        for index, frame in enumerate(image):
            array = np.clip(255.0 * frame.cpu().numpy(), 0, 255).astype(np.uint8)
            if array.ndim == 2:
                pil_image = Image.fromarray(array, mode="L")
            elif array.shape[2] == 1:
                pil_image = Image.fromarray(array[:, :, 0], mode="L")
            elif array.shape[2] >= 4:
                pil_image = Image.fromarray(array[:, :, :4], mode="RGBA")
            else:
                pil_image = Image.fromarray(array[:, :, :3], mode="RGB")

            result = vectorize_mono_image(pil_image, config)
            svgs.append(result.svg)
            entry = {"index": index, "metrics": result.metrics}
            if save_svg:
                path = os.path.join(directory, f"{prefix}_{counter + index:05d}.svg")
                with open(path, "w", encoding="utf-8") as handle:
                    handle.write(result.svg)
                paths.append(path)
                entry["path"] = path
            files.append(entry)

        report = {
            "algorithm": ALGORITHM_NAME,
            "family": "mono-pictogram",
            "config": {
                "cleanup": int(cleanup),
                "epsilon": float(epsilon),
                "threshold_mode": threshold_mode,
                "threshold": int(threshold) if threshold_mode == "fixed" else None,
                "canvas_size": int(canvas_size),
                "padding_percent": float(padding_percent),
                "smooth": bool(smooth),
            },
            "summary": {"converted": len(svgs), "saved": len(paths)},
            "files": files,
        }
        return io.NodeOutput(svgs, paths, json.dumps(report, indent=2))
