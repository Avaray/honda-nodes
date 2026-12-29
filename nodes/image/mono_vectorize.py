"""ComfyUI node converting mono-pictogram image batches to SVG."""

from __future__ import annotations

import json
import multiprocessing
import os
import re
from concurrent.futures import ProcessPoolExecutor

import folder_paths
import numpy as np
import torch
from comfy_api.latest import io
from PIL import Image

from .macumba_backend import convert_mono


def _vectorize_frame(job):
    """Worker-process entry: (mode, size, raw bytes, options) -> result.

    Spawn context is used by the caller so no CUDA/ComfyUI state is forked
    into workers; only plain image bytes and the options cross over.
    """
    mode, size, raw, options = job
    image = Image.frombytes(mode, size, raw)
    return convert_mono(image, options)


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
                "image batch into normalized currentColor SVG files with "
                "the Macumba Mono engine (macumba-svg package; optimal "
                "path with predictive line continuity). Defaults are "
                "cleanup 12 and epsilon 1.0."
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
                    "optimal_path", default=True, display_name="Optimal Path",
                    tooltip="Optimal-path engine: exact pixel boundary, DP polygon approximation and selective Bezier fitting. Off uses the legacy engine.",
                ),
                io.Boolean.Input(
                    "continuity", default=True, display_name="Line Continuity",
                    tooltip="Predictive line-continuity refit: removes one-pixel restarted-stroke glitches on long curves and straights.",
                ),
                io.Boolean.Input(
                    "compact_path", default=True, display_name="Compact Path",
                    tooltip="Shortest-form SVG path serialization with error-aware coordinate quantization.",
                ),
                io.Boolean.Input(
                    "semantic_detail_protection", default=True, display_name="Semantic Detail Protection",
                    tooltip="Protect structured small components/holes (eyes, windows, thin lines) from cleanup.",
                ),
                io.Boolean.Input(
                    "fair_curve", default=True, display_name="Fair Curve",
                    tooltip="Fair-curve anchors for long smooth limb edges, gated per loop against the standard continuity path.",
                ),
                io.Int.Input(
                    "parallel_workers", default=1, min=1, max=16, step=1,
                    display_name="Parallel Workers",
                    tooltip="Worker processes for batch conversion (spawn). 1 = sequential in-process, the safe default inside ComfyUI.",
                ),
                io.Boolean.Input(
                    "preserve_framing", default=False, display_name="Preserve Framing",
                    tooltip="Keep the source image framing instead of trimming to the silhouette and re-padding. Padding % still applies.",
                ),
                io.String.Input(
                    "foreground", default="", display_name="Foreground Color",
                    tooltip="Silhouette color, any CSS color (hex, rgb(), oklch(), currentColor). Empty keeps currentColor. Mutually exclusive with Foreground Class.",
                ),
                io.String.Input(
                    "background", default="", display_name="Background Color",
                    tooltip="Background color, any CSS color. Empty or transparent keeps transparency. Mutually exclusive with Background Class.",
                ),
                io.String.Input(
                    "foreground_class", default="", display_name="Foreground Class",
                    tooltip="CSS class for the silhouette instead of a color, e.g. Tailwind text-gray-950. Mutually exclusive with Foreground Color.",
                ),
                io.String.Input(
                    "background_class", default="", display_name="Background Class",
                    tooltip="CSS class for the background instead of a color, e.g. Tailwind fill-gray-50. Mutually exclusive with Background Color.",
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
        optimal_path: bool = True,
        continuity: bool = True,
        compact_path: bool = True,
        semantic_detail_protection: bool = True,
        fair_curve: bool = True,
        parallel_workers: int = 1,
        preserve_framing: bool = False,
        foreground: str = "",
        background: str = "",
        foreground_class: str = "",
        background_class: str = "",
    ) -> io.NodeOutput:
        options = {
            "cleanup": int(cleanup),
            "epsilon": float(epsilon),
            "canvas": int(canvas_size),
            "padding": float(padding_percent) / 100.0,
            "threshold": int(threshold) if threshold_mode == "fixed" else None,
            "smooth": bool(smooth),
            "optimal_path": bool(optimal_path),
            "continuity": bool(continuity),
            "fair_curve": bool(fair_curve),
            "semantic_detail_protection": bool(semantic_detail_protection),
            "compact_path": bool(compact_path),
            "preserve_framing": bool(preserve_framing),
            "foreground": (foreground or "").strip(),
            "background": (background or "").strip(),
            "foreground_class": (foreground_class or "").strip(),
            "background_class": (background_class or "").strip(),
        }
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
        pil_images: list[Image.Image] = []
        for frame in image:
            array = np.clip(255.0 * frame.cpu().numpy(), 0, 255).astype(np.uint8)
            if array.ndim == 2:
                pil_images.append(Image.fromarray(array, mode="L"))
            elif array.shape[2] == 1:
                pil_images.append(Image.fromarray(array[:, :, 0], mode="L"))
            elif array.shape[2] >= 4:
                pil_images.append(Image.fromarray(array[:, :, :4], mode="RGBA"))
            else:
                pil_images.append(Image.fromarray(array[:, :, :3], mode="RGB"))
        workers = max(1, int(parallel_workers))
        if workers > 1 and len(pil_images) > 1:
            jobs = [
                (item.mode, item.size, item.tobytes(), options)
                for item in pil_images
            ]
            context = multiprocessing.get_context("spawn")
            with ProcessPoolExecutor(
                max_workers=min(workers, len(jobs)), mp_context=context
            ) as pool:
                results = list(pool.map(_vectorize_frame, jobs))
        else:
            results = [convert_mono(item, options) for item in pil_images]
        for index, (svg, metrics, _backend) in enumerate(results):
            svgs.append(svg)
            entry = {"index": index, "metrics": metrics}
            if save_svg:
                path = os.path.join(directory, f"{prefix}_{counter + index:05d}.svg")
                with open(path, "w", encoding="utf-8") as handle:
                    handle.write(svg)
                paths.append(path)
                entry["path"] = path
            files.append(entry)

        backend = results[0][2] if results else {"backend": None, "macumba_version": None}
        metrics = results[0][1] if results else {}
        report = {
            "algorithm": metrics.get("algorithm", "Macumba"),
            "algorithm_version": metrics.get("algorithm_version"),
            "backend": backend["backend"],
            "macumba_version": backend["macumba_version"],
            "family": "mono-pictogram",
            "config": {
                "cleanup": int(cleanup),
                "epsilon": float(epsilon),
                "threshold_mode": threshold_mode,
                "threshold": int(threshold) if threshold_mode == "fixed" else None,
                "canvas_size": int(canvas_size),
                "padding_percent": float(padding_percent),
                "smooth": bool(smooth),
                "optimal_path": bool(optimal_path),
                "continuity": bool(continuity),
                "compact_path": bool(compact_path),
                "semantic_detail_protection": bool(semantic_detail_protection),
                "fair_curve": bool(fair_curve),
                "parallel_workers": int(parallel_workers),
                "preserve_framing": bool(preserve_framing),
                "foreground": (foreground or "").strip(),
                "background": (background or "").strip(),
                "foreground_class": (foreground_class or "").strip(),
                "background_class": (background_class or "").strip(),
            },
            "summary": {"converted": len(svgs), "saved": len(paths)},
            "files": files,
        }
        return io.NodeOutput(svgs, paths, json.dumps(report, indent=2))
