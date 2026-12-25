"""Unit tests for nodes/image/* (real torch when available, fake otherwise)."""

import json
import os

import numpy as np
import pytest
import torch
from conftest import mod
from PIL import Image, PngImagePlugin

wm_mod = mod("nodes.image.watermark")


def make_png(path, size=(16, 12), color=(30, 90, 160), text_chunks=None):
    info = None
    if text_chunks:
        info = PngImagePlugin.PngInfo()
        for k, v in text_chunks.items():
            info.add_text(k, v)
    Image.new("RGB", size, color).save(path, pnginfo=info)
    return str(path)


def tensor_from_image(img):
    arr = np.array(img).astype(np.float32) / 255.0
    return torch.from_numpy(arr).clone()[None,]


def batch_of(images):
    tensors = [tensor_from_image(i) for i in images]
    try:
        return torch.cat(tensors, dim=0)
    except Exception:
        # conftest FakeTensor fallback (no torch.cat): concat the raw arrays
        arr = np.concatenate([t.numpy() for t in tensors], axis=0)
        return type(tensors[0])(arr)


# --------------------------------------------------------------------------
# ImageSize
# --------------------------------------------------------------------------


def test_image_size(honda, unbox):
    cls = mod("nodes.image.image_size").HondaImageSize
    t = tensor_from_image(Image.new("RGB", (320, 240)))
    assert unbox(cls.execute(t)) == (320, 240)


# --------------------------------------------------------------------------
# LoadImage
# --------------------------------------------------------------------------


def test_load_image_by_name(honda, unbox, comfy_dirs):
    path = make_png(os.path.join(comfy_dirs.get_input_directory(), "t.png"), size=(8, 8))
    cls = mod("nodes.image.load_image").HondaLoadImage
    vals = unbox(cls.execute("t.png"))
    assert tuple(vals[0].shape) == (1, 8, 8, 3)
    assert vals[2] == path
    assert vals[3] == "png"
    assert vals[4] == 8 and vals[5] == 8  # Width, Height outputs
    assert isinstance(json.loads(vals[1]), dict)


def test_load_image_path_override_with_metadata(honda, unbox, tmp_path):
    p = make_png(tmp_path / "ov.png", size=(8, 8), text_chunks={"HondaTest": "yes"})
    cls = mod("nodes.image.load_image").HondaLoadImage
    vals = unbox(cls.execute("", p))
    assert vals[2] == p
    assert vals[3] == "png"
    assert json.loads(vals[1])["custom"]["PngText"]["HondaTest"] == "yes"


def test_load_image_block_execution(honda, unbox, tmp_path):
    cls = mod("nodes.image.load_image").HondaLoadImage
    out = cls.execute("")
    assert out.args == ()
    assert out.block_execution
    out = cls.execute("whatever.png", str(tmp_path / "missing.png"))
    assert out.args == ()
    assert out.block_execution


def test_load_image_jpg_format(honda, unbox, comfy_dirs):
    p = os.path.join(comfy_dirs.get_input_directory(), "t.jpg")
    Image.new("RGB", (8, 8)).save(p, quality=90)
    cls = mod("nodes.image.load_image").HondaLoadImage
    vals = unbox(cls.execute("t.jpg"))
    assert vals[3] == "jpg"


# --------------------------------------------------------------------------
# PreviewImage
# --------------------------------------------------------------------------


def test_preview_image_writes_temp_files(honda, unbox, comfy_dirs):
    cls = mod("nodes.image.preview_image").HondaPreviewImage
    imgs = [Image.new("RGB", (8, 8), (255, 0, 0)), Image.new("RGB", (8, 8), (0, 255, 0))]
    batch = batch_of(imgs)
    out = cls.execute(batch)
    assert unbox(out)[0] is batch
    files = out.ui["honda_preview_image"]
    assert len(files) == 2
    for f in files:
        assert f["filename"].startswith("honda_preview_")
        assert os.path.exists(os.path.join(comfy_dirs.get_temp_directory(), f["filename"]))


# --------------------------------------------------------------------------
# SaveImage
# --------------------------------------------------------------------------

SAVE_KW = dict(
    metadata="", path_override="", format_override="", filename="testimg",
    save_png=True, save_jpg=False, save_webp=False, png_compress_level=4,
    jpg_quality=95, webp_quality=95, webp_lossless=False, watermark=None,
)


def _save(cls, tmp_path, tensor, **over):
    kw = dict(SAVE_KW)
    kw["path_override"] = str(tmp_path)
    kw.update(over)
    return cls.execute(tensor, **kw)


def test_save_image_png_only(honda, unbox, tmp_path):
    cls = mod("nodes.image.save_image").HondaSaveImage
    t = tensor_from_image(Image.new("RGB", (8, 8)))
    vals = unbox(_save(cls, tmp_path, t))
    expected = str(tmp_path / "testimg_00001.png")
    assert vals[1] == expected and vals[2] == "" and vals[3] == ""
    assert vals[0] == [expected]
    assert os.path.exists(expected)


def test_save_image_all_toggles_off_falls_back_to_png(honda, unbox, tmp_path):
    cls = mod("nodes.image.save_image").HondaSaveImage
    t = tensor_from_image(Image.new("RGB", (8, 8)))
    vals = unbox(_save(cls, tmp_path, t, save_png=False))
    assert vals[1].endswith(".png")


def test_save_image_format_override_wins(honda, unbox, tmp_path):
    cls = mod("nodes.image.save_image").HondaSaveImage
    t = tensor_from_image(Image.new("RGB", (8, 8)))
    vals = unbox(_save(cls, tmp_path, t, format_override="jpeg"))
    assert vals[2].endswith(".jpg")
    assert vals[1] == ""


def test_save_image_counter_skips_existing(honda, unbox, tmp_path):
    (tmp_path / "testimg_00003.png").write_bytes(b"x")
    cls = mod("nodes.image.save_image").HondaSaveImage
    t = tensor_from_image(Image.new("RGB", (8, 8)))
    vals = unbox(_save(cls, tmp_path, t))
    assert vals[1] == str(tmp_path / "testimg_00004.png")


def test_save_image_batch(honda, unbox, tmp_path):
    cls = mod("nodes.image.save_image").HondaSaveImage
    imgs = [Image.new("RGB", (8, 8), (255, 0, 0)), Image.new("RGB", (8, 8), (0, 0, 255))]
    batch = batch_of(imgs)
    vals = unbox(_save(cls, tmp_path, batch))
    assert len(vals[0]) == 2
    assert vals[1] == str(tmp_path / "testimg_00001.png")


def test_save_image_metadata_injection(honda, unbox, tmp_path):
    cls = mod("nodes.image.save_image").HondaSaveImage
    t = tensor_from_image(Image.new("RGB", (8, 8)))
    meta = '{"custom": {"PngText": {"HondaTest": "saved"}}}'
    vals = unbox(_save(cls, tmp_path, t, metadata=meta))
    import ime

    assert ime.read_metadata(vals[1])["custom"]["PngText"]["HondaTest"] == "saved"


def test_save_image_with_text_watermark(honda, unbox, tmp_path):
    save_cls = mod("nodes.image.save_image").HondaSaveImage
    wm_cls = wm_mod.HondaWatermarkText
    wm = unbox(wm_cls.execute("HI", "[default]", 36, "#FFFFFF", 1.0, False, "center", 10))[0]
    t = tensor_from_image(Image.new("RGB", (64, 48), (10, 20, 30)))
    plain = unbox(_save(save_cls, tmp_path / "a", t))[1]
    marked = unbox(_save(save_cls, tmp_path / "b", t, watermark=wm))[1]
    with open(plain, "rb") as f:
        plain_bytes = f.read()
    with open(marked, "rb") as f:
        marked_bytes = f.read()
    assert plain_bytes != marked_bytes


# --------------------------------------------------------------------------
# WatermarkLoad / WatermarkText / apply_watermark helpers
# --------------------------------------------------------------------------


def test_watermark_load_by_name(honda, unbox, comfy_dirs):
    make_png(os.path.join(comfy_dirs.get_input_directory(), "wm.png"), size=(8, 8))
    cls = wm_mod.HondaWatermarkLoad
    out = cls.execute("wm.png", "", 0.7, 1.0, "bottom_right", 16)
    wm = unbox(out)[0]
    assert wm["type"] == "image"
    assert out.ui["honda_preview"][0]["filename"] == "wm.png"


def test_watermark_load_path_override_copies_to_input(honda, unbox, comfy_dirs, tmp_path):
    src = make_png(tmp_path / "external_wm.png", size=(8, 8))
    cls = wm_mod.HondaWatermarkLoad
    out = cls.execute("", src, 0.5, 1.0, "center", 8)
    assert unbox(out)[0]["type"] == "image"
    copied = os.path.join(comfy_dirs.get_input_directory(), "external_wm.png")
    assert os.path.exists(copied)
    assert out.ui["honda_preview"][0]["filename"] == "external_wm.png"


def test_watermark_load_block_execution_and_missing(honda, unbox):
    cls = wm_mod.HondaWatermarkLoad
    out = cls.execute("", "", 0.7, 1.0, "bottom_right", 16)
    assert out.args == () and out.block_execution
    with pytest.raises(FileNotFoundError):
        cls.execute("missing_wm.png", "", 0.7, 1.0, "bottom_right", 16)


def test_watermark_text_dict_passthrough(honda, unbox):
    wm = unbox(wm_mod.HondaWatermarkText.execute(
        "© Me", "[default]", 32, "#FF0000", 0.5, True, "top_left", 4))[0]
    assert wm == {"type": "text", "text": "© Me", "font": "[default]", "size": 32,
                  "color": "#FF0000", "opacity": 0.5, "shadow": True,
                  "position": "top_left", "margin": 4}


def _white_bbox(img):
    a = np.array(img.convert("RGB")).astype(int)
    mask = a.sum(axis=2) > 600
    rows = np.where(mask.any(axis=1))[0]
    cols = np.where(mask.any(axis=0))[0]
    if len(rows) == 0:
        return (0, 0)
    return (cols[-1] - cols[0] + 1, rows[-1] - rows[0] + 1)


def test_apply_watermark_text_multiline():
    base = Image.new("RGB", (200, 120), (10, 20, 30))
    one = wm_mod.apply_watermark(base, {"type": "text", "text": "line1line2",
                                        "font": "[default]", "size": 36, "color": "#FFFFFF",
                                        "opacity": 1.0, "shadow": False,
                                        "position": "center", "margin": 10})
    two = wm_mod.apply_watermark(base, {"type": "text", "text": "line1\\nline2",
                                        "font": "[default]", "size": 36, "color": "#FFFFFF",
                                        "opacity": 1.0, "shadow": False,
                                        "position": "center", "margin": 10})
    assert _white_bbox(two)[1] > _white_bbox(one)[1] + 3


def test_apply_watermark_image_and_empty():
    base = Image.new("RGB", (64, 64), (10, 20, 30))
    assert wm_mod.apply_watermark(base, {}) is base or wm_mod.apply_watermark(base, {}).size == base.size
    red = Image.new("RGBA", (16, 16), (255, 0, 0, 255))
    out = wm_mod.apply_watermark(base, {"type": "image", "image": red, "opacity": 1.0,
                                        "scale": 1.0, "position": "bottom_right", "margin": 4})
    assert np.array(out)[50, 50].sum() > np.array(base)[50, 50].sum()


def test_watermark_helpers():
    assert wm_mod._hex_to_rgb("#FF8800") == (255, 136, 0)
    assert wm_mod._hex_to_rgb("#FFF") == (255, 255, 255)
    assert wm_mod._hex_to_rgb("junk") == (255, 255, 255)
    assert wm_mod._calc_pos("bottom_right", 100, 80, 20, 10, 5) == (75, 65)
    assert wm_mod._calc_pos("bottom_left", 100, 80, 20, 10, 5) == (5, 65)
    assert wm_mod._calc_pos("top_right", 100, 80, 20, 10, 5) == (75, 5)
    assert wm_mod._calc_pos("top_left", 100, 80, 20, 10, 5) == (5, 5)
    assert wm_mod._calc_pos("center", 100, 80, 20, 10, 5) == (40, 35)
    assert wm_mod._resolve_font("[default]", 20) is not None
    assert wm_mod._resolve_font("no-such-font-xyz", 20) is not None


# --------------------------------------------------------------------------
# Save Image: metadata source copy (added later)
# --------------------------------------------------------------------------


def test_save_image_copies_metadata_from_source(honda, unbox, tmp_path):
    import ime

    cls = mod("nodes.image.save_image").HondaSaveImage
    source = make_png(tmp_path / "source.png",
                      text_chunks={"HondaTest": "from-source", "Shared": "source"})
    t = tensor_from_image(Image.new("RGB", (8, 8)))
    vals = unbox(_save(cls, tmp_path / "out", t, metadata_source_path=source))
    data = ime.read_metadata(vals[1])
    assert data["custom"]["PngText"]["HondaTest"] == "from-source"
    assert data["custom"]["PngText"]["Shared"] == "source"


def test_save_image_explicit_metadata_wins_over_source(honda, unbox, tmp_path):
    import ime

    cls = mod("nodes.image.save_image").HondaSaveImage
    source = make_png(tmp_path / "source.png",
                      text_chunks={"HondaTest": "from-source", "Shared": "source"})
    t = tensor_from_image(Image.new("RGB", (8, 8)))
    explicit = '{"custom": {"PngText": {"Shared": "explicit"}}}'
    vals = unbox(_save(cls, tmp_path / "out", t, metadata=explicit,
                       metadata_source_path=source))
    data = ime.read_metadata(vals[1])
    assert data["custom"]["PngText"]["Shared"] == "explicit"
    assert data["custom"]["PngText"]["HondaTest"] == "from-source"


def test_save_image_missing_metadata_source_raises(honda, unbox, tmp_path):
    cls = mod("nodes.image.save_image").HondaSaveImage
    t = tensor_from_image(Image.new("RGB", (8, 8)))
    with pytest.raises(FileNotFoundError):
        _save(cls, tmp_path / "out", t, metadata_source_path=str(tmp_path / "missing.png"))


def test_save_image_empty_source_metadata_is_ok(honda, unbox, tmp_path):
    cls = mod("nodes.image.save_image").HondaSaveImage
    source = make_png(tmp_path / "plain.png")
    t = tensor_from_image(Image.new("RGB", (8, 8)))
    vals = unbox(_save(cls, tmp_path / "out", t, metadata_source_path=source))
    assert os.path.exists(vals[1])


def test_save_image_source_metadata_into_jpg(honda, unbox, tmp_path):
    import ime

    cls = mod("nodes.image.save_image").HondaSaveImage
    source = make_png(tmp_path / "source.png", text_chunks={"HondaTest": "from-source"})
    t = tensor_from_image(Image.new("RGB", (8, 8)))
    vals = unbox(_save(cls, tmp_path / "out", t, save_png=False, save_jpg=True,
                       metadata_source_path=source))
    assert vals[2].endswith(".jpg")
    dumped = json.dumps(ime.read_metadata(vals[2]))
    assert "HondaTest" in dumped


def test_load_image_fingerprint_tracks_file(honda, unbox, comfy_dirs):
    path = make_png(os.path.join(comfy_dirs.get_input_directory(), "fp.png"), size=(8, 8))
    cls = mod("nodes.image.load_image").HondaLoadImage
    fp1 = cls.fingerprint_inputs("fp.png")
    assert cls.fingerprint_inputs("fp.png") == fp1
    # override path fingerprints the override file itself
    assert cls.fingerprint_inputs("", path) == cls.fingerprint_inputs("whatever.png", path)
    # content change (different size) busts the fingerprint
    make_png(path, size=(16, 8))
    assert cls.fingerprint_inputs("fp.png") != fp1
    # missing files produce a stable sentinel (execute() raises as before)
    assert cls.fingerprint_inputs("missing_fp.png") == cls.fingerprint_inputs("missing_fp.png")


def test_watermark_tiny_scale_does_not_crash(honda, unbox):
    base = Image.new("RGB", (32, 32), (10, 20, 30))
    red = Image.new("RGBA", (16, 16), (255, 0, 0, 255))
    out = wm_mod.apply_watermark(base, {"type": "image", "image": red, "opacity": 1.0,
                                        "scale": 0.001, "position": "center", "margin": 0})
    assert out.size == (32, 32)
