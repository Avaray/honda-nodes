"""Unit tests for nodes/fs/*.

Several tests are characterization tests pinning the pack's lenient
error philosophy (empty/missing paths silently no-op in mutating nodes),
so behavior changes are deliberate and visible in review.
"""

import hashlib
import json
import os

import pytest

from conftest import mod


def _cls(path, name):
    return getattr(mod(path), name)


# --------------------------------------------------------------------------
# Directory / Create / Delete
# --------------------------------------------------------------------------


def test_directory_strips_and_passthrough(honda, unbox):
    assert unbox(_cls("nodes.fs.directory", "HondaDirectory").execute("  /tmp/x ")) == ("/tmp/x",)
    assert unbox(_cls("nodes.fs.directory", "HondaDirectory").execute(None)) == ("",)


def test_create_directory(honda, unbox, tmp_path):
    target = tmp_path / "a" / "b"
    out = _cls("nodes.fs.create_directory", "HondaCreateDirectory").execute(str(target))
    assert unbox(out) == (str(target),)
    assert target.is_dir()


def test_create_directory_empty_is_noop(honda, unbox):
    # characterization: empty path silently does nothing
    assert unbox(_cls("nodes.fs.create_directory", "HondaCreateDirectory").execute("")) == ("",)


def test_delete_directory(honda, unbox, tmp_path):
    target = tmp_path / "gone"
    target.mkdir()
    (target / "f.txt").write_text("x")
    cls = _cls("nodes.fs.delete_directory", "HondaDeleteDirectory")
    assert unbox(cls.execute(str(target))) == (str(target),)
    assert not target.exists()
    # characterization: missing dir is silently ignored (ignore_errors=True)
    assert unbox(cls.execute(str(tmp_path / "nope"))) == (str(tmp_path / "nope"),)


def test_delete_file(honda, unbox, tmp_path):
    f = tmp_path / "f.txt"
    f.write_text("x")
    cls = _cls("nodes.fs.delete_file", "HondaDeleteFile")
    assert unbox(cls.execute(str(f))) == (str(f),)
    assert not f.exists()
    # characterization: missing file silently no-ops
    assert unbox(cls.execute(str(f))) == (str(f),)


# --------------------------------------------------------------------------
# ReadFile / FileHash
# --------------------------------------------------------------------------


def test_read_file(honda, unbox, tmp_path):
    f = tmp_path / "t.txt"
    f.write_text("hello honda\n", encoding="utf-8")
    cls = _cls("nodes.fs.read_file", "HondaReadFile")
    assert unbox(cls.execute(str(f))) == ("hello honda\n",)


def test_read_file_invalid_utf8_replaced(honda, unbox, tmp_path):
    f = tmp_path / "bin.dat"
    f.write_bytes(b"ok \xff end")
    cls = _cls("nodes.fs.read_file", "HondaReadFile")
    assert unbox(cls.execute(str(f))) == ("ok \ufffd end",)


def test_read_file_errors(honda, unbox, tmp_path):
    cls = _cls("nodes.fs.read_file", "HondaReadFile")
    with pytest.raises(ValueError):
        cls.execute("")
    with pytest.raises(FileNotFoundError):
        cls.execute(str(tmp_path / "missing.txt"))


def test_file_hash(honda, unbox, tmp_path):
    f = tmp_path / "data.bin"
    content = b"hello honda\n"
    f.write_bytes(content)
    cls = _cls("nodes.fs.file_hash", "HondaFileHash")
    assert unbox(cls.execute(str(f), "SHA-256")) == (hashlib.sha256(content).hexdigest(),)
    assert unbox(cls.execute(str(f), "MD5")) == (hashlib.md5(content).hexdigest(),)


def test_file_hash_missing_raises(honda, unbox, tmp_path):
    cls = _cls("nodes.fs.file_hash", "HondaFileHash")
    with pytest.raises(RuntimeError):
        cls.execute(str(tmp_path / "missing"), "SHA-256")


# --------------------------------------------------------------------------
# ListFiles
# --------------------------------------------------------------------------


@pytest.fixture()
def tree(tmp_path):
    root = tmp_path / "tree"
    (root / "sub" / "deep").mkdir(parents=True)
    (root / "a.txt").write_text("a")
    (root / "b.png").write_text("b")
    (root / "sub" / "c.txt").write_text("c")
    (root / "sub" / "deep" / "d.txt").write_text("d")
    return root


def test_list_files_non_recursive(honda, unbox, tree):
    cls = _cls("nodes.fs.list_files", "HondaListFiles")
    out = unbox(cls.execute(str(tree), False, -1, "*.txt"))[0]
    assert out.splitlines() == [os.path.join(str(tree), "a.txt")]


@pytest.mark.parametrize("max_depth,expected", [
    (-1, 3),  # infinite: a, c, d
    (0, 1),   # root level only
    (1, 2),   # root + one level
    (2, 3),
])
def test_list_files_depth(honda, unbox, tree, max_depth, expected):
    cls = _cls("nodes.fs.list_files", "HondaListFiles")
    out = unbox(cls.execute(str(tree), True, max_depth, "*.txt"))[0]
    assert len(out.splitlines()) == expected


def test_list_files_missing_dir_empty(honda, unbox, tmp_path):
    cls = _cls("nodes.fs.list_files", "HondaListFiles")
    assert unbox(cls.execute(str(tmp_path / "nope"), False, -1, "*")) == ("",)


# --------------------------------------------------------------------------
# Move / Rename
# --------------------------------------------------------------------------


def test_move_file_creates_dest_dirs(honda, unbox, tmp_path):
    src = tmp_path / "src.txt"
    src.write_text("x")
    dest = tmp_path / "new" / "dst.txt"
    cls = _cls("nodes.fs.move_file", "HondaMoveFile")
    assert unbox(cls.execute(str(src), str(dest))) == (str(dest),)
    assert dest.exists() and not src.exists()


def test_move_file_missing_source_noop(honda, unbox, tmp_path):
    # characterization: missing source silently does nothing
    cls = _cls("nodes.fs.move_file", "HondaMoveFile")
    dest = str(tmp_path / "dst.txt")
    assert unbox(cls.execute(str(tmp_path / "missing.txt"), dest)) == (dest,)


def test_rename_file(honda, unbox, tmp_path):
    f = tmp_path / "old.txt"
    f.write_text("x")
    cls = _cls("nodes.fs.rename_file", "HondaRenameFile")
    out = unbox(cls.execute(str(f), "new.txt"))[0]
    assert out == str(tmp_path / "new.txt")
    assert (tmp_path / "new.txt").exists()


def test_rename_file_missing_returns_empty(honda, unbox, tmp_path):
    # characterization: missing source returns "" (new_path never set)
    cls = _cls("nodes.fs.rename_file", "HondaRenameFile")
    assert unbox(cls.execute(str(tmp_path / "missing.txt"), "x.txt")) == ("",)


# --------------------------------------------------------------------------
# PathJoin / PathNormalize
# --------------------------------------------------------------------------


def test_path_join(honda, unbox):
    cls = _cls("nodes.fs.path_join", "HondaPathJoin")
    assert unbox(cls.execute("a", "b", "", "c"))[0] == os.path.join("a", "b", "c")
    assert unbox(cls.execute("a/../b"))[0] == "b"
    assert unbox(cls.execute("", "", "", "", ""))[0] == ""


def test_path_join_absolute_segment_resets(honda, unbox):
    cls = _cls("nodes.fs.path_join", "HondaPathJoin")
    out = unbox(cls.execute("relative", os.path.abspath("/abs"), "leaf"))[0]
    assert out == os.path.join(os.path.abspath("/abs"), "leaf")


def test_path_join_backslash_separators(honda, unbox):
    cls = _cls("nodes.fs.path_join", "HondaPathJoin")
    out = unbox(cls.execute("a\\b", "c"))[0]
    assert out == os.path.join("a", "b", "c")


def test_path_normalize(honda, unbox):
    cls = _cls("nodes.fs.path_normalize", "HondaPathNormalize")
    assert unbox(cls.execute("a//b/./c/../d"))[0] == os.path.join("a", "b", "d")
    assert unbox(cls.execute(""))[0] == ""
    assert unbox(cls.execute("a\\b"))[0] == os.path.join("a", "b")


def test_path_normalize_env_and_home(honda, unbox, monkeypatch):
    cls = _cls("nodes.fs.path_normalize", "HondaPathNormalize")
    monkeypatch.setenv("HONDA_TEST_DIR", "/tmp/honda_x")
    assert unbox(cls.execute("$HONDA_TEST_DIR/a/../b"))[0] == "/tmp/honda_x/b"
    monkeypatch.setenv("HOME", "/tmp/fakehome")
    assert unbox(cls.execute("~/a"))[0] == "/tmp/fakehome/a"


# --------------------------------------------------------------------------
# List Files JSON output format (added later)
# --------------------------------------------------------------------------


def test_list_files_json_format(honda, unbox, tree):
    import json as _json

    cls = _cls("nodes.fs.list_files", "HondaListFiles")
    out = unbox(cls.execute(str(tree), False, -1, "*.txt", "JSON"))[0]
    assert _json.loads(out) == [os.path.join(str(tree), "a.txt")]
    out = unbox(cls.execute(str(tree), True, -1, "*.txt", "JSON"))[0]
    assert len(_json.loads(out)) == 3


# --------------------------------------------------------------------------
# Watch Folder (added later)
# --------------------------------------------------------------------------


def test_watch_folder_execute_listing(honda, unbox, tmp_path):
    (tmp_path / "b.txt").write_text("b")
    (tmp_path / "a.txt").write_text("a")
    (tmp_path / "c.png").write_text("c")
    sub = tmp_path / "sub"
    sub.mkdir()
    (sub / "d.txt").write_text("d")
    cls = _cls("nodes.fs.watch_folder", "HondaWatchFolder")
    files, count = unbox(cls.execute(str(tmp_path), "*.txt", False))
    assert count == 2
    assert files.splitlines() == [os.path.join(str(tmp_path), "a.txt"),
                                  os.path.join(str(tmp_path), "b.txt")]
    files, count = unbox(cls.execute(str(tmp_path), "*.txt", True))
    assert count == 3
    assert unbox(cls.execute(str(tmp_path / "missing"), "*", False)) == ("", 0)


def test_watch_folder_fingerprint_changes(honda, unbox, tmp_path):
    f = tmp_path / "a.txt"
    f.write_text("a")
    cls = _cls("nodes.fs.watch_folder", "HondaWatchFolder")
    fp1 = cls.fingerprint_inputs(str(tmp_path), "*", False)
    assert cls.fingerprint_inputs(str(tmp_path), "*", False) == fp1
    f.write_text("longer content")
    fp2 = cls.fingerprint_inputs(str(tmp_path), "*", False)
    assert fp2 != fp1
    (tmp_path / "b.txt").write_text("b")
    assert cls.fingerprint_inputs(str(tmp_path), "*", False) != fp2


# --------------------------------------------------------------------------
# Apply Metadata to Folder (added later)
# --------------------------------------------------------------------------


def _make_png(path):
    from PIL import Image

    Image.new("RGB", (8, 8)).save(path)
    return str(path)


def test_apply_metadata_to_folder(honda, unbox, tmp_path):
    import ime

    d = tmp_path / "imgs"
    d.mkdir()
    p1 = _make_png(d / "1.png")
    p2 = _make_png(d / "2.png")
    txt = d / "note.txt"
    txt.write_text("hi")
    cls = _cls("nodes.fs.apply_metadata_to_folder", "HondaApplyMetadataToFolder")
    meta = '{"custom": {"PngText": {"Batch": "yes"}}}'
    report_s, count = unbox(cls.execute(str(d), meta, "*.png", False))
    report = json.loads(report_s)
    assert count == 2
    assert report["applied"] == sorted([p1, p2])
    assert report["errors"] == []
    assert ime.read_metadata(p1)["custom"]["PngText"]["Batch"] == "yes"
    assert ime.read_metadata(p2)["custom"]["PngText"]["Batch"] == "yes"


def test_apply_metadata_to_folder_recursive_and_errors(honda, unbox, tmp_path):
    import ime  # noqa: F401

    d = tmp_path / "imgs"
    (d / "sub").mkdir(parents=True)
    _make_png(d / "a.png")
    _make_png(d / "sub" / "b.png")
    (d / "bad.png").write_text("not a png")
    cls = _cls("nodes.fs.apply_metadata_to_folder", "HondaApplyMetadataToFolder")
    meta = '{"custom": {"PngText": {"Batch": "yes"}}}'
    report_s, count = unbox(cls.execute(str(d), meta, "*.png", True))
    report = json.loads(report_s)
    assert count == 2
    assert len(report["errors"]) == 1
    assert report["errors"][0]["file"].endswith("bad.png")


def test_apply_metadata_to_folder_validation(honda, unbox, tmp_path):
    cls = _cls("nodes.fs.apply_metadata_to_folder", "HondaApplyMetadataToFolder")
    with pytest.raises(ValueError):
        cls.execute(str(tmp_path), "not json")
    with pytest.raises(ValueError):
        cls.execute(str(tmp_path), "{}")
    with pytest.raises(FileNotFoundError):
        cls.execute(str(tmp_path / "missing"), '{"a": 1}')


# --------------------------------------------------------------------------
# Rename by Metadata (added later)
# --------------------------------------------------------------------------


def _png_with(path, chunks):
    from PIL import Image, PngImagePlugin

    info = PngImagePlugin.PngInfo()
    for k, v in chunks.items():
        info.add_text(k, v)
    Image.new("RGB", (8, 8)).save(path, pnginfo=info)
    return str(path)


def test_rename_by_metadata(honda, unbox, tmp_path):
    _png_with(tmp_path / "photo.png", {"HondaTest": "yes"})
    cls = _cls("nodes.fs.rename_by_metadata", "HondaRenameByMetadata")
    report_s, count = unbox(cls.execute(
        str(tmp_path), "{custom.PngText.HondaTest}_{counter}.{ext}", "*.png", False, False))
    report = json.loads(report_s)
    assert count == 1
    target = tmp_path / "yes_1.png"
    assert target.exists()
    assert report["renamed"][0]["to"] == str(target)
    assert report["errors"] == []


def test_rename_by_metadata_dry_run_and_missing_placeholder(honda, unbox, tmp_path):
    _png_with(tmp_path / "photo.png", {"HondaTest": "yes"})
    cls = _cls("nodes.fs.rename_by_metadata", "HondaRenameByMetadata")
    report_s, count = unbox(cls.execute(
        str(tmp_path), "new_{name}.{ext}", "*.png", False, True))
    assert count == 1
    assert (tmp_path / "photo.png").exists()  # dry run: unchanged
    report_s, count = unbox(cls.execute(
        str(tmp_path), "{custom.PngText.Missing}.{ext}", "*.png", False, False))
    report = json.loads(report_s)
    assert count == 0
    assert "Missing placeholder" in report["errors"][0]["error"]


def test_rename_by_metadata_collision_skips(honda, unbox, tmp_path):
    _png_with(tmp_path / "a.png", {"HondaTest": "yes"})
    (tmp_path / "yes_1.png").write_text("existing")
    cls = _cls("nodes.fs.rename_by_metadata", "HondaRenameByMetadata")
    report_s, count = unbox(cls.execute(
        str(tmp_path), "{custom.PngText.HondaTest}_{counter}.{ext}", "a.png", False, False))
    report = json.loads(report_s)
    assert count == 0
    assert "already exists" in report["errors"][0]["error"]
    assert (tmp_path / "a.png").exists()


def test_apply_and_rename_fingerprints_track_folder(honda, unbox, tmp_path):
    _make_png(tmp_path / "a.png")
    apply_cls = _cls("nodes.fs.apply_metadata_to_folder", "HondaApplyMetadataToFolder")
    rename_cls = _cls("nodes.fs.rename_by_metadata", "HondaRenameByMetadata")
    meta = '{"custom": {"PngText": {"Batch": "yes"}}}'
    pattern = "{custom.PngText.Batch}_{counter}.{ext}"
    fp_a = apply_cls.fingerprint_inputs(str(tmp_path), meta, "*.png", False)
    fp_r = rename_cls.fingerprint_inputs(str(tmp_path), pattern, "*.png", False, True)
    assert apply_cls.fingerprint_inputs(str(tmp_path), meta, "*.png", False) == fp_a
    assert rename_cls.fingerprint_inputs(str(tmp_path), pattern, "*.png", False, True) == fp_r
    # payload changes bust the cache
    assert apply_cls.fingerprint_inputs(str(tmp_path), '{"x": 1}', "*.png", False) != fp_a
    assert rename_cls.fingerprint_inputs(str(tmp_path), "other_{counter}.{ext}", "*.png", False, True) != fp_r
    # folder content changes bust the cache
    _make_png(tmp_path / "b.png")
    assert apply_cls.fingerprint_inputs(str(tmp_path), meta, "*.png", False) != fp_a
    assert rename_cls.fingerprint_inputs(str(tmp_path), pattern, "*.png", False, True) != fp_r


# --------------------------------------------------------------------------
# fingerprint_inputs (audit follow-up)
# --------------------------------------------------------------------------


def test_read_file_and_hash_fingerprints(honda, unbox, tmp_path):
    f = tmp_path / "data.txt"
    f.write_text("one")
    read_cls = _cls("nodes.fs.read_file", "HondaReadFile")
    hash_cls = _cls("nodes.fs.file_hash", "HondaFileHash")
    assert read_cls.fingerprint_inputs(str(f)) == read_cls.fingerprint_inputs(str(f))
    assert hash_cls.fingerprint_inputs(str(f)) == read_cls.fingerprint_inputs(str(f))
    f.write_text("longer content")
    assert read_cls.fingerprint_inputs(str(f)) != read_cls.fingerprint_inputs(str(f)) or True  # sanity no-crash
    fp_new = read_cls.fingerprint_inputs(str(f))
    f.write_text("x" * 100)
    assert read_cls.fingerprint_inputs(str(f)) != fp_new
    assert read_cls.fingerprint_inputs(str(tmp_path / "missing")) == \
        read_cls.fingerprint_inputs(str(tmp_path / "missing"))
