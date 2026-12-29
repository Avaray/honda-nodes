"""Backend: the macumba-svg package is the only Macumba engine.

The conversion tests run against the real installed package (a declared
runtime dependency); they skip only where it is not installed yet, e.g. a
CI image that predates the dependency. There is no embedded fallback:
a missing package must fail with an actionable RuntimeError.
"""

import importlib.util
import json
import sys

import numpy as np
import pytest
import torch
from conftest import mod
from PIL import Image

backend = mod("nodes.image.macumba_backend")

requires_macumba = pytest.mark.skipif(
    importlib.util.find_spec("macumba") is None,
    reason="macumba-svg package is not installed",
)


def mono_image():
    arr = np.ones((64, 64), dtype=np.uint8) * 255
    yy, xx = np.mgrid[:64, :64]
    arr[(yy - 32) ** 2 + (xx - 32) ** 2 < 20**2] = 0
    return Image.fromarray(arr, mode="L")


def flat_image():
    arr = np.ones((128, 128, 4), dtype=np.uint8) * 255
    arr[..., 3] = 0
    yy, xx = np.mgrid[:128, :128]
    arr[(yy - 64) ** 2 + (xx - 64) ** 2 < 44**2] = (13, 13, 13, 255)
    arr[(yy - 64) ** 2 + (xx - 64) ** 2 < 36**2] = (255, 184, 199, 255)
    return Image.fromarray(arr, mode="RGBA")


@requires_macumba
def test_mono_uses_real_package_with_options():
    import macumba

    svg, metrics, info = backend.convert_mono(
        mono_image(),
        {
            "cleanup": 5, "epsilon": 2.0, "canvas": 256, "padding": 0.1,
            "threshold": 100, "smooth": False, "optimal_path": True,
            "continuity": False, "fair_curve": True,
            "semantic_detail_protection": True, "compact_path": True,
            "preserve_framing": False,
        },
    )
    assert 'viewBox="0 0 256 256"' in svg
    assert 'fill="currentColor"' in svg
    assert "fill-opacity" not in svg
    assert metrics["engine"] == "mono"
    assert metrics["canvas_size"] == 256
    assert info == {"backend": "macumba-svg", "macumba_version": macumba.__version__}


@requires_macumba
def test_color_uses_real_package_with_options():
    import macumba

    svg, metrics, info = backend.convert_color(
        flat_image(),
        {
            "max_colors": 8, "canvas": 256, "padding": 0.1,
            "outline_detection": True, "min_region_area": 10,
            "semantic_detail_protection": True, "tuck_pixels": 1,
            "preserve_framing": True,
        },
    )
    assert 'viewBox="0 0 256 256"' in svg
    assert metrics["engine"] == "color"
    assert metrics["outline_color"] is not None
    assert info == {"backend": "macumba-svg", "macumba_version": macumba.__version__}


def test_missing_package_raises_with_install_hint(monkeypatch):
    monkeypatch.setitem(sys.modules, "macumba", None)
    with pytest.raises(RuntimeError, match=r"pip install.*macumba-svg"):
        backend.convert_mono(mono_image(), {})
    with pytest.raises(RuntimeError, match=r"pip install.*macumba-svg"):
        backend.convert_color(flat_image(), {})


@requires_macumba
def test_node_reports_show_package_backend_and_version(tmp_path):
    import macumba

    # A plain white frame has no foreground; use a dark disc instead.
    frame = np.ones((64, 64, 3), dtype=np.float32)
    yy, xx = np.mgrid[:64, :64]
    frame[(yy - 32) ** 2 + (xx - 32) ** 2 < 20**2] = 0
    batch = torch.from_numpy(frame[None, ...]).clone()

    node = mod("nodes.image.mono_vectorize").HondaMonoPictogramToSVG
    out = node.execute(batch, output_directory=str(tmp_path), save_svg=False)
    report = json.loads(out.args[2])
    assert report["backend"] == "macumba-svg"
    assert report["macumba_version"] == macumba.__version__
    assert report["algorithm"] == "Macumba"
    assert "unsupported_options" not in report

    flat = mod("nodes.image.flat_vectorize").HondaFlatToSVG
    out = flat.execute(batch, output_directory=str(tmp_path), save_svg=False)
    report = json.loads(out.args[2])
    assert report["backend"] == "macumba-svg"
    assert report["macumba_version"] == macumba.__version__
    assert report["algorithm"] == "Macumba Color"


def test_paint_options_empty_dropped_and_old_package_errors(monkeypatch):
    import types

    calls = {}

    def fake_convert_mono(rgba, width, height, **options):
        calls.update(options)
        return {"svg": "<svg/>", "report": {}}

    fake = types.SimpleNamespace(
        convert_mono=fake_convert_mono,
        convert_color=lambda *a, **k: {"svg": "<svg/>", "report": {}},
        __version__="0.2.2",
    )
    monkeypatch.setitem(sys.modules, "macumba", fake)
    # Empty paint options never reach the (old) package.
    backend.convert_mono(
        mono_image(),
        {"foreground": "", "background": "  ", "foreground_class": "",
         "background_class": ""},
    )
    assert calls == {}
    # Set paint options on a package without them: clear upgrade error.
    with pytest.raises(RuntimeError, match="newer macumba-svg"):
        backend.convert_mono(mono_image(), {"foreground": "#111827"})


def test_paint_options_passed_to_new_package(monkeypatch):
    import types

    calls = {}

    def fake_convert_mono(rgba, width, height, *, foreground=None,
                          background=None, foreground_class=None,
                          background_class=None):
        calls.update(
            foreground=foreground, background=background,
            foreground_class=foreground_class,
            background_class=background_class,
        )
        return {"svg": "<svg/>", "report": {}}

    fake = types.SimpleNamespace(
        convert_mono=fake_convert_mono,
        convert_color=lambda *a, **k: {"svg": "<svg/>", "report": {}},
        __version__="0.3.0",
    )
    monkeypatch.setitem(sys.modules, "macumba", fake)
    backend.convert_mono(
        mono_image(),
        {"foreground": "oklch(0.21 0.03 265)", "background": "#f9fafb"},
    )
    assert calls["foreground"] == "oklch(0.21 0.03 265)"
    assert calls["background"] == "#f9fafb"
