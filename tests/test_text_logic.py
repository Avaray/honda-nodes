"""Unit tests for text/logic.py and the text node execute() methods."""


from conftest import mod

logic = mod("nodes.text.logic")


# --------------------------------------------------------------------------
# pure logic: concatenate_texts / apply_case
# --------------------------------------------------------------------------


def test_apply_case_modes():
    assert logic.apply_case("aBc", logic.CASE_KEEP) == "aBc"
    assert logic.apply_case("aBc", logic.CASE_UPPER) == "ABC"
    assert logic.apply_case("aBc", logic.CASE_LOWER) == "abc"
    assert logic.apply_case("hello world", logic.CASE_CAPITALIZE) == "Hello World"


def test_concatenate_basic_join():
    assert logic.concatenate_texts(["a", "b"], "_", logic.CASE_KEEP) == "a_b"


def test_concatenate_prefix_suffix_get_separator():
    out = logic.concatenate_texts(
        ["a", "b"], "_", logic.CASE_KEEP, global_prefix="P", global_suffix="S"
    )
    assert out == "P_a_b_S"


def test_concatenate_none_channels_always_skipped():
    assert logic.concatenate_texts([None, "a", None], "-", logic.CASE_KEEP) == "a"
    assert logic.concatenate_texts([None], "-", logic.CASE_KEEP, skip_empty=False) == ""


def test_concatenate_skip_empty():
    assert logic.concatenate_texts(["a", "", "b"], "-", logic.CASE_KEEP, skip_empty=True) == "a-b"
    # skip_empty=False keeps the empty segment (and its separator)
    assert logic.concatenate_texts(["a", "", "b"], "-", logic.CASE_KEEP, skip_empty=False) == "a--b"


def test_concatenate_replace_whitespaces_default():
    assert logic.concatenate_texts(["a b", "c  d"], "_", logic.CASE_KEEP) == "a_b_c_d"


def test_concatenate_trim_and_keep_single_space():
    out = logic.concatenate_texts(
        ["  a  b "], "_", logic.CASE_KEEP,
        trim_whitespaces=True, replace_whitespaces_with=" ",
    )
    assert out == "a b"


def test_concatenate_empty_input():
    assert logic.concatenate_texts([], "_", logic.CASE_KEEP) == ""


# --------------------------------------------------------------------------
# Honda_TextConcatenate.execute (Autogrow dict input)
# --------------------------------------------------------------------------


def test_text_concatenate_execute(honda, unbox):
    cls = mod("nodes.text.text_concatenate").HondaTextConcatenate
    out = cls.execute(
        case_mode=logic.CASE_UPPER,
        separator="-",
        replace_whitespaces_with="_",
        global_prefix="",
        global_suffix="",
        skip_empty=True,
        trim_whitespaces=True,
        texts={"Text Input 01": "hello world", "Text Input 02": None, "Text Input 03": ""},
    )
    assert unbox(out) == ("HELLO_WORLD",)


# --------------------------------------------------------------------------
# simple text nodes
# --------------------------------------------------------------------------


def test_text_passthrough(honda, unbox):
    cls = mod("nodes.text.text").HondaText
    assert unbox(cls.execute("abc")) == ("abc",)
    assert unbox(cls.execute("")) == ("",)
    assert unbox(cls.execute(None)) == ("",)


def test_text_switch(honda, unbox):
    cls = mod("nodes.text.text_switch").HondaTextSwitch
    assert unbox(cls.execute(True, "A", "B")) == ("A",)
    assert unbox(cls.execute(False, "A", "B")) == ("B",)


def test_text_preview_passthrough_and_ui(honda, unbox):
    cls = mod("nodes.text.text_preview").HondaTextPreview
    out = cls.execute("hello")
    assert unbox(out) == ("hello",)
    assert out.ui == {"text": ("hello",)}


# --------------------------------------------------------------------------
# Honda_TextCaseSwitch
# --------------------------------------------------------------------------

CASES = "photo | realistic\nanime | cel shading\nbroken line without separator"


def test_case_switch_exact(honda, unbox):
    cls = mod("nodes.text.text_case_switch").HondaTextCaseSwitch
    out = cls.execute("anime", CASES, "default", "|", True, False)
    assert unbox(out) == ("cel shading", True)


def test_case_switch_fallback_default(honda, unbox):
    cls = mod("nodes.text.text_case_switch").HondaTextCaseSwitch
    out = cls.execute("unknown", CASES, "default", "|", True, False)
    assert unbox(out) == ("default", False)


def test_case_switch_substring_and_case(honda, unbox):
    cls = mod("nodes.text.text_case_switch").HondaTextCaseSwitch
    out = cls.execute("I love PHOTOgraphy", CASES, "d", "|", True, True)
    assert unbox(out) == ("realistic", True)
    out = cls.execute("PHOTO", CASES, "d", "|", False, False)
    assert unbox(out) == ("d", False)


def test_case_switch_custom_separator(honda, unbox):
    cls = mod("nodes.text.text_case_switch").HondaTextCaseSwitch
    out = cls.execute("x", "x :: out", "d", "::", True, False)
    assert unbox(out) == ("out", True)


# --------------------------------------------------------------------------
# Honda_TextMatch
# --------------------------------------------------------------------------


def test_text_match_literal(honda, unbox):
    cls = mod("nodes.text.text_match").HondaTextMatch
    assert unbox(cls.execute("hello world", "world", False, False, False)) == (True, "world")
    assert unbox(cls.execute("hello", "xyz", False, False, False)) == (False, "")


def test_text_match_full_and_case(honda, unbox):
    cls = mod("nodes.text.text_match").HondaTextMatch
    assert unbox(cls.execute("Hello", "hello", False, True, True)) == (True, "Hello")
    assert unbox(cls.execute("say Hello", "hello", False, True, False)) == (True, "Hello")


def test_text_match_regex(honda, unbox):
    cls = mod("nodes.text.text_match").HondaTextMatch
    assert unbox(cls.execute("abc123", r"\d+", True, False, False)) == (True, "123")
    assert unbox(cls.execute("abc123", r"\d+", True, False, True)) == (False, "")


def test_text_match_invalid_regex_is_false(honda, unbox):
    cls = mod("nodes.text.text_match").HondaTextMatch
    assert unbox(cls.execute("abc", "(", True, False, False)) == (False, "")


def test_text_match_empty_pattern(honda, unbox):
    cls = mod("nodes.text.text_match").HondaTextMatch
    assert unbox(cls.execute("abc", "", False, False, False)) == (False, "")


# --------------------------------------------------------------------------
# Honda_TextReplace
# --------------------------------------------------------------------------


def test_text_replace_literal(honda, unbox):
    cls = mod("nodes.text.text_replace").HondaTextReplace
    assert unbox(cls.execute("a-a-a", "-", "+", False, False, True)) == ("a+a+a",)
    assert unbox(cls.execute("a-a-a", "-", "+", False, False, False)) == ("a+a-a",)


def test_text_replace_regex_backreference(honda, unbox):
    cls = mod("nodes.text.text_replace").HondaTextReplace
    out = cls.execute("user@host", r"(\w+)@(\w+)", r"\2/\1", True, False, True)
    assert unbox(out) == ("host/user",)


def test_text_replace_ignore_case_literal_backslash_is_literal(honda, unbox):
    cls = mod("nodes.text.text_replace").HondaTextReplace
    out = cls.execute("A a", "a", r"\1", False, True, True)
    assert unbox(out) == (r"\1 \1",)


def test_text_replace_invalid_regex_returns_original(honda, unbox):
    cls = mod("nodes.text.text_replace").HondaTextReplace
    assert unbox(cls.execute("abc", "(", "x", True, False, True)) == ("abc",)


def test_text_replace_empty_find_is_noop(honda, unbox):
    cls = mod("nodes.text.text_replace").HondaTextReplace
    assert unbox(cls.execute("abc", "", "x", False, False, True)) == ("abc",)


# --------------------------------------------------------------------------
# Honda_TextSplit
# --------------------------------------------------------------------------


def _split(unbox, text, split_by, output_type, custom="", skip_empty=True, trim=True):
    cls = mod("nodes.text.text_split").HondaTextSplit
    out = cls.execute(text, split_by, custom, output_type, skip_empty, trim)
    return unbox(out)[0]


def test_text_split_array_output_is_list(honda, unbox):
    ts = mod("nodes.text.text_split")
    assert _split(unbox, "a,b,c", ts.SPLIT_COMMA, output_type=ts.OUT_ARRAY) == ["a", "b", "c"]


def test_text_split_csv_and_newline_and_json(honda, unbox):
    ts = mod("nodes.text.text_split")
    assert _split(unbox, "a,b", ts.SPLIT_COMMA, output_type=ts.OUT_CSV) == ["a, b"]
    assert _split(unbox, "a,b", ts.SPLIT_COMMA, output_type=ts.OUT_NEWLINE) == ["a\nb"]
    assert _split(unbox, "a,b", ts.SPLIT_COMMA, output_type=ts.OUT_JSON) == ['["a", "b"]']


def test_text_split_custom_and_regex(honda, unbox):
    ts = mod("nodes.text.text_split")
    assert _split(unbox, "a::b::c", ts.SPLIT_CUSTOM, ts.OUT_NEWLINE, custom="::") == ["a\nb\nc"]
    assert _split(unbox, "a1b2c", ts.SPLIT_REGEX, ts.OUT_NEWLINE, custom=r"\d") == ["a\nb\nc"]


def test_text_split_empty_splitter_and_invalid_regex(honda, unbox):
    ts = mod("nodes.text.text_split")
    assert _split(unbox, "abc", ts.SPLIT_CUSTOM, ts.OUT_ARRAY, custom="") == ["abc"]
    assert _split(unbox, "abc", ts.SPLIT_REGEX, ts.OUT_ARRAY, custom="(") == ["abc"]


def test_text_split_skip_empty_and_trim(honda, unbox):
    ts = mod("nodes.text.text_split")
    assert _split(unbox, " a , ,b ", ts.SPLIT_COMMA, output_type=ts.OUT_ARRAY) == ["a", "b"]
    got = _split(unbox, " a , ,b ", ts.SPLIT_COMMA, output_type=ts.OUT_ARRAY,
                 skip_empty=False, trim=False)
    assert got == [" a ", " ", "b "]


# --------------------------------------------------------------------------
# Honda_TextMatch fuzzy mode (rapidfuzz)
# --------------------------------------------------------------------------


def test_text_match_fuzzy_partial(honda, unbox):
    cls = mod("nodes.text.text_match").HondaTextMatch
    # "helo" vs best window "hello": ratio ~89 >= 80
    out = cls.execute("hello world", "helo", False, False, False, True, 80)
    assert unbox(out) == (True, "hello world")
    # threshold 100 requires perfection
    out = cls.execute("hello world", "helo", False, False, False, True, 100)
    assert unbox(out) == (False, "")


def test_text_match_fuzzy_full_and_case(honda, unbox):
    cls = mod("nodes.text.text_match").HondaTextMatch
    assert unbox(cls.execute("hello", "helo", False, False, True, True, 80)) == (True, "hello")
    assert unbox(cls.execute("HELLO", "helo", False, True, True, True, 80)) == (True, "HELLO")
    assert unbox(cls.execute("hello", "xyz", False, False, True, True, 80)) == (False, "")


def test_concatenate_replace_string_is_literal():
    # backslash sequences in the replacement must not be read as group refs
    out = logic.concatenate_texts(["a b"], "_", logic.CASE_KEEP, replace_whitespaces_with=r"\\1")
    assert out == r"a\\1b"


def test_text_split_array_output_is_declared_as_list():
    # Regression: without is_output_list=True, ComfyUI handed downstream
    # nodes the whole list instead of mapping over its items, breaking
    # e.g. CLIP Text Encode ('list' object has no attribute 'startswith').
    split = mod("nodes.text.text_split")
    schema = split.HondaTextSplit.define_schema()
    assert schema.outputs[0].kwargs.get("is_output_list") is True
    out = split.HondaTextSplit.execute("a\nb\nc", split.SPLIT_NEWLINE, "", split.OUT_ARRAY, True, True)
    assert out.args[0] == ["a", "b", "c"]
    # Single-string formats stay single executions via a one-item list.
    out = split.HondaTextSplit.execute("a\nb", split.SPLIT_NEWLINE, "", split.OUT_CSV, True, True)
    assert out.args[0] == ["a, b"]
