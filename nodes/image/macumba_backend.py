"""Backend selection for the Macumba SVG nodes.

The preferred backend is the ``macumba-svg`` package from PyPI (imported as
``macumba``, Rust core via PyO3), the same way the metadata nodes use the
``ime`` package: no engine binaries or embedded copies need to ship in this
pack, so the ComfyUI registry/security scanners have nothing to flag.

Until that package is installed (it is not on PyPI yet), and whenever a node
option has no equivalent in the package API, conversion falls back to the
embedded Python engine (``mono_vectorize_logic`` / ``color_vectorize_logic``)
so existing workflows keep producing exactly the same output. The embedded
engine is only removed once the package is published and verified live.

Package API (macumba-svg 0.1.x, ``macumba.__version__``)::

    convert_mono(rgba, width, height, *, cleanup=12, epsilon=1.0, canvas=512,
                 padding=0.0625, threshold=None, smooth=True,
                 optimal_path=True, continuity=True, fair_curve=True,
                 semantic_detail_protection=True, compact_path=True,
                 preserve_framing=False) -> {"svg": str, "report": dict}
    convert_color(rgba, width, height, *, max_colors=14, canvas=512,
                  padding=0.0625, outline_detection=True, min_region_area=40,
                  tuck_pixels=3, preserve_framing=False)
                  -> {"svg": str, "report": dict}

Neither node exposes ``preserve_framing`` today, so it stays at the package
default (False), matching the embedded engine's framing.
"""

from __future__ import annotations

from PIL import Image

from .color_vectorize_logic import ColorVectorizeConfig, vectorize_color_image
from .mono_vectorize_logic import MonoVectorizeConfig, vectorize_mono_image

BACKEND_PACKAGE = "macumba-svg"
BACKEND_PYTHON = "python-fallback"

# Mono options the package API cannot express. When any of them differs from
# the embedded engine's default (which is also the package core's built-in
# default), the Python engine handles the conversion instead of silently
# ignoring the user's setting.
_MONO_UNSUPPORTED_DEFAULTS = {
    "corner_detection": True,
    "corner_angle": 115.0,
    "limit_curve_offset": True,
    "max_curve_offset": 2.0,
    "segment_length_smoothing": True,
    "bezier_fitting": True,
    "render_back_selection": True,
    "optimal_path_penalty": 1.1,
    "optimal_path_max_span": 400,
    "optimal_curve_deviation": 0.7,
    "continuity_tolerance": 1.6,
    "continuity_min_run": 10.0,
    "compact_precision": 0.1,
    "mdl_merge": False,
    "mdl_merge_tolerance": 0.9,
    "mdl_merge_weight": 0.5,
    "curve_fairness": True,
    "fairness_iou_budget": 0.005,
    "intent_dp": False,
    "intent_dp_byte_weight": 1.5,
    "intent_dp_curvature_weight": 0.05,
    "intent_dp_coverage": False,
    "coverage_sdf": False,
    "collection_grammar": False,
    "collection_prior": None,
    "small_size_polish": False,
    "fair_curve_tolerance": 1.6,
    "fair_curve_window": 12.0,
}

# Same idea for Color: palette merging, outline threshold/saturation and the
# tracing cleanup have no package equivalent, and the package Color API does
# not expose the Mono continuity/fair-curve/compact toggles either.
_COLOR_UNSUPPORTED_DEFAULTS = {
    "merge_color_distance": 20.0,
    "outline_threshold": 80,
    "outline_max_saturation": 48,
    "cleanup_area": 12,
}
_COLOR_MONO_UNSUPPORTED_DEFAULTS = {
    "continuity": True,
    "fair_curve": True,
    "compact_path": True,
}


def load_macumba():
    """Return the installed ``macumba`` package, or None when unavailable.

    Imported lazily on every conversion so installing the package (or a test
    stubbing it in ``sys.modules``) takes effect without restarting ComfyUI
    node registration, and so a missing package never breaks node loading.
    """
    try:
        import macumba
    except ImportError:
        return None
    if not (hasattr(macumba, "convert_mono") and hasattr(macumba, "convert_color")):
        return None
    return macumba


def _backend_info(backend, macumba, unsupported, reason):
    return {
        "backend": backend,
        "macumba_version": getattr(macumba, "__version__", None) if macumba is not None else None,
        "unsupported_options": unsupported,
        "backend_reason": reason,
    }


def _deviations(config, defaults):
    return [name for name, default in defaults.items() if getattr(config, name) != default]


def mono_unsupported_options(config: MonoVectorizeConfig) -> list[str]:
    unsupported = _deviations(config, _MONO_UNSUPPORTED_DEFAULTS)
    # The package takes one cleanup area for both components and holes.
    if config.min_component_area != config.min_hole_area:
        unsupported.append("min_component_area/min_hole_area")
    return unsupported


def color_unsupported_options(config: ColorVectorizeConfig) -> list[str]:
    unsupported = _deviations(config, _COLOR_UNSUPPORTED_DEFAULTS)
    unsupported += _deviations(config.mono, _COLOR_MONO_UNSUPPORTED_DEFAULTS)
    # Any other non-default Mono tracing option is equally inexpressible.
    unsupported += [name for name in mono_unsupported_options(config.mono) if name not in unsupported]
    return unsupported


def convert_mono(image: Image.Image, config: MonoVectorizeConfig):
    """Convert one frame; return (svg, metrics, backend_info)."""
    unsupported = mono_unsupported_options(config)
    macumba = load_macumba() if not unsupported else None
    if macumba is None:
        result = vectorize_mono_image(image, config)
        reason = (
            "options not supported by macumba-svg: " + ", ".join(unsupported)
            if unsupported
            else "macumba-svg package is not installed"
        )
        return result.svg, result.metrics, _backend_info(BACKEND_PYTHON, None, unsupported, reason)
    rgba = image.convert("RGBA")
    output = macumba.convert_mono(
        rgba.tobytes(),
        rgba.width,
        rgba.height,
        cleanup=int(config.min_component_area),
        epsilon=float(config.simplify_epsilon),
        canvas=int(config.canvas_size),
        padding=float(config.padding_ratio),
        threshold=config.threshold,
        smooth=bool(config.smooth),
        optimal_path=bool(config.optimal_path),
        continuity=bool(config.continuity),
        fair_curve=bool(config.fair_curve),
        semantic_detail_protection=bool(config.semantic_detail_protection),
        compact_path=bool(config.compact_path),
        preserve_framing=False,
    )
    return output["svg"], dict(output.get("report") or {}), _backend_info(BACKEND_PACKAGE, macumba, [], None)


def convert_color(image: Image.Image, config: ColorVectorizeConfig):
    """Convert one frame; return (svg, metrics, backend_info)."""
    unsupported = color_unsupported_options(config)
    macumba = load_macumba() if not unsupported else None
    if macumba is None:
        result = vectorize_color_image(image, config)
        reason = (
            "options not supported by macumba-svg: " + ", ".join(unsupported)
            if unsupported
            else "macumba-svg package is not installed"
        )
        return result.svg, result.metrics, _backend_info(BACKEND_PYTHON, None, unsupported, reason)
    rgba = image.convert("RGBA")
    output = macumba.convert_color(
        rgba.tobytes(),
        rgba.width,
        rgba.height,
        max_colors=int(config.max_colors),
        canvas=int(config.canvas_size),
        padding=float(config.padding_ratio),
        outline_detection=bool(config.outline_detection),
        min_region_area=int(config.min_region_area),
        tuck_pixels=int(config.tuck_pixels),
        preserve_framing=False,
    )
    return output["svg"], dict(output.get("report") or {}), _backend_info(BACKEND_PACKAGE, macumba, [], None)
