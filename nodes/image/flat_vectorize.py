"""ComfyUI node converting flat color image batches to SVG (Macumba Color)."""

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

from .macumba_backend import convert_color


def _vectorize_frame(job):
    """Worker-process entry: (mode, size, raw bytes, options) -> result."""
    mode, size, raw, options = job
    image = Image.frombytes(mode, size, raw)
    return convert_color(image, options)


def _safe_prefix(value: str) -> str:
    prefix = re.sub(r"[^A-Za-z0-9._-]+", "-", (value or "").strip()).strip("-._")
    return prefix or "flat"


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


class HondaFlatToSVG(io.ComfyNode):
    @classmethod
    def define_schema(cls) -> io.Schema:
        return io.Schema(
            node_id="Honda_FlatToSVG",
            display_name="🖼 Flat to SVG",
            category="⚡️ Honda Nodes/🖼 Image",
            description=(
                "Vectorizes a flat color image batch (thick dark outline, "
                "pastel fills, transparent or white background) into "
                "normalized SVG files with the Macumba Color engine "
                "(macumba-svg package): outline separation, palette "
                "quantization, region tracing with the Macumba Mono core, "
                "outline on top."
            ),
            is_output_node=True,
            inputs=[
                io.Image.Input("image", display_name="Image"),
                io.String.Input(
                    "filename_prefix",
                    default="flat",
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
                    "max_colors", default=14, min=1, max=64, step=1,
                    display_name="Max Colors",
                    tooltip="Palette size for fill quantization. Fewer colors make smaller, flatter SVG files.",
                ),
                io.Boolean.Input(
                    "outline_detection", default=True, display_name="Outline Detection",
                    tooltip="Separate the thick dark outline into its own top layer.",
                ),
                io.Int.Input(
                    "min_region_area", default=100, min=0, max=10000, step=1,
                    display_name="Min Region Area",
                    tooltip="Fill regions smaller than this many source pixels merge into neighbouring colors.",
                ),
                io.Int.Input(
                    "tuck_pixels", default=3, min=0, max=16, step=1,
                    display_name="Tuck Pixels",
                    tooltip="Expand fills under the outline by this many pixels so smoothing opens no white gaps.",
                ),
                io.Int.Input(
                    "canvas_size", default=512, min=24, max=4096, step=1,
                    display_name="Canvas Size",
                    tooltip="Square SVG viewBox size.",
                ),
                io.Float.Input(
                    "padding_percent", default=6.25, min=0.0, max=49.0, step=0.25,
                    display_name="Padding %",
                    tooltip="Padding on each side as a percentage of the canvas.",
                ),
                io.Int.Input(
                    "parallel_workers", default=1, min=1, max=16, step=1,
                    display_name="Parallel Workers",
                    tooltip="Worker processes for batch conversion (spawn). 1 = sequential in-process, the safe default inside ComfyUI.",
                ),
                io.Boolean.Input(
                    "semantic_detail_protection", default=True, display_name="Semantic Detail Protection",
                    tooltip="Protect structured small regions (eyes, windows, thin lines) from merging away.",
                ),
                io.Boolean.Input(
                    "preserve_framing", default=False, display_name="Preserve Framing",
                    tooltip="Keep the source image framing instead of trimming to the silhouette and re-padding. Padding % still applies.",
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
        filename_prefix: str = "flat",
        output_directory: str = "",
        save_svg: bool = True,
        max_colors: int = 14,
        outline_detection: bool = True,
        min_region_area: int = 100,
        tuck_pixels: int = 3,
        canvas_size: int = 512,
        padding_percent: float = 6.25,
        parallel_workers: int = 1,
        semantic_detail_protection: bool = True,
        preserve_framing: bool = False,
    ) -> io.NodeOutput:
        options = {
            "max_colors": int(max_colors),
            "canvas": int(canvas_size),
            "padding": float(padding_percent) / 100.0,
            "outline_detection": bool(outline_detection),
            "min_region_area": int(min_region_area),
            "semantic_detail_protection": bool(semantic_detail_protection),
            "tuck_pixels": int(tuck_pixels),
            "preserve_framing": bool(preserve_framing),
        }
        prefix = _safe_prefix(filename_prefix)
        directory = (output_directory or folder_paths.get_output_directory()).strip()
        if save_svg:
            os.makedirs(directory, exist_ok=True)
            counter = _next_counter(directory, prefix)
        else:
            counter = 1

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
            results = [convert_color(item, options) for item in pil_images]

        svgs: list[str] = []
        paths: list[str] = []
        files: list[dict] = []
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
            "algorithm": metrics.get("algorithm", "Macumba Color"),
            "algorithm_version": metrics.get("algorithm_version"),
            "backend": backend["backend"],
            "macumba_version": backend["macumba_version"],
            "family": "flat",
            "config": {
                "max_colors": int(max_colors),
                "outline_detection": bool(outline_detection),
                "min_region_area": int(min_region_area),
                "tuck_pixels": int(tuck_pixels),
                "canvas_size": int(canvas_size),
                "padding_percent": float(padding_percent),
                "parallel_workers": int(parallel_workers),
                "semantic_detail_protection": bool(semantic_detail_protection),
                "preserve_framing": bool(preserve_framing),
            },
            "summary": {"converted": len(svgs), "saved": len(paths)},
            "files": files,
        }
        return io.NodeOutput(svgs, paths, json.dumps(report, indent=2))
