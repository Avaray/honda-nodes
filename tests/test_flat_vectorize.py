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

# Options of the removed embedded engine; the macumba-svg package API has
# no equivalent for them, so the node must not offer them.
REMOVED_INPUTS = {
    "merge_color_distance", "outline_threshold", "cleanup",
    "continuity", "fair_curve", "compact_path",
}


def flat_batch(count=2):
    frames = []
    for _ in range(count):
        arr = np.ones((128, 128, 4), dtype=np.float32)
        arr[..., 3] = 0  # transparent background
        yy, xx = np.mgrid[:128, :128]
        outline = (yy - 64) ** 2 + (xx - 64) ** 2 < 44**2
        fill = (yy - 64) ** 2 + (xx - 64) ** 2 < 36**2
        detail = (yy - 64) ** 2 + (xx - 64) ** 2 < 14**2
        arr[outline] = (0.05, 0.05, 0.05, 1)
        arr[fill] = (1.0, 0.72, 0.78, 1)
        arr[detail] = (1.0, 1.0, 1.0, 1)
        frames.append(arr)
    return torch.from_numpy(np.stack(frames)).clone()


def test_schema_defaults():
    node = mod("nodes.image.flat_vectorize").HondaFlatToSVG
    schema = node.define_schema()
    inputs = {item.id: item for item in schema.inputs}
    assert schema.node_id == "Honda_FlatToSVG"
    assert schema.display_name == "🖼 Flat to SVG"
    assert schema.is_output_node is True
    assert inputs["max_colors"].kwargs["default"] == 14
    assert inputs["outline_detection"].kwargs["default"] is True
    # Matches the macumba-svg 0.2.0 package default.
    assert inputs["min_region_area"].kwargs["default"] == 100
    assert inputs["tuck_pixels"].kwargs["default"] == 3
    assert inputs["semantic_detail_protection"].kwargs["default"] is True
    assert inputs["preserve_framing"].kwargs["default"] is False
    assert inputs["parallel_workers"].kwargs["default"] == 1
    assert not REMOVED_INPUTS & inputs.keys()
    # New package options are appended after the long-standing inputs.
    assert [item.id for item in schema.inputs][-2:] == [
        "semantic_detail_protection", "preserve_framing",
    ]
    assert schema.outputs[0].kwargs.get("is_output_list") is True


@requires_macumba
def test_execute_returns_svg_list_paths_and_report(tmp_path):
    import macumba

    node = mod("nodes.image.flat_vectorize").HondaFlatToSVG
    out = node.execute(
        flat_batch(2),
        filename_prefix="stylo-flat",
        output_directory=str(tmp_path),
        save_svg=True,
    )
    svgs, paths, report_json = out.args
    assert len(svgs) == 2
    assert 'viewBox="0 0 512 512"' in svgs[0]
    assert 'fill-rule="evenodd"' in svgs[0]
    assert len(paths) == 2
    assert paths[0].endswith("stylo-flat_00001.svg")
    report = json.loads(report_json)
    assert report["algorithm"] == "Macumba Color"
    assert report["algorithm_version"] == macumba.__version__
    assert report["backend"] == "macumba-svg"
    assert report["macumba_version"] == macumba.__version__
    assert report["family"] == "flat"
    assert report["config"]["min_region_area"] == 100
    assert report["config"]["semantic_detail_protection"] is True
    assert report["config"]["preserve_framing"] is False
    metrics = report["files"][0]["metrics"]
    assert metrics["colors"] >= 2
    assert metrics["outline_color"] is not None
    assert metrics["render_back_iou"] > 0.95
    assert report["summary"] == {"converted": 2, "saved": 2}
    assert (tmp_path / "stylo-flat_00001.svg").read_text() == svgs[0]


def test_frontend_reset_button_has_macumba_defaults():
    from pathlib import Path

    js = (
        Path(__file__).resolve().parent.parent / "web" / "js" / "flat_vectorize.js"
    ).read_text(encoding="utf-8")
    assert "Reset to Macumba Color defaults" in js
    assert "max_colors: 14" in js
    assert "outline_detection: true" in js
    assert "min_region_area: 100" in js
    assert "tuck_pixels: 3" in js
    assert "semantic_detail_protection: true" in js
    assert "preserve_framing: false" in js
    assert "serialize: false" in js
    for removed in REMOVED_INPUTS:
        assert f"{removed}:" not in js
