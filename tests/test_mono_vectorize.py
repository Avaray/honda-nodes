import json

import numpy as np
import torch
from conftest import mod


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
    assert inputs["optimal_path"].kwargs["default"] is True
    assert inputs["optimal_path_penalty"].kwargs["default"] == 1.1
    assert inputs["optimal_path_max_span"].kwargs["default"] == 400
    assert inputs["optimal_curve_deviation"].kwargs["default"] == 0.7
    assert inputs["continuity"].kwargs["default"] is True
    assert inputs["continuity_tolerance"].kwargs["default"] == 1.6
    assert inputs["continuity_min_run"].kwargs["default"] == 10.0
    assert inputs["compact_path"].kwargs["default"] is True
    assert inputs["compact_precision"].kwargs["default"] == 0.1
    assert inputs["mdl_merge"].kwargs["default"] is False
    assert inputs["mdl_merge_tolerance"].kwargs["default"] == 0.9
    assert inputs["mdl_merge_weight"].kwargs["default"] == 0.5
    assert inputs["curve_fairness"].kwargs["default"] is True
    assert inputs["fairness_iou_budget"].kwargs["default"] == 0.005
    assert schema.outputs[0].kwargs.get("is_output_list") is True


def test_execute_returns_svg_list_paths_and_report(tmp_path):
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
    assert report["algorithm_version"] == "2.1.0"
    assert report["config"]["optimal_path"] is True
    assert report["config"]["continuity"] is True
    assert "continuity_accepted_loops" in report["files"][0]["metrics"]
    assert "continuity_repairs" in report["files"][0]["metrics"]
    assert report["config"]["compact_path"] is True
    assert report["config"]["mdl_merge"] is False
    assert "mdl_merges" in report["files"][0]["metrics"]
    assert report["summary"] == {"converted": 2, "saved": 2}
    assert report["config"]["cleanup"] == 12
    assert report["config"]["epsilon"] == 1.0
    assert (tmp_path / "stylo-mono_00001.svg").read_text() == svgs[0]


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
    assert "continuity_tolerance: 1.6" in js
    assert "compact_path: true" in js
    assert "mdl_merge: false" in js
    assert "curve_fairness: true" in js
    assert 'threshold_mode: "auto (Otsu)"' in js
    assert "serialize: false" in js


def test_adaptive_macumba_defaults_and_render_back_metrics():
    logic = mod("nodes.image.mono_vectorize_logic")
    config = logic.MonoVectorizeConfig()
    assert config.corner_detection is True
    assert config.limit_curve_offset is True
    assert config.segment_length_smoothing is True
    assert config.bezier_fitting is True
    assert config.render_back_selection is True
    assert logic.ALGORITHM_VERSION == "2.1.0"
    assert config.optimal_path is True
    assert config.continuity is True

    from PIL import Image, ImageDraw

    image = Image.new("RGB", (128, 128), "white")
    draw = ImageDraw.Draw(image)
    draw.ellipse((20, 20, 108, 108), fill="black")
    draw.polygon([(64, 8), (82, 42), (46, 42)], fill="black")
    result = logic.vectorize_mono_image(image, config)
    assert result.metrics["render_back_iou"] > 0.95
    assert result.metrics["segment_count"] > 0
    assert sum(result.metrics["selected_path_modes"].values()) == result.metrics["path_count"]
