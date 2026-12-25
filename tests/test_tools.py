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


# --------------------------------------------------------------------------
# Honda_HttpRequest (local stub server)
# --------------------------------------------------------------------------


@pytest.fixture(scope="module")
def local_http():
    import json as _json
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def _reply(self, code, body):
            self.send_response(code)
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if self.path == "/ok":
                self._reply(200, b'{"hello":"world"}')
            elif self.path == "/notfound":
                self._reply(404, b"missing")
            else:
                self._reply(200, b"")

        def do_POST(self):
            n = int(self.headers.get("Content-Length", 0))
            data = self.rfile.read(n)
            body = _json.dumps({
                "method": "POST",
                "body": data.decode("utf-8"),
                "content_type": self.headers.get("Content-Type"),
            }).encode()
            self._reply(200, body)

    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    yield f"http://127.0.0.1:{port}"
    srv.shutdown()


def test_http_request_get(honda, unbox, local_http):
    cls = mod("nodes.tools.http_request").HondaHttpRequest
    body, status = unbox(cls.execute(f"{local_http}/ok", "GET"))
    assert status == 200
    assert body == '{"hello":"world"}'


def test_http_request_post_echo(honda, unbox, local_http):
    import json as _json

    cls = mod("nodes.tools.http_request").HondaHttpRequest
    body, status = unbox(cls.execute(f"{local_http}/echo", "POST", '{"a":1}', "application/json", 10))
    assert status == 200
    echoed = _json.loads(body)
    assert echoed == {"method": "POST", "body": '{"a":1}', "content_type": "application/json"}


def test_http_request_error_status_is_data(honda, unbox, local_http):
    cls = mod("nodes.tools.http_request").HondaHttpRequest
    body, status = unbox(cls.execute(f"{local_http}/notfound", "GET"))
    assert status == 404
    assert body == "missing"


def test_http_request_validation_and_transport_errors(honda, unbox):
    import socket

    cls = mod("nodes.tools.http_request").HondaHttpRequest
    with pytest.raises(ValueError):
        cls.execute("")
    # grab a free port then close it -> connection refused
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    with pytest.raises(RuntimeError):
        cls.execute(f"http://127.0.0.1:{port}/", "GET", "", "application/json", 5)


# --------------------------------------------------------------------------
# download checksum helper
# --------------------------------------------------------------------------


def test_verify_sha256(tmp_path):
    import hashlib

    f = tmp_path / "data.bin"
    content = b"payload-bytes"
    f.write_bytes(content)
    good = hashlib.sha256(content).hexdigest()
    assert dl._verify_sha256(str(f), good) is True
    assert dl._verify_sha256(str(f), good.upper()) is True
    assert dl._verify_sha256(str(f), "0" * 64) is False
    assert dl._verify_sha256(str(f), "") is True  # no check requested
    assert dl._verify_sha256(str(tmp_path / "missing.bin"), good) is False


def test_sha256_file_helper(tmp_path):
    f = tmp_path / "x.bin"
    f.write_bytes(b"abc")
    import hashlib as _hl

    assert dl._sha256_file(str(f)) == _hl.sha256(b"abc").hexdigest()
    assert dl._sha256_file(str(tmp_path / "missing.bin")) is None


def test_log_sha_result_ok_and_mismatch(tmp_path, capsys):
    f = tmp_path / "x.bin"
    f.write_bytes(b"abc")
    import hashlib as _hl

    good = _hl.sha256(b"abc").hexdigest()
    assert dl._log_sha_result("x.bin", str(f), good) is True
    assert capsys.readouterr().out == f"[Honda Download] SHA-256 OK: x.bin ({good})\n"

    assert dl._log_sha_result("x.bin", str(f), "0" * 64) is False
    assert capsys.readouterr().out == (
        f"[Honda Download] SHA-256 MISMATCH: x.bin expected {'0' * 64}, got {good}\n"
    )

    # a precomputed actual hash is reused instead of re-reading the file
    assert dl._log_sha_result("x.bin", str(f), good, actual=good) is True
    capsys.readouterr()


def test_log_sha_result_silent_without_hash(tmp_path, capsys):
    f = tmp_path / "x.bin"
    f.write_bytes(b"abc")
    assert dl._log_sha_result("x.bin", str(f), "") is True
    assert capsys.readouterr().out == ""


def _resp_status(resp):
    return resp.status if hasattr(resp, "status") else resp[1].get("status", 200)


class _FakeRequest:
    def __init__(self, payload):
        self._payload = payload

    async def json(self):
        return self._payload


def test_verify_endpoint_ok_mismatch_and_missing(tmp_path, monkeypatch):
    import asyncio
    import hashlib as _hl
    import time as _time

    events = []

    class _FakePS:
        class instance:
            @staticmethod
            def send_sync(event, payload):
                events.append(payload)

    monkeypatch.setattr(dl, "PromptServer", _FakePS)

    f = tmp_path / "model.bin"
    f.write_bytes(b"abc")
    good = _hl.sha256(b"abc").hexdigest()
    url = "http://example.com/model.bin"

    def run_verify(sha, filename="model.bin"):
        events.clear()
        resp = asyncio.run(dl.api_verify_file(_FakeRequest(
            {"url": url, "directory": str(tmp_path), "sha256": sha, "filename": filename})))
        assert _resp_status(resp) == 200
        deadline = _time.time() + 10
        while _time.time() < deadline:
            if events and events[-1].get("status") in ("done", "checksum_mismatch", "error"):
                break
            _time.sleep(0.05)
        return [e.get("status") for e in events]

    assert run_verify(good) == ["verifying", "done"]
    assert run_verify("0" * 64) == ["verifying", "checksum_mismatch"]
    assert run_verify(good, filename="missing.bin") == ["verifying", "error"]

    resp = asyncio.run(dl.api_verify_file(_FakeRequest(
        {"url": url, "directory": str(tmp_path), "sha256": "", "filename": "model.bin"})))
    assert _resp_status(resp) == 400


def test_log_token_presence_is_host_scoped(capsys):
    dl._log_token_presence("[Honda Download API]", "https://huggingface.co/x/y.safetensors", "", "")
    assert capsys.readouterr().out == "[Honda Download API] Hugging Face Token present: False\n"

    dl._log_token_presence("[Honda Download API]", "https://civitai.com/api/download/models/1", "", "hf-tok")
    assert capsys.readouterr().out == "[Honda Download API] CivitAI Token present: False\n"

    dl._log_token_presence("[Honda Download API]", "https://example.com/f.bin", "", "")
    assert capsys.readouterr().out == ""
