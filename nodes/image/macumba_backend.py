"""Macumba backend for the SVG nodes: the ``macumba-svg`` package only.

Conversion is done by the ``macumba-svg`` package from PyPI (imported as
``macumba``, Rust core via PyO3), the same way the metadata nodes use the
``ime`` package: no engine binaries or embedded copies ship in this pack,
so the ComfyUI registry/security scanners have nothing to flag. The
embedded Python engine that used to live next to this module was removed
once the package was published and verified live; there is no fallback.

Package API (macumba-svg 0.2.x, ``macumba.__version__``)::

    convert_mono(rgba, width, height, *, cleanup=12, epsilon=1.0, canvas=512,
                 padding=0.0625, threshold=None, smooth=True,
                 optimal_path=True, continuity=True, fair_curve=True,
                 semantic_detail_protection=True, compact_path=True,
                 preserve_framing=False, duotone=False, duotone_opacity=0.2)
                 -> {"svg": str, "report": dict}
    convert_color(rgba, width, height, *, max_colors=14, canvas=512,
                  padding=0.0625, outline_detection=True,
                  min_region_area=100, semantic_detail_protection=True,
                  tuck_pixels=3, preserve_framing=False)
                  -> {"svg": str, "report": dict}

The nodes expose exactly these options (plus node-level filename/save/
worker inputs), so every value the user sets reaches the package.
"""

from __future__ import annotations

from PIL import Image

BACKEND_PACKAGE = "macumba-svg"

_INSTALL_HINT = (
    "The macumba-svg package is required for the Macumba SVG nodes but is "
    "not installed (or is incomplete) in this Python environment. Install "
    "it with: pip install \"macumba-svg>=0.2.0,<0.3\" — using the Python "
    "interpreter ComfyUI runs on — then restart ComfyUI."
)


def load_macumba():
    """Return the installed ``macumba`` package.

    Imported lazily on every conversion so installing the package (or a
    test stubbing it in ``sys.modules``) takes effect without restarting
    ComfyUI node registration, and so a missing package never breaks node
    loading — it fails the conversion with an actionable message instead.
    """
    try:
        import macumba
    except ImportError as error:
        raise RuntimeError(_INSTALL_HINT) from error
    if not (hasattr(macumba, "convert_mono") and hasattr(macumba, "convert_color")):
        raise RuntimeError(_INSTALL_HINT)
    return macumba


def _convert(image: Image.Image, package_function: str, options: dict):
    """Convert one frame; return (svg, metrics, backend_info)."""
    macumba = load_macumba()
    rgba = image.convert("RGBA")
    output = getattr(macumba, package_function)(
        rgba.tobytes(), rgba.width, rgba.height, **options
    )
    backend_info = {
        "backend": BACKEND_PACKAGE,
        "macumba_version": getattr(macumba, "__version__", None),
    }
    return output["svg"], dict(output.get("report") or {}), backend_info


def convert_mono(image: Image.Image, options: dict):
    """Macumba Mono conversion; ``options`` are ``convert_mono`` kwargs."""
    return _convert(image, "convert_mono", options)


def convert_color(image: Image.Image, options: dict):
    """Macumba Color conversion; ``options`` are ``convert_color`` kwargs."""
    return _convert(image, "convert_color", options)
