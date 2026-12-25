"""Unit tests for nodes/json/* (requires the ``jq`` Python bindings)."""

import json

import pytest
from conftest import mod

utils = mod("nodes.json.utils")
DATA = '{"user":{"name":"Avaray","tags":["a","b"]},"active":true}'


# --------------------------------------------------------------------------
# nodes/json/utils.py
# --------------------------------------------------------------------------


def test_run_jq_returns_all_outputs():
    assert utils.run_jq(".user.tags[]", DATA) == ["a", "b"]
    assert utils.run_jq(".", DATA) == [json.loads(DATA)]


def test_run_jq_with_args():
    out = utils.run_jq(".user.name = $n", DATA, args={"n": "Zed"})
    assert out[0]["user"]["name"] == "Zed"


def test_run_jq_value_first_result():
    assert utils.run_jq_value(".a * .b", {"a": {"x": 1}, "b": {"y": 2}}) == {"x": 1, "y": 2}
    assert utils.run_jq_value("empty", {}) is None
    with pytest.raises(ValueError):
        utils.run_jq_value(".missing[]", {})


def test_run_jq_invalid_filter_raises():
    with pytest.raises(ValueError):
        utils.run_jq("{{{", "{}")


def test_format_jq_results_raw_and_json():
    assert utils.format_jq_results(["a", "b"], raw=True) == "a\nb"
    assert utils.format_jq_results(["a"], raw=False) == '"a"'
    assert utils.format_jq_results([{"x": 1}], raw=False) == '{\n  "x": 1\n}'


# --------------------------------------------------------------------------
# JSON Get Value
# --------------------------------------------------------------------------


def test_json_get_value_raw(honda, unbox):
    cls = mod("nodes.json.json_get_value").HondaJSONGetValue
    out = cls.execute(DATA, ".user.name", True)
    assert unbox(out) == ("Avaray",)
    assert out.ui == {"text": ("Avaray",)}


def test_json_get_value_not_raw_is_json_encoded(honda, unbox):
    cls = mod("nodes.json.json_get_value").HondaJSONGetValue
    assert unbox(cls.execute(DATA, ".user.name", False)) == ('"Avaray"',)


def test_json_get_value_auto_dot_and_empty(honda, unbox):
    cls = mod("nodes.json.json_get_value").HondaJSONGetValue
    assert unbox(cls.execute(DATA, "user.name", True)) == ("Avaray",)
    out = cls.execute("", ".", True)
    assert unbox(out) == ("",)
    assert out.ui == {"text": ("",)}


def test_json_get_value_invalid_filter_raises(honda, unbox):
    cls = mod("nodes.json.json_get_value").HondaJSONGetValue
    with pytest.raises(RuntimeError):
        cls.execute(DATA, "{{{", True)


# --------------------------------------------------------------------------
# JSON Validate / Preview
# --------------------------------------------------------------------------


def test_json_validate(honda, unbox):
    cls = mod("nodes.json.json_validate").HondaJSONValidate
    assert unbox(cls.execute('{"a":1}')) == (True,)
    assert unbox(cls.execute("not json")) == (False,)
    assert unbox(cls.execute("")) == (False,)


def test_json_preview_passthrough_and_ui(honda, unbox):
    cls = mod("nodes.json.json_preview").HondaJSONPreview
    out = cls.execute(DATA)
    assert unbox(out) == (DATA,)
    assert out.ui == {"json_tree": (DATA,)}


# --------------------------------------------------------------------------
# JSON Set Key / Delete Key / Merge
# --------------------------------------------------------------------------


def test_json_set_key_string_value(honda, unbox):
    cls = mod("nodes.json.json_set_key").HondaJSONSetKey
    result = json.loads(unbox(cls.execute(DATA, ".user.role", "admin", False))[0])
    assert result["user"]["role"] == "admin"
    assert result["user"]["name"] == "Avaray"


def test_json_set_key_auto_dot(honda, unbox):
    cls = mod("nodes.json.json_set_key").HondaJSONSetKey
    result = json.loads(unbox(cls.execute("{}", "new_key", "v", False))[0])
    assert result == {"new_key": "v"}


def test_json_set_key_json_value(honda, unbox):
    cls = mod("nodes.json.json_set_key").HondaJSONSetKey
    result = json.loads(unbox(cls.execute("{}", ".n", "42", True))[0])
    assert result == {"n": 42}
    result = json.loads(unbox(cls.execute("{}", ".n", "", True))[0])
    assert result == {"n": None}


def test_json_set_key_invalid_json_value_raises(honda, unbox):
    # characterization: json.loads on the value happens outside the jq try
    cls = mod("nodes.json.json_set_key").HondaJSONSetKey
    with pytest.raises(ValueError):
        cls.execute("{}", ".n", "not-json", True)


def test_json_delete_key(honda, unbox):
    cls = mod("nodes.json.json_delete_key").HondaJSONDeleteKey
    result = json.loads(unbox(cls.execute(DATA, ".active"))[0])
    assert "active" not in result
    result = json.loads(unbox(cls.execute(DATA, "user.tags"))[0])
    assert "tags" not in result["user"]


def test_json_delete_key_empty_path_passthrough(honda, unbox):
    cls = mod("nodes.json.json_delete_key").HondaJSONDeleteKey
    assert unbox(cls.execute(DATA, "")) == (DATA,)
    assert unbox(cls.execute("", ".x")) == ("{}",)


def test_json_merge_deep_b_wins(honda, unbox):
    cls = mod("nodes.json.json_merge").HondaJSONMerge
    out = cls.execute('{"a":{"x":1,"y":2}}', '{"a":{"y":3,"z":4}}')
    assert json.loads(unbox(out)[0]) == {"a": {"x": 1, "y": 3, "z": 4}}
    # empty inputs are treated as {}
    assert unbox(cls.execute("", '{"a":1}')) == ('{\n  "a": 1\n}',)


# --------------------------------------------------------------------------
# JSON Get Value default value (added later)
# --------------------------------------------------------------------------


def test_json_get_value_default_value(honda, unbox):
    cls = mod("nodes.json.json_get_value").HondaJSONGetValue
    # missing path yields null -> default
    assert unbox(cls.execute(DATA, ".missing", True, "fallback")) == ("fallback",)
    # empty filter output -> default
    assert unbox(cls.execute(DATA, "empty", True, "fallback")) == ("fallback",)
    # empty input -> default
    out = cls.execute("", ".", True, "fallback")
    assert unbox(out) == ("fallback",)
    assert out.ui == {"text": ("fallback",)}
    # present value wins over default
    assert unbox(cls.execute(DATA, ".user.name", True, "fallback")) == ("Avaray",)
