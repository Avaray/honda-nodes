"""Unit tests for nodes/tools/lora_loader_keywords.py (lookup monkeypatched)."""

from conftest import mod

llk = mod("nodes.tools.lora_loader_keywords")


def test_normalize_joins_and_cleans():
    assert llk.normalize_keywords(["decarloxl, retro colors, 60s,", "HDA_Lingerie"]) == "decarloxl retro colors 60s HDA_Lingerie"


def test_normalize_keeps_underscore_and_hyphen():
    # Both are part of real trigger words; replacing them would break them.
    assert llk.normalize_keywords(["moss_real", "score_9", "moto-retcom"]) == "moss_real score_9 moto-retcom"


def test_normalize_newlines_and_special_chars():
    raw = ["line one\nline\ttwo", "(bracketed) 'quoted' \"dq\"", "a/b\\c|d:e;f.g!h?i"]
    assert llk.normalize_keywords(raw) == "line one line two bracketed quoted dq a b c d e f g h i"


def test_normalize_collapses_spaces_and_trims():
    assert llk.normalize_keywords(["  lots   of    space  ", "", "  "]) == "lots of space"
    assert llk.normalize_keywords([]) == ""
    assert llk.normalize_keywords(None) == ""


def test_normalize_single_line():
    result = llk.normalize_keywords(["first\nsecond", "third\rfourth"])
    assert "\n" not in result and "\r" not in result


def test_keywords_for_lora_normalizes_lookup_result(monkeypatch):
    monkeypatch.setattr(llk, "lookup", lambda name: {"entry": {"keywords": ["AltGirl,", "style\nx"]}})
    assert llk.keywords_for_lora("alt.safetensors") == "AltGirl style x"


def test_keywords_for_lora_empty_on_lookup_failure(monkeypatch):
    def boom(name):
        raise RuntimeError("offline")

    monkeypatch.setattr(llk, "lookup", boom)
    assert llk.keywords_for_lora("alt.safetensors") == ""


def test_execute_zero_strength_skips_loading_but_fetches(monkeypatch):
    monkeypatch.setattr(llk, "lookup", lambda name: {"entry": {"keywords": ["moss_real"]}})
    model, clip = object(), object()
    out = llk.HondaLoraLoaderKeywords.execute(model, clip, "moss.safetensors", 0.0, 0.0, True)
    assert out.args[0] is model and out.args[1] is clip and out.args[2] == "moss_real"


def test_execute_fetch_disabled_never_looks_up(monkeypatch):
    def boom(name):
        raise AssertionError("lookup must not run when Fetch Keywords is off")

    monkeypatch.setattr(llk, "lookup", boom)
    out = llk.HondaLoraLoaderKeywords.execute(object(), None, "moss.safetensors", 0.0, 1.0, False)
    assert out.args[1] is None and out.args[2] == ""
