"""Unit tests for nodes/tools/* (print node, download helpers)."""

import math

import pytest

from conftest import mod

dl = mod("nodes.tools.download_files")


# --------------------------------------------------------------------------
# Honda_PrintToConsole
# --------------------------------------------------------------------------


def test_print_to_console_output(capsys):
    cls = mod("nodes.tools.print_to_console").HondaPrintToConsole
    cls.execute("hello", "", True)
    assert capsys.readouterr().out == "[Honda] hello\n"
    cls.execute("hello", "LBL", True)
    assert capsys.readouterr().out == "[Honda] LBL: hello\n"


def test_print_to_console_disabled(capsys):
    cls = mod("nodes.tools.print_to_console").HondaPrintToConsole
    cls.execute("hello", "", False)
    assert capsys.readouterr().out == ""


def test_print_to_console_fingerprint_is_nan():
    # V3 cache control: NaN is never equal to itself, so the node always
    # re-executes. Regression guard: the V1 name IS_CHANGED must not return.
    cls = mod("nodes.tools.print_to_console").HondaPrintToConsole
    assert math.isnan(cls.fingerprint_inputs())
    assert "IS_CHANGED" not in cls.__dict__


# --------------------------------------------------------------------------
# download_files helpers
# --------------------------------------------------------------------------


@pytest.mark.parametrize("raw,expected", [
    ("model.safetensors", "model.safetensors"),
    ("../../evil.safetensors", "evil.safetensors"),
    ("..\\..\\evil.safetensors", "evil.safetensors"),
    ("/absolute/path/file.safetensors", "file.safetensors"),
    ("my model.safetensors", "my model.safetensors"),
    ("..", "downloaded_file"),
    (".", "downloaded_file"),
    ("", "downloaded_file"),
])
def test_safe_filename(raw, expected):
    assert dl._safe_filename(raw) == expected


class _FakeResponse:
    def __init__(self, disposition="", url=""):
        self._cd = disposition
        self.url = url

    def getheader(self, name, default=""):
        return self._cd if name.lower() == "content-disposition" else default


def test_filename_from_content_disposition():
    r = _FakeResponse('attachment; filename="model.safetensors"')
    assert dl.get_filename_from_headers(r, "https://x.com/dl") == "model.safetensors"


def test_filename_from_content_disposition_rfc5987():
    r = _FakeResponse("attachment; filename*=UTF-8''my%20model.safetensors")
    assert dl.get_filename_from_headers(r, "https://x.com/dl") == "my model.safetensors"


def test_filename_from_content_disposition_traversal_blocked():
    r = _FakeResponse('attachment; filename="../../evil.safetensors"')
    assert dl.get_filename_from_headers(r, "https://x.com/dl") == "evil.safetensors"


def test_filename_fallback_to_url_path():
    r = _FakeResponse("", "https://x.com/files/model.safetensors?token=1")
    assert dl.get_filename_from_headers(r, "https://x.com/dl") == "model.safetensors"


def test_filename_login_redirect_falls_back_to_original():
    r = _FakeResponse("", "https://auth.civitai.com/login")
    out = dl.get_filename_from_headers(r, "https://civitai.com/models/123/download/model.safetensors")
    assert out == "model.safetensors"


def test_filename_empty_everywhere():
    r = _FakeResponse("", "https://x.com/")
    assert dl.get_filename_from_headers(r, "https://x.com/") == "downloaded_file"


# --------------------------------------------------------------------------
# apply_auth
# --------------------------------------------------------------------------


def test_apply_auth_civitai_token_in_query_not_header():
    url, headers = dl.apply_auth("https://civitai.com/api/download/models/1", "TOK", "")
    assert "token=TOK" in url
    assert "Authorization" not in headers


def test_apply_auth_civitai_existing_token_kept():
    url, headers = dl.apply_auth("https://civitai.com/x?token=OLD", "TOK", "")
    assert url == "https://civitai.com/x?token=OLD"
    assert "Authorization" not in headers


def test_apply_auth_huggingface_bearer():
    url, headers = dl.apply_auth("https://huggingface.co/models/x/resolve/main/f.safetensors", "", "HFTOK")
    assert url == "https://huggingface.co/models/x/resolve/main/f.safetensors"
    assert headers["Authorization"] == "Bearer HFTOK"


def test_apply_auth_other_domain_untouched():
    url, headers = dl.apply_auth("https://example.com/f.bin", "TOK", "HFTOK")
    assert url == "https://example.com/f.bin"
    assert "Authorization" not in headers


def test_apply_auth_civitai_without_token_untouched():
    url, _headers = dl.apply_auth("https://civitai.com/x", "", "")
    assert url == "https://civitai.com/x"


# --------------------------------------------------------------------------
# PrintToConsole log file (added later)
# --------------------------------------------------------------------------


def test_print_to_console_log_file(capsys, tmp_path):
    cls = mod("nodes.tools.print_to_console").HondaPrintToConsole
    log = tmp_path / "nested" / "honda.log"
    cls.execute("hello", "LBL", True, str(log))
    assert capsys.readouterr().out == "[Honda] LBL: hello\n"
    assert log.read_text() == "[Honda] LBL: hello\n"
    cls.execute("again", "", True, str(log))
    assert log.read_text() == "[Honda] LBL: hello\n[Honda] again\n"


def test_print_to_console_log_file_not_written_when_disabled(capsys, tmp_path):
    cls = mod("nodes.tools.print_to_console").HondaPrintToConsole
    log = tmp_path / "honda.log"
    cls.execute("hello", "", False, str(log))
    assert not log.exists()
