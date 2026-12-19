"""Tests for metadata format translation (pure) and the ime-backed nodes."""

import json

import pytest
from PIL import Image, PngImagePlugin

from conftest import mod

fmt = mod("nodes.metadata.format_translation")


@pytest.fixture()
def png_plain(tmp_path):
    p = tmp_path / "plain.png"
    Image.new("RGB", (8, 8), (10, 20, 30)).save(p)
    return str(p)


@pytest.fixture()
def png_with_text(tmp_path):
    p = tmp_path / "tagged.png"
    info = PngImagePlugin.PngInfo()
    info.add_text("HondaTest", "yes")
    info.add_text("Comment", "hello meta")
    Image.new("RGB", (8, 8), (10, 20, 30)).save(p, pnginfo=info)
    return str(p)


@pytest.fixture()
def jpg_plain(tmp_path):
    p = tmp_path / "plain.jpg"
    Image.new("RGB", (8, 8), (10, 20, 30)).save(p, quality=90)
    return str(p)


# --------------------------------------------------------------------------
# detect_format_from_file
# --------------------------------------------------------------------------


def test_detect_format_magic_bytes(tmp_path):
    png = tmp_path / "a.png"
    png.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 16)
    jpg = tmp_path / "a.jpg"
    jpg.write_bytes(b"\xff\xd8\xff\xe0" + b"\x00" * 16)
    webp = tmp_path / "a.webp"
    webp.write_bytes(b"RIFF\x00\x00\x00\x00WEBP" + b"\x00" * 4)
    txt = tmp_path / "a.txt"
    txt.write_text("hello")
    assert fmt.detect_format_from_file(str(png)) == "png"
    assert fmt.detect_format_from_file(str(jpg)) == "jpg"
    assert fmt.detect_format_from_file(str(webp)) == "webp"
    assert fmt.detect_format_from_file(str(txt)) == "unknown"
    assert fmt.detect_format_from_file(str(tmp_path / "missing.png")) == "unknown"


# --------------------------------------------------------------------------
# translate_metadata
# --------------------------------------------------------------------------


def test_translate_usercomment_to_pngtext():
    src = json.dumps({"custom": {"UserComment": {"a": "1"}}})
    out = json.loads(fmt.translate_metadata(src, "png"))
    assert out["custom"]["PngText"] == {"a": "1"}
    assert "UserComment" not in out["custom"]


def test_translate_pngtext_to_usercomment_for_jpg_and_webp():
    src = json.dumps({"custom": {"PngText": {"k": "v"}}})
    for target in ("jpg", "webp"):
        out = json.loads(fmt.translate_metadata(src, target))
        assert out["custom"]["UserComment"] == {"k": "v"}
        assert "PngText" not in out["custom"]


def test_translate_scalar_usercomment_wrapped():
    src = json.dumps({"custom": {"UserComment": "plain text"}})
    out = json.loads(fmt.translate_metadata(src, "png"))
    assert out["custom"]["PngText"] == {"UserComment": "plain text"}


def test_translate_passthrough_cases():
    assert fmt.translate_metadata("", "png") == ""
    assert fmt.translate_metadata("{}", "png") == "{}"
    assert fmt.translate_metadata("not json", "png") == "not json"
    assert fmt.translate_metadata("[1,2]", "png") == "[1,2]"
    no_custom = '{"exif": {"Artist": "A"}}'
    assert fmt.translate_metadata(no_custom, "png") == no_custom
    already = json.dumps({"custom": {"PngText": {"a": "1"}}})
    assert fmt.translate_metadata(already, "png") == already


# --------------------------------------------------------------------------
# sanitize_for_ime
# --------------------------------------------------------------------------


def test_sanitize_wraps_unknown_keys_png():
    src = json.dumps({"rating": 5, "tags": ["a"], "custom": {"PngText": {"x": "y"}}})
    out = json.loads(fmt.sanitize_for_ime(src, "png"))
    assert set(out.keys()) == {"custom"}
    assert out["custom"]["PngText"] == {"x": "y", "rating": "5", "tags": '["a"]'}


def test_sanitize_wraps_unknown_keys_jpg():
    src = json.dumps({"rating": 5})
    out = json.loads(fmt.sanitize_for_ime(src, "jpg"))
    assert out == {"custom": {"UserComment": {"rating": 5}}}


def test_sanitize_empty_and_invalid():
    assert fmt.sanitize_for_ime("", "png") == ""
    assert fmt.sanitize_for_ime("{}", "png") == ""
    assert fmt.sanitize_for_ime("not json", "png") == ""
    assert fmt.sanitize_for_ime("[1]", "png") == ""


def test_sanitize_translates_mismatched_structure():
    src = json.dumps({"custom": {"UserComment": {"a": "1"}}})
    out = json.loads(fmt.sanitize_for_ime(src, "png"))
    assert out["custom"]["PngText"] == {"a": "1"}


# --------------------------------------------------------------------------
# ConvertMetadataFormat node
# --------------------------------------------------------------------------


def test_convert_node(honda, unbox):
    cls = mod("nodes.metadata.convert_metadata").HondaConvertMetadataFormat
    src = json.dumps({"custom": {"UserComment": {"a": "1"}}})
    out = json.loads(unbox(cls.execute(src, "png"))[0])
    assert out["custom"]["PngText"] == {"a": "1"}


# --------------------------------------------------------------------------
# ExtractMetadata node (real ime)
# --------------------------------------------------------------------------


def test_extract_metadata_png_text(honda, unbox, png_with_text):
    cls = mod("nodes.metadata.extract_metadata").HondaExtractMetadata
    out = cls.execute(png_with_text)
    text = unbox(out)[0]
    data = json.loads(text)
    assert data["custom"]["PngText"]["HondaTest"] == "yes"
    assert out.ui["resolved_path"] == (png_with_text,)
    assert out.ui["metadata_text"] == (text,)


def test_extract_metadata_errors(honda, unbox, tmp_path):
    cls = mod("nodes.metadata.extract_metadata").HondaExtractMetadata
    with pytest.raises(ValueError):
        cls.execute("")
    with pytest.raises(FileNotFoundError):
        cls.execute(str(tmp_path / "missing.png"))


def test_extract_metadata_without_ime(monkeypatch):
    m = mod("nodes.metadata.extract_metadata")
    monkeypatch.setattr(m, "ime", None)
    cls = m.HondaExtractMetadata
    with pytest.raises(FileNotFoundError, match="image-metadata-editor-py"):
        cls.execute(__file__)


# --------------------------------------------------------------------------
# WriteMetadata node (real ime)
# --------------------------------------------------------------------------


def test_write_metadata_to_output_path_copies(honda, unbox, png_plain, tmp_path):
    cls = mod("nodes.metadata.write_metadata").HondaWriteMetadata
    before = open(png_plain, "rb").read()
    out_path = str(tmp_path / "written.png")
    meta = '{"custom": {"PngText": {"HondaTest": "written"}}}'
    assert unbox(cls.execute(png_plain, meta, out_path)) == (out_path,)
    # original untouched when output_path is given
    assert open(png_plain, "rb").read() == before
    import ime

    read_back = ime.read_metadata(out_path)
    assert read_back["custom"]["PngText"]["HondaTest"] == "written"


def test_write_metadata_in_place(honda, unbox, png_plain):
    cls = mod("nodes.metadata.write_metadata").HondaWriteMetadata
    meta = '{"custom": {"PngText": {"HondaTest": "inplace"}}}'
    assert unbox(cls.execute(png_plain, meta)) == (png_plain,)
    import ime

    assert ime.read_metadata(png_plain)["custom"]["PngText"]["HondaTest"] == "inplace"


def test_write_metadata_unknown_keys_are_sanitized(honda, unbox, png_plain):
    cls = mod("nodes.metadata.write_metadata").HondaWriteMetadata
    unbox(cls.execute(png_plain, '{"rating": 5}'))
    import ime

    assert ime.read_metadata(png_plain)["custom"]["PngText"]["rating"] == "5"


def test_write_metadata_validation_errors(honda, unbox, png_plain, tmp_path):
    cls = mod("nodes.metadata.write_metadata").HondaWriteMetadata
    with pytest.raises(ValueError):
        cls.execute("", "{}")
    with pytest.raises(FileNotFoundError):
        cls.execute(str(tmp_path / "missing.png"), "{}")
    with pytest.raises(ValueError):
        cls.execute(png_plain, "not json")
    with pytest.raises(ValueError):
        cls.execute(png_plain, "[1,2]")
    with pytest.raises(ValueError):
        cls.execute(png_plain, "{}")
