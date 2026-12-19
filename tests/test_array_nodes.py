"""Unit tests for the array node execute() methods.

Arrays are newline-separated strings throughout the pack. Several tests are
characterization tests: they pin current behavior (e.g. empty-string arrays
splitting to one empty item) so accidental changes surface in review.
"""

import pytest

from conftest import mod


def test_array_from_text(honda, unbox):
    cls = mod("nodes.array.array_from_text").HondaArrayFromText
    assert unbox(cls.execute("a, b,c", ",", True, True)) == ("a\nb\nc", 3)
    assert unbox(cls.execute("a,,b", ",", True, True)) == ("a\nb", 2)
    assert unbox(cls.execute("a--b--c", "--", True, True)) == ("a\nb\nc", 3)


def test_array_from_text_empty(honda, unbox):
    cls = mod("nodes.array.array_from_text").HondaArrayFromText
    # characterization: "" splits to [""] which remove_empty drops
    assert unbox(cls.execute("", ",", True, True)) == ("", 0)
    assert unbox(cls.execute("", ",", True, False)) == ("", 1)


def test_array_to_text(honda, unbox):
    cls = mod("nodes.array.array_to_text").HondaArrayToText
    assert unbox(cls.execute("a\nb\nc", "; ", True, True)) == ("a; b; c", 3)
    assert unbox(cls.execute("a\n\nb", ";", True, True)) == ("a;b", 2)
    # separator=None falls back to ", "
    assert unbox(cls.execute("a\nb", None, True, True)) == ("a, b", 2)


def test_array_filter(honda, unbox):
    cls = mod("nodes.array.array_filter").HondaArrayFilter
    out = cls.execute(" a \n\nb\na\nc.txt", remove_empty=True, remove_duplicates=True,
                      pattern="", invert_pattern=False, trim_items=True)
    assert unbox(out) == ("a\nb\nc.txt", 3)
    out = cls.execute("a.txt\nb.png\nc.txt", remove_empty=False, remove_duplicates=False,
                      pattern="*.txt", invert_pattern=False, trim_items=True)
    assert unbox(out) == ("a.txt\nc.txt", 2)
    out = cls.execute("a.txt\nb.png", remove_empty=False, remove_duplicates=False,
                      pattern="*.txt", invert_pattern=True, trim_items=True)
    assert unbox(out) == ("b.png", 1)


def test_array_includes(honda, unbox):
    cls = mod("nodes.array.array_includes").HondaArrayIncludes
    assert unbox(cls.execute("a\nB\nc", "B", True, True)) == (True,)
    assert unbox(cls.execute("a\nB\nc", "b", True, True)) == (False,)
    assert unbox(cls.execute("a\nB\nc", "b", False, True)) == (True,)
    # trim_items also trims the searched value (audit cleanup)
    assert unbox(cls.execute("a\nb", " b", True, True)) == (True,)
    assert unbox(cls.execute("a\nb", " b", True, False)) == (False,)


def test_array_is_empty_and_length(honda, unbox):
    is_empty = mod("nodes.array.array_is_empty").HondaArrayIsEmpty
    length = mod("nodes.array.array_length").HondaArrayLength
    assert unbox(is_empty.execute("")) == (True, 0)
    assert unbox(is_empty.execute("\n \n")) == (True, 0)
    assert unbox(is_empty.execute("a\n\nb")) == (False, 2)
    assert unbox(length.execute("a\n\nb", False)) == (2,)
    # characterization: count_empty=True counts the single "" of an empty string
    assert unbox(length.execute("", True)) == (1,)
    assert unbox(length.execute("", False)) == (0,)


def test_array_slice(honda, unbox):
    cls = mod("nodes.array.array_slice").HondaArraySlice
    arr = "a\nb\nc\nd"
    assert unbox(cls.execute(arr, 1, 3, 1, True)) == ("b\nc", 2)
    assert unbox(cls.execute(arr, -2, -1, 1, True)) == ("c\nd", 2)
    # documented: end == -1 means "to the end"
    assert unbox(cls.execute(arr, 2, -1, 1, True)) == ("c\nd", 2)
    assert unbox(cls.execute(arr, 0, -1, 2, True)) == ("a\nc", 2)


def test_array_slice_step_zero_raises(honda, unbox):
    cls = mod("nodes.array.array_slice").HondaArraySlice
    with pytest.raises(ValueError):
        cls.execute("a\nb", 0, -1, 0, True)


def test_array_get_item(honda, unbox):
    cls = mod("nodes.array.array_get_item").HondaArrayGetItem
    assert unbox(cls.execute("a\nb\nc", 0, True)) == ("a", 3)
    assert unbox(cls.execute("a\nb\nc", -1, True)) == ("c", 3)
    with pytest.raises(RuntimeError):
        cls.execute("a\nb", 2, True)
    with pytest.raises(RuntimeError):
        cls.execute("a\nb", -3, True)


def test_array_for_each(honda, unbox):
    cls = mod("nodes.array.array_for_each").HondaArrayForEach
    assert unbox(cls.execute("a\nb\nc", 2, True)) == ("c", 3, True)
    assert unbox(cls.execute("a\nb\nc", 0, True)) == ("a", 3, False)
    with pytest.raises(RuntimeError):
        cls.execute("a\nb", 2, True)
    with pytest.raises(RuntimeError):
        cls.execute("a\nb", -1, True)


def test_array_for_each_empty_line_characterization(honda, unbox):
    # index 1 of "a\n\nb" is the empty line (arrays keep empty items here)
    cls = mod("nodes.array.array_for_each").HondaArrayForEach
    assert unbox(cls.execute("a\n\nb", 1, True)) == ("", 3, False)


# --------------------------------------------------------------------------
# Array Sort (added later)
# --------------------------------------------------------------------------


def test_array_sort_modes(honda, unbox):
    cls = mod("nodes.array.array_sort").HondaArraySort
    assert unbox(cls.execute("banana\nApple\ncherry", "Alphabetical", True)) == ("Apple\nbanana\ncherry", 3)
    assert unbox(cls.execute("banana\nApple\ncherry", "Reverse Alphabetical", True)) == ("cherry\nbanana\nApple", 3)
    assert unbox(cls.execute("10\n2\n30\nx", "Numeric Ascending", True)) == ("2\n10\n30\nx", 4)
    assert unbox(cls.execute("10\n2\n30\nx", "Numeric Descending", True)) == ("x\n30\n10\n2", 4)
    assert unbox(cls.execute("item10\nitem2\nitem1", "Natural", True)) == ("item1\nitem2\nitem10", 3)


def test_array_sort_empty_and_trim(honda, unbox):
    cls = mod("nodes.array.array_sort").HondaArraySort
    # characterization: "" splits to one empty item
    assert unbox(cls.execute("", "Alphabetical", True)) == ("", 1)
    assert unbox(cls.execute(" b \na", "Alphabetical", True)) == ("a\nb", 2)


def test_array_includes_fuzzy(honda, unbox):
    cls = mod("nodes.array.array_includes").HondaArrayIncludes
    arr = "photo_001.png\nother.jpg"
    assert unbox(cls.execute(arr, "photo_002.png", True, True, True, 80)) == (True,)
    assert unbox(cls.execute(arr, "completely-different", True, True, True, 80)) == (False,)
    assert unbox(cls.execute(arr, "PHOTO_002.PNG", False, True, True, 80)) == (True,)
    # exact mode still applies when fuzzy is off
    assert unbox(cls.execute(arr, "photo_002.png", True, True, False, 80)) == (False,)
