"""Unit tests for nodes/tools/model_keywords_finder.py (network monkeypatched)."""

import json

from conftest import mod

mkf = mod("nodes.tools.model_keywords_finder")

API_DATA = {
    "id": 222,
    "modelId": 111,
    "baseModel": "SDXL 1.0",
    "trainedWords": ["stylo-mono", "pictogram"],
    "licensingFee": 0,
    "model": {"name": "Mono Pictogram", "type": "LORA"},
    "files": [{"downloadUrl": "https://civitai.com/api/download/models/222",
               "hashes": {"SHA256": "ABC123"}}],
    "images": [
        {"id": 1, "url": "https://image.civitai.com/a.jpeg", "nsfwLevel": 1,
         "meta": {"prompt": "a knight", "negativePrompt": "blurry"}},
        {"id": 2, "url": "https://evil.example.com/b.jpeg", "nsfwLevel": 1,
         "meta": {"prompt": "spam"}},
        {"id": 3, "url": "https://image.civitai.com/c.jpeg", "nsfwLevel": 8,
         "meta": {"prompt": "nsfw thing"}},
        {"id": 4, "url": "https://image.civitai.com/d.jpeg", "nsfwLevel": 1, "meta": {}},
    ],
}


def test_build_entry():
    entry = mkf.build_entry("abc123", API_DATA)
    assert entry["keywords"] == ["stylo-mono", "pictogram"]
    assert entry["model_name"] == "Mono Pictogram"
    assert entry["model_url"] == "https://civitai.com/models/111?modelVersionId=222"
    assert entry["download_url"].endswith("/222")
    assert entry["not_found"] is False


def test_visible_images_filters():
    entry = mkf.build_entry("abc123", API_DATA)
    images = mkf.visible_images(entry)
    assert [i["id"] for i in images] == [1]  # foreign host, NSFW and prompt-less dropped
    images = mkf.visible_images(entry, show_nsfw=True)
    assert [i["id"] for i in images] == [1, 3]


def test_parse_batch_response():
    raw = [{"files": [{"hashes": {"SHA256": "ABC"}}]}, {"files": []}, "junk"]
    assert list(mkf.parse_batch_response(raw)) == ["abc"]
    assert mkf.parse_batch_response({"x": raw[0]}) == {"abc": raw[0]}


def test_fetch_single_not_found_and_error(monkeypatch):
    monkeypatch.setattr(mkf, "_http_json", lambda url, payload=None, timeout=15: (404, None))
    assert mkf.fetch_single("abc")["not_found"] is True
    monkeypatch.setattr(mkf, "_http_json", lambda url, payload=None, timeout=15: (500, None))
    try:
        mkf.fetch_single("abc")
        raise AssertionError("expected RuntimeError")
    except RuntimeError:
        pass


def test_lookup_caches_entry(tmp_path, monkeypatch):
    lora = tmp_path / "test.safetensors"
    lora.write_bytes(b"fake lora")
    monkeypatch.setattr(mkf, "cache_dir", lambda: str(tmp_path / "cache"))
    (tmp_path / "cache").mkdir()
    monkeypatch.setattr(mkf, "resolve_lora_path", lambda name: str(lora))
    calls = []
    monkeypatch.setattr(mkf, "fetch_single", lambda h: calls.append(h) or mkf.build_entry(h, API_DATA))
    first = mkf.lookup("test.safetensors")
    second = mkf.lookup("test.safetensors")
    assert first["cached"] is False and second["cached"] is True
    assert len(calls) == 1
    assert second["entry"]["keywords"] == ["stylo-mono", "pictogram"]
    assert [i["id"] for i in second["images"]] == [1]


def test_execute_manual_returns_panel_state():
    state = {"file": "a.safetensors", "keywords": "kw1, kw2", "positive": "pos",
             "negative": "neg", "model_name": "M", "base_model": "SDXL",
             "model_url": "https://civitai.com/models/1", "sha256": "abc"}
    out = mkf.HondaModelKeywordsFinder.execute("a.safetensors", mkf.RUN_MANUAL, json.dumps(state))
    assert out.args == ("kw1, kw2", "pos", "neg", "M", "SDXL", "https://civitai.com/models/1", "abc")
    # Stale state for another file must not leak into the outputs.
    out = mkf.HondaModelKeywordsFinder.execute("other.safetensors", mkf.RUN_MANUAL, json.dumps(state))
    assert out.args == ("", "", "", "", "", "", "")


def test_execute_on_execute_looks_up(monkeypatch):
    entry = mkf.build_entry("abc123", API_DATA)
    monkeypatch.setattr(mkf, "lookup", lambda name: {"hash": "abc123", "entry": entry,
                                                     "images": mkf.visible_images(entry)})
    out = mkf.HondaModelKeywordsFinder.execute("a.safetensors", mkf.RUN_ON_EXECUTE, "{}")
    assert out.args[0] == "stylo-mono, pictogram"
    assert out.args[1] == "a knight"
    assert out.args[6] == "abc123"
