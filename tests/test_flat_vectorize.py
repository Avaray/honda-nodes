import json

import numpy as np
import torch
from conftest import mod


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
    assert inputs["min_region_area"].kwargs["default"] == 40
    assert inputs["cleanup"].kwargs["default"] == 12
    assert inputs["tuck_pixels"].kwargs["default"] == 3
    assert inputs["parallel_workers"].kwargs["default"] == 1
    assert schema.outputs[0].kwargs.get("is_output_list") is True


def test_execute_returns_svg_list_paths_and_report(tmp_path):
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
    assert report["algorithm_version"] == "0.1.0"
    assert report["family"] == "flat"
    metrics = report["files"][0]["metrics"]
    assert metrics["color_count"] >= 2
    assert metrics["outline_color"] is not None
    assert metrics["silhouette_iou"] > 0.95
    assert report["summary"] == {"converted": 2, "saved": 2}
    assert (tmp_path / "stylo-flat_00001.svg").read_text() == svgs[0]
