"""ComfyUI node converting mono-pictogram image batches to SVG."""

from __future__ import annotations

import json
import multiprocessing
import os
import re
from concurrent.futures import ProcessPoolExecutor
from dataclasses import replace

import folder_paths
import numpy as np
import torch
from comfy_api.latest import io
from PIL import Image

from .macumba_backend import convert_mono
from .mono_vectorize_logic import (
    ALGORITHM_NAME,
    ALGORITHM_VERSION,
    MonoVectorizeConfig,
    collection_grammar_prior,
)


def _vectorize_frame(job):
    """Worker-process entry: (mode, size, raw bytes, config) -> result.

    Spawn context is used by the caller so no CUDA/ComfyUI state is forked
    into workers; only plain image bytes and the config cross over.
    """
    mode, size, raw, config = job
    image = Image.frombytes(mode, size, raw)
    return convert_mono(image, config)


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
                "Uses the Macumba Algorithm v2.3.0 (optimal path with predictive "
                "line continuity); defaults are cleanup 12 and epsilon 1.0."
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
                io.Boolean.Input(
                    "optimal_path", default=True, display_name="Optimal Path",
                    tooltip="Macumba v2 optimal-path engine: exact pixel boundary, DP polygon approximation and selective Bezier fitting. Off uses the legacy engine.",
                ),
                io.Float.Input(
                    "optimal_path_penalty", default=1.1, min=0.0, max=20.0, step=0.1,
                    display_name="Optimal Path Penalty",
                    tooltip="Per-vertex penalty in the optimal polygon approximation. Higher values make simpler paths.",
                ),
                io.Int.Input(
                    "optimal_path_max_span", default=400, min=2, max=10000,
                    display_name="Optimal Path Max Span",
                    tooltip="Maximum boundary steps one optimal-path edge may span.",
                ),
                io.Float.Input(
                    "optimal_curve_deviation", default=0.7, min=0.0, max=20.0, step=0.1,
                    display_name="Optimal Curve Deviation",
                    tooltip="Boundary deviation from the chord above which an edge becomes a cubic Bezier curve.",
                ),
                io.Boolean.Input(
                    "continuity", default=True, display_name="Line Continuity",
                    tooltip="Macumba v2.1.0 predictive line-continuity refit: removes one-pixel restarted-stroke glitches on long curves and straights.",
                ),
                io.Float.Input(
                    "continuity_tolerance", default=1.6, min=0.0, max=20.0, step=0.1,
                    display_name="Continuity Tolerance",
                    tooltip="Maximum deviation allowed when refitting smooth runs for line continuity.",
                ),
                io.Float.Input(
                    "continuity_min_run", default=10.0, min=0.0, max=512.0, step=1.0,
                    display_name="Continuity Min Run",
                    tooltip="Minimum smooth-run length for the predictive continuity refit.",
                ),
                io.Boolean.Input(
                    "compact_path", default=True, display_name="Compact Path",
                    tooltip="Macumba v2.2.0: shortest-form SVG path serialization with error-aware coordinate quantization.",
                ),
                io.Float.Input(
                    "compact_precision", default=0.1, min=0.001, max=2.0, step=0.01,
                    display_name="Compact Precision",
                    tooltip="Coordinate quantization step for compact path serialization.",
                ),
                io.Boolean.Input(
                    "mdl_merge", default=False, display_name="MDL Node Merging",
                    tooltip="Macumba v2.2.0: perceptual MDL merging of adjacent path nodes when saved bytes outweigh shape risk.",
                ),
                io.Float.Input(
                    "mdl_merge_tolerance", default=0.9, min=0.0, max=20.0, step=0.1,
                    display_name="MDL Merge Tolerance",
                    tooltip="Maximum shape deviation allowed for one MDL node merge.",
                ),
                io.Float.Input(
                    "mdl_merge_weight", default=0.5, min=0.0, max=20.0, step=0.1,
                    display_name="MDL Merge Weight",
                    tooltip="Perceptual cost weight in the MDL merge balance. Higher merges less.",
                ),
                io.Boolean.Input(
                    "curve_fairness", default=True, display_name="Curve Fairness",
                    tooltip="Macumba v2.2.0: prevents S-wave overshoot on long near-straight silhouette edges and weighs heading fairness in continuity acceptance.",
                ),
                io.Float.Input(
                    "fairness_iou_budget", default=0.005, min=0.0, max=0.1, step=0.001,
                    display_name="Fairness IoU Budget",
                    tooltip="Maximum render-back IoU the fairness acceptance may spend to stop following pixel staircases.",
                ),
                io.Boolean.Input(
                    "intent_dp", default=False, display_name="Intent DP (candidate)",
                    tooltip="Candidate after v2.2.0: dominant-point DP with tangent-class state and MDL byte cost; accepted per loop only through IoU/topology gates. Slower, opt-in.",
                ),
                io.Float.Input(
                    "intent_dp_byte_weight", default=1.5, min=0.0, max=20.0, step=0.1,
                    display_name="Intent DP Byte Weight",
                    tooltip="MDL cost per compact SVG byte in Intent DP. Higher simplifies more.",
                ),
                io.Float.Input(
                    "intent_dp_curvature_weight", default=0.05, min=0.0, max=5.0, step=0.01,
                    display_name="Intent DP Curvature Weight",
                    tooltip="Tangent-jump penalty weight in Intent DP; waived at persistent corners.",
                ),
                io.Boolean.Input(
                    "intent_dp_coverage", default=False, display_name="Intent DP Coverage",
                    tooltip="Weight Intent DP residuals by grayscale coverage certainty, so anti-aliased edge pixels pull the fit less.",
                ),
                io.Boolean.Input(
                    "coverage_sdf", default=False, display_name="Coverage SDF (candidate)",
                    tooltip="Subpixel boundary from grayscale coverage/SDF, gated per loop against the hard-threshold path.",
                ),
                io.Boolean.Input(
                    "semantic_detail_protection", default=True, display_name="Semantic Detail Protection",
                    tooltip="Protect structured small components/holes (eyes, windows, thin lines) from cleanup.",
                ),
                io.Boolean.Input(
                    "collection_grammar", default=False, display_name="Collection Grammar (candidate)",
                    tooltip="Leave-one-out collection prior optical normalization; disables itself for heterogeneous batches.",
                ),
                io.Boolean.Input(
                    "small_size_polish", default=False, display_name="Small-Size Polish (candidate)",
                    tooltip="SDF-gradient polish gated by IoU512/IoU32 rollback.",
                ),
                io.Boolean.Input(
                    "fair_curve", default=True, display_name="Fair Curve",
                    tooltip="Macumba v2.4.0: fair-curve anchors for long smooth limb edges, gated per loop against the standard continuity path.",
                ),
                io.Float.Input(
                    "fair_curve_tolerance", default=1.6, min=0.0, max=20.0, step=0.1,
                    display_name="Fair Curve Tolerance",
                    tooltip="Deviation allowed before a fair-curve span splits.",
                ),
                io.Float.Input(
                    "fair_curve_window", default=12.0, min=1.0, max=128.0, step=1.0,
                    display_name="Fair Curve Window",
                    tooltip="Arc-length window (px at 512) for the quadratic fair-anchor estimate.",
                ),
                io.Int.Input(
                    "parallel_workers", default=1, min=1, max=16, step=1,
                    display_name="Parallel Workers",
                    tooltip="Worker processes for batch conversion (spawn). 1 = sequential in-process, the safe default inside ComfyUI.",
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
        optimal_path: bool = True,
        optimal_path_penalty: float = 1.1,
        optimal_path_max_span: int = 400,
        optimal_curve_deviation: float = 0.7,
        continuity: bool = True,
        continuity_tolerance: float = 1.6,
        continuity_min_run: float = 10.0,
        compact_path: bool = True,
        compact_precision: float = 0.1,
        mdl_merge: bool = False,
        mdl_merge_tolerance: float = 0.9,
        mdl_merge_weight: float = 0.5,
        curve_fairness: bool = True,
        fairness_iou_budget: float = 0.005,
        intent_dp: bool = False,
        intent_dp_byte_weight: float = 1.5,
        intent_dp_curvature_weight: float = 0.05,
        intent_dp_coverage: bool = False,
        coverage_sdf: bool = False,
        semantic_detail_protection: bool = True,
        collection_grammar: bool = False,
        small_size_polish: bool = False,
        fair_curve: bool = True,
        fair_curve_tolerance: float = 1.6,
        fair_curve_window: float = 12.0,
        parallel_workers: int = 1,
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
            optimal_path=bool(optimal_path),
            optimal_path_penalty=float(optimal_path_penalty),
            optimal_path_max_span=int(optimal_path_max_span),
            optimal_curve_deviation=float(optimal_curve_deviation),
            continuity=bool(continuity),
            continuity_tolerance=float(continuity_tolerance),
            continuity_min_run=float(continuity_min_run),
            compact_path=bool(compact_path),
            compact_precision=float(compact_precision),
            mdl_merge=bool(mdl_merge),
            mdl_merge_tolerance=float(mdl_merge_tolerance),
            mdl_merge_weight=float(mdl_merge_weight),
            curve_fairness=bool(curve_fairness),
            fairness_iou_budget=float(fairness_iou_budget),
            intent_dp=bool(intent_dp),
            intent_dp_byte_weight=float(intent_dp_byte_weight),
            intent_dp_curvature_weight=float(intent_dp_curvature_weight),
            intent_dp_coverage=bool(intent_dp_coverage),
            coverage_sdf=bool(coverage_sdf),
            semantic_detail_protection=bool(semantic_detail_protection),
            collection_grammar=bool(collection_grammar),
            small_size_polish=bool(small_size_polish),
            fair_curve=bool(fair_curve),
            fair_curve_tolerance=float(fair_curve_tolerance),
            fair_curve_window=float(fair_curve_window),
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
        frame_configs = []
        for index in range(len(pil_images)):
            frame_config = config
            if config.collection_grammar:
                frame_config = replace(
                    config,
                    collection_prior=collection_grammar_prior(
                        pil_images, exclude=index
                    ),
                )
            frame_configs.append(frame_config)
        workers = max(1, int(parallel_workers))
        if workers > 1 and len(pil_images) > 1:
            jobs = [
                (image.mode, image.size, image.tobytes(), frame_configs[index])
                for index, image in enumerate(pil_images)
            ]
            context = multiprocessing.get_context("spawn")
            with ProcessPoolExecutor(
                max_workers=min(workers, len(jobs)), mp_context=context
            ) as pool:
                results = list(pool.map(_vectorize_frame, jobs))
        else:
            results = [
                convert_mono(image, frame_configs[index])
                for index, image in enumerate(pil_images)
            ]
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

        backend = results[0][2] if results else {"backend": None, "macumba_version": None, "unsupported_options": [], "backend_reason": None}
        report = {
            "algorithm": ALGORITHM_NAME,
            "algorithm_version": ALGORITHM_VERSION,
            "backend": backend["backend"],
            "macumba_version": backend["macumba_version"],
            "unsupported_options": backend["unsupported_options"],
            "backend_reason": backend["backend_reason"],
            "family": "mono-pictogram",
            "config": {
                "cleanup": int(cleanup),
                "epsilon": float(epsilon),
                "threshold_mode": threshold_mode,
                "threshold": int(threshold) if threshold_mode == "fixed" else None,
                "canvas_size": int(canvas_size),
                "padding_percent": float(padding_percent),
                "smooth": bool(smooth),
                "corner_detection": bool(corner_detection),
                "corner_angle": float(corner_angle),
                "limit_curve_offset": bool(limit_curve_offset),
                "max_curve_offset": float(max_curve_offset),
                "segment_length_smoothing": bool(segment_length_smoothing),
                "bezier_fitting": bool(bezier_fitting),
                "render_back_selection": bool(render_back_selection),
                "optimal_path": bool(optimal_path),
                "optimal_path_penalty": float(optimal_path_penalty),
                "optimal_path_max_span": int(optimal_path_max_span),
                "optimal_curve_deviation": float(optimal_curve_deviation),
                "continuity": bool(continuity),
                "continuity_tolerance": float(continuity_tolerance),
                "continuity_min_run": float(continuity_min_run),
                "compact_path": bool(compact_path),
                "compact_precision": float(compact_precision),
                "mdl_merge": bool(mdl_merge),
                "mdl_merge_tolerance": float(mdl_merge_tolerance),
                "mdl_merge_weight": float(mdl_merge_weight),
                "curve_fairness": bool(curve_fairness),
                "fairness_iou_budget": float(fairness_iou_budget),
                "intent_dp": bool(intent_dp),
                "intent_dp_byte_weight": float(intent_dp_byte_weight),
                "intent_dp_curvature_weight": float(intent_dp_curvature_weight),
                "intent_dp_coverage": bool(intent_dp_coverage),
                "coverage_sdf": bool(coverage_sdf),
                "semantic_detail_protection": bool(semantic_detail_protection),
                "collection_grammar": bool(collection_grammar),
                "small_size_polish": bool(small_size_polish),
                "fair_curve": bool(fair_curve),
                "fair_curve_tolerance": float(fair_curve_tolerance),
                "fair_curve_window": float(fair_curve_window),
                "parallel_workers": int(parallel_workers),
            },
            "summary": {"converted": len(svgs), "saved": len(paths)},
            "files": files,
        }
        return io.NodeOutput(svgs, paths, json.dumps(report, indent=2))
