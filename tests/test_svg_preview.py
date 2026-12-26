from pathlib import Path

from conftest import mod

preview = mod("nodes.image.svg_preview")


def test_svg_preview_schema_and_payload():
    schema = preview.HondaSVGPreview.define_schema()
    assert schema.node_id == "Honda_SVGPreview"
    assert schema.display_name == "🖼 SVG Preview"
    assert schema.is_input_list is True
    # io.Array.Input is a generic socket input and does not accept
    # force_input in real ComfyUI; passing it breaks node registration.
    assert "force_input" not in schema.inputs[1].kwargs
    assert schema.inputs[4].kwargs["default"] is False
    assert [item.id for item in schema.inputs] == [
        "svg", "svg_paths", "background", "thumbnail_size",
        "show_small_sizes", "show_filenames",
    ]

    out = preview.HondaSVGPreview.execute(
        ["<svg>one</svg>", "<svg>two</svg>"],
        [["/tmp/a_00001.svg", "/tmp/a_00002.svg"]],
        ["black"],
        [192],
        [True],
        [True],
    )
    assert out.args[0] == ["<svg>one</svg>", "<svg>two</svg>"]
    payload = out.ui["honda_svg_preview"][0]
    assert payload["background"] == "black"
    assert payload["thumbnail_size"] == 192
    assert [item["filename"] for item in payload["items"]] == [
        "a_00001.svg", "a_00002.svg",
    ]


def test_svg_preview_frontend_renders_vector_images():
    js = (
        Path(__file__).resolve().parent.parent / "web" / "js" / "svg_preview.js"
    ).read_text(encoding="utf-8")
    assert "data:image/svg+xml" in js
    assert "SMALL_SIZES = [24, 32, 48, 64, 128]" in js
    assert "serialize: false" in js
