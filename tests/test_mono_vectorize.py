import importlib.util
import json

import numpy as np
import pytest
import torch
from conftest import mod

requires_macumba = pytest.mark.skipif(
    importlib.util.find_spec("macumba") is None,
    reason="macumba-svg package is not installed",
)

# Inputs the node must not offer: advanced tunables of the removed
# embedded engine (no macumba-svg package equivalent) and the duotone
# inputs, dropped ahead of Macumba removing duotone in its next release.
REMOVED_INPUTS = {
    "corner_detection", "corner_angle", "limit_curve_offset",
    "max_curve_offset", "segment_length_smoothing", "bezier_fitting",
    "render_back_selection", "optimal_path_penalty",
    "optimal_path_max_span", "optimal_curve_deviation",
    "continuity_tolerance", "continuity_min_run", "compact_precision",
    "mdl_merge", "mdl_merge_tolerance", "mdl_merge_weight",
    "curve_fairness", "fairness_iou_budget", "intent_dp",
    "intent_dp_byte_weight", "intent_dp_curvature_weight",
    "intent_dp_coverage", "coverage_sdf", "collection_grammar",
    "small_size_polish", "fair_curve_tolerance", "fair_curve_window",
    "duotone", "duotone_opacity",
}


def pictogram_batch(count=2):
    frames = []
    for _ in range(count):
        arr = np.ones((128, 128, 3), dtype=np.float32)
        yy, xx = np.mgrid[:128, :128]
        arr[(yy - 64) ** 2 + (xx - 64) ** 2 < 40**2] = 0
        arr[(yy - 64) ** 2 + (xx - 64) ** 2 < 14**2] = 1
        frames.append(arr)
    return torch.from_numpy(np.stack(frames)).clone()


def test_schema_defaults_are_balanced_sweet_spot():
    node = mod("nodes.image.mono_vectorize").HondaMonoPictogramToSVG
    schema = node.define_schema()
    inputs = {item.id: item for item in schema.inputs}
    assert schema.node_id == "Honda_MonoPictogramToSVG"
    assert schema.display_name == "🖼 Mono Pictogram to SVG"
    assert schema.is_output_node is True
    assert inputs["cleanup"].kwargs["default"] == 12
    assert inputs["epsilon"].kwargs["default"] == 1.0
    assert inputs["smooth"].kwargs["default"] is True
    assert inputs["optimal_path"].kwargs["default"] is True
    assert inputs["continuity"].kwargs["default"] is True
    assert inputs["compact_path"].kwargs["default"] is True
    assert inputs["semantic_detail_protection"].kwargs["default"] is True
    assert inputs["fair_curve"].kwargs["default"] is True
    assert inputs["preserve_framing"].kwargs["default"] is False
    assert not REMOVED_INPUTS & inputs.keys()
    # New package options are appended after the long-standing inputs.
    assert [item.id for item in schema.inputs][-6:] == [
        "parallel_workers", "preserve_framing", "foreground",
        "background", "foreground_class", "background_class",
    ]
    for paint in ("foreground", "background", "foreground_class", "background_class"):
        assert inputs[paint].kwargs["default"] == ""

    assert schema.outputs[0].kwargs.get("is_output_list") is True


@requires_macumba
def test_execute_returns_svg_list_paths_and_report(tmp_path):
    import macumba

    node = mod("nodes.image.mono_vectorize").HondaMonoPictogramToSVG
    out = node.execute(
        pictogram_batch(2),
        filename_prefix="stylo-mono",
        output_directory=str(tmp_path),
        save_svg=True,
        cleanup=12,
        epsilon=1.0,
        threshold_mode="auto (Otsu)",
        threshold=128,
        canvas_size=512,
        padding_percent=6.25,
        smooth=True,
    )
    svgs, paths, report_json = out.args
    assert len(svgs) == 2
    assert 'fill="currentColor"' in svgs[0]
    assert 'fill-rule="evenodd"' in svgs[0]
    assert len(paths) == 2
    assert paths[0].endswith("stylo-mono_00001.svg")
    assert paths[1].endswith("stylo-mono_00002.svg")
    report = json.loads(report_json)
    assert report["algorithm"] == "Macumba"
    assert report["algorithm_version"] == macumba.__version__
    assert report["backend"] == "macumba-svg"
    assert report["macumba_version"] == macumba.__version__
    assert report["config"]["optimal_path"] is True
    assert report["config"]["continuity"] is True
    assert report["config"]["compact_path"] is True
    assert "duotone" not in report["config"]
    assert "duotone_opacity" not in report["config"]
    assert report["config"]["preserve_framing"] is False
    assert "continuity_accepted_loops" in report["files"][0]["metrics"]
    assert "continuity_repairs" in report["files"][0]["metrics"]
    assert report["files"][0]["metrics"]["render_back_iou"] > 0.95
    assert report["summary"] == {"converted": 2, "saved": 2}
    assert report["config"]["cleanup"] == 12
    assert report["config"]["epsilon"] == 1.0
    assert (tmp_path / "stylo-mono_00001.svg").read_text() == svgs[0]


@requires_macumba
def test_execute_preserve_framing(tmp_path):
    node = mod("nodes.image.mono_vectorize").HondaMonoPictogramToSVG
    out = node.execute(
        pictogram_batch(1),
        output_directory=str(tmp_path),
        save_svg=False,
        preserve_framing=True,
    )
    svgs, _paths, report_json = out.args
    assert "fill-opacity" not in svgs[0]
    report = json.loads(report_json)
    assert report["files"][0]["metrics"]["layer_count"] == 1
    assert "duotone" not in report["config"]
    assert report["config"]["preserve_framing"] is True


@requires_macumba
def test_execute_can_skip_saving(tmp_path):
    node = mod("nodes.image.mono_vectorize").HondaMonoPictogramToSVG
    out = node.execute(
        pictogram_batch(1),
        filename_prefix="icon",
        output_directory=str(tmp_path),
        save_svg=False,
        cleanup=12,
        epsilon=1.0,
        threshold_mode="fixed",
        threshold=128,
        canvas_size=512,
        padding_percent=6.25,
        smooth=True,
    )
    svgs, paths, report_json = out.args
    assert len(svgs) == 1
    assert paths == []
    assert json.loads(report_json)["summary"] == {"converted": 1, "saved": 0}
    assert list(tmp_path.iterdir()) == []


def test_frontend_reset_button_has_macumba_defaults():
    from pathlib import Path

    js = (
        Path(__file__).resolve().parent.parent / "web" / "js" / "mono_vectorize.js"
    ).read_text(encoding="utf-8")
    assert "Reset to Macumba defaults" in js
    assert "cleanup: 12" in js
    assert "epsilon: 1.0" in js
    assert "optimal_path: true" in js
    assert "continuity: true" in js
    assert "compact_path: true" in js
    assert "semantic_detail_protection: true" in js
    assert "fair_curve: true" in js
    assert "duotone" not in js.lower()
    assert "preserve_framing: false" in js
    assert 'foreground: ""' in js
    assert 'background_class: ""' in js
    assert 'threshold_mode: "auto (Otsu)"' in js
    assert "serialize: false" in js
    for removed in REMOVED_INPUTS:
        assert f"{removed}:" not in js
