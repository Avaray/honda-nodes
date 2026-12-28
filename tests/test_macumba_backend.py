"""Backend selection: macumba-svg package when present, Python fallback otherwise.

The real package is not on PyPI yet, so the package path is exercised with a
stub module matching the documented 0.1.x API; the fallback path runs the
embedded Python engine for real.
"""

import json
import sys
import types

import numpy as np
import torch
from conftest import mod
from PIL import Image

backend = mod("nodes.image.macumba_backend")
mono_logic = mod("nodes.image.mono_vectorize_logic")
color_logic = mod("nodes.image.color_vectorize_logic")


def stub_macumba(calls):
    stub = types.ModuleType("macumba")
    stub.__version__ = "0.1.1"

    def convert_mono(rgba, width, height, **kwargs):
        calls.append(("mono", rgba, width, height, kwargs))
        return {"svg": "<svg>mono</svg>", "report": {"commands": 3}}

    def convert_color(rgba, width, height, **kwargs):
        calls.append(("color", rgba, width, height, kwargs))
        return {"svg": "<svg>color</svg>", "report": {"color_count": 2}}

    stub.convert_mono = convert_mono
    stub.convert_color = convert_color
    return stub


def mono_image():
    arr = np.ones((64, 64), dtype=np.uint8) * 255
    yy, xx = np.mgrid[:64, :64]
    arr[(yy - 32) ** 2 + (xx - 32) ** 2 < 20**2] = 0
    return Image.fromarray(arr, mode="L")


def test_mono_uses_package_with_mapped_options(monkeypatch):
    calls = []
    monkeypatch.setitem(sys.modules, "macumba", stub_macumba(calls))
    config = mono_logic.MonoVectorizeConfig(
        canvas_size=256, padding_ratio=0.1, threshold=100,
        min_component_area=5, min_hole_area=5, simplify_epsilon=2.0,
        smooth=False, continuity=False,
    )
    svg, metrics, info = backend.convert_mono(mono_image(), config)
    assert svg == "<svg>mono</svg>"
    assert metrics == {"commands": 3}
    assert info["backend"] == "macumba-svg"
    assert info["macumba_version"] == "0.1.1"
    kind, rgba, width, height, kwargs = calls[0]
    assert (kind, width, height) == ("mono", 64, 64)
    assert len(rgba) == 64 * 64 * 4
    assert kwargs == {
        "cleanup": 5, "epsilon": 2.0, "canvas": 256, "padding": 0.1,
        "threshold": 100, "smooth": False, "optimal_path": True,
        "continuity": False, "fair_curve": True,
        "semantic_detail_protection": True, "compact_path": True,
        "preserve_framing": False,
    }


def test_color_uses_package_with_mapped_options(monkeypatch):
    calls = []
    monkeypatch.setitem(sys.modules, "macumba", stub_macumba(calls))
    config = color_logic.ColorVectorizeConfig(
        canvas_size=256, padding_ratio=0.1, max_colors=8,
        outline_detection=False, min_region_area=10, tuck_pixels=1,
    )
    svg, metrics, info = backend.convert_color(mono_image().convert("RGBA"), config)
    assert svg == "<svg>color</svg>"
    assert metrics == {"color_count": 2}
    assert info["backend"] == "macumba-svg"
    assert info["macumba_version"] == "0.1.1"
    assert calls[0][4] == {
        "max_colors": 8, "canvas": 256, "padding": 0.1,
        "outline_detection": False, "min_region_area": 10, "tuck_pixels": 1,
        "preserve_framing": False,
    }


def test_missing_package_falls_back_to_python_engine(monkeypatch):
    monkeypatch.setitem(sys.modules, "macumba", None)
    svg, metrics, info = backend.convert_mono(mono_image(), mono_logic.MonoVectorizeConfig())
    assert 'fill="currentColor"' in svg
    assert metrics
    assert info["backend"] == "python-fallback"
    assert info["macumba_version"] is None
    assert "not installed" in info["backend_reason"]


def test_unsupported_mono_option_falls_back_even_with_package(monkeypatch):
    calls = []
    monkeypatch.setitem(sys.modules, "macumba", stub_macumba(calls))
    config = mono_logic.MonoVectorizeConfig(mdl_merge=True)
    svg, _metrics, info = backend.convert_mono(mono_image(), config)
    assert calls == []
    assert 'fill="currentColor"' in svg
    assert info["backend"] == "python-fallback"
    assert info["unsupported_options"] == ["mdl_merge"]


def test_unsupported_color_options_fall_back_even_with_package(monkeypatch):
    calls = []
    monkeypatch.setitem(sys.modules, "macumba", stub_macumba(calls))
    config = color_logic.ColorVectorizeConfig(
        merge_color_distance=30.0,
        mono=mono_logic.MonoVectorizeConfig(continuity=False),
    )
    _svg, _metrics, info = backend.convert_color(mono_image().convert("RGBA"), config)
    assert calls == []
    assert info["backend"] == "python-fallback"
    assert info["unsupported_options"] == ["merge_color_distance", "continuity"]


def test_node_report_shows_package_backend_and_version(monkeypatch, tmp_path):
    calls = []
    monkeypatch.setitem(sys.modules, "macumba", stub_macumba(calls))
    node = mod("nodes.image.mono_vectorize").HondaMonoPictogramToSVG
    batch = torch.from_numpy(np.ones((1, 64, 64, 3), dtype=np.float32)).clone()
    out = node.execute(batch, output_directory=str(tmp_path), save_svg=False)
    report = json.loads(out.args[2])
    assert report["backend"] == "macumba-svg"
    assert report["macumba_version"] == "0.1.1"
    assert report["unsupported_options"] == []

    flat = mod("nodes.image.flat_vectorize").HondaFlatToSVG
    out = flat.execute(batch, output_directory=str(tmp_path), save_svg=False)
    report = json.loads(out.args[2])
    assert report["backend"] == "macumba-svg"
    assert report["macumba_version"] == "0.1.1"
