"""Unit tests for nodes/fs/*.

Several tests are characterization tests pinning the pack's lenient
error philosophy (empty/missing paths silently no-op in mutating nodes),
so behavior changes are deliberate and visible in review.
"""

import hashlib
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
