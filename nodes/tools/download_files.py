import hashlib
import os
import re
import threading
import urllib.request
from urllib.parse import unquote, urlparse

import folder_paths
from aiohttp import web
from comfy_api.latest import io
from server import PromptServer

ACTIVE_DOWNLOADS = {}
DOWNLOADS_LOCK = threading.Lock()


def _safe_filename(name: str) -> str:
    """Reduce a server-supplied filename to a plain basename.

    Content-Disposition values are attacker-controlled (any URL the user
    pastes); without this, a value like '../../evil.safetensors' would
    escape the target directory via os.path.join.
    """
    safe = os.path.basename((name or "").replace("\\", "/")).strip()
    if safe in ("", ".", ".."):
        return "downloaded_file"
    return safe


def _sha256_file(path: str):
    """Hex SHA-256 of a file, or None when it cannot be read."""
    try:
        h = hashlib.sha256()
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(8 * 1024 * 1024), b""):
                h.update(chunk)
        return h.hexdigest()
    except OSError:
        return None


def _verify_sha256(path: str, expected: str) -> bool:
    """True when the file's SHA-256 matches expected (empty expected = no check)."""
    expected = (expected or "").strip().lower()
    if not expected:
        return True
    return _sha256_file(path) == expected


def _log_sha_result(filename: str, target_path: str, expected: str, actual=None) -> bool:
    """Print the verification outcome to the server console and return it.

    Only logs when the user actually provided a hash for this download;
    without one the result is trivially True (no check requested).
    """
    expected = (expected or "").strip().lower()
    if not expected:
        return True
    if actual is None:
        actual = _sha256_file(target_path)
    if actual == expected:
        print(f"[Honda Download] SHA-256 OK: {filename} ({expected})", flush=True)
        return True
    print(f"[Honda Download] SHA-256 MISMATCH: {filename} expected {expected}, got {actual}", flush=True)
    return False


def _log_token_presence(prefix: str, url: str, civitai_token: str, hf_token: str) -> None:
    """Log only the token relevant to this URL's host (CivitAI or Hugging Face)."""
    domain = urlparse(url or "").netloc.lower()
    if "civitai.com" in domain:
        print(f"{prefix} CivitAI Token present: {bool(civitai_token)}", flush=True)
    elif "huggingface.co" in domain:
        print(f"{prefix} Hugging Face Token present: {bool(hf_token)}", flush=True)


def get_filename_from_headers(response, original_url):
    """Extract the real filename from Content-Disposition, falling back to the resolved URL path."""
    cd = response.getheader("Content-Disposition", "")
    if cd:
        # RFC 5987 encoded: filename*=UTF-8''some%20file.safetensors
        m = re.search(r"filename\*\s*=\s*(?:[A-Za-z0-9\-]+'')?([^;\r\n]+)", cd, re.IGNORECASE)
        if m:
            return _safe_filename(unquote(m.group(1).strip().strip('"\'')).replace("\\", "/"))
        # Plain: filename="some file.safetensors"
        m = re.search(r'filename\s*=\s*["\']?([^"\';\r\n]+)["\']?', cd, re.IGNORECASE)
        if m:
            return _safe_filename(m.group(1).strip())
            
    # Fall back to the final resolved URL path, or original if not available
    final_url = getattr(response, "url", original_url)
    filename = os.path.basename(urlparse(final_url).path)
    
    # If the URL ends with a directory or something like an ID (no extension), and we had an original fallback
    if not filename or filename in ("login", "authorize"):
        filename = os.path.basename(urlparse(original_url).path)
        
    return _safe_filename(filename)


@PromptServer.instance.routes.post("/honda/tools/download/check")
async def api_check_downloads(request):
    data = await request.json()
    
    # We will accept optional global tokens from the payload
    civitai_token = data.get("civitai_token", "")
    hf_token = data.get("hf_token", "")
    items = data.get("items", []) if "items" in data else data
    
    results = {}
    for item in items:
        url = item.get("url")
        directory = item.get("dir")
        if not url or not directory:
            continue

        if os.path.isabs(directory):
            target_dir = directory
        else:
            target_dir = os.path.join(folder_paths.base_path, directory)

        # Try to resolve the real filename from the server (Content-Disposition)
        filename = _safe_filename(os.path.basename(urlparse(url).path))
        try:
            auth_url, auth_headers = apply_auth(url, civitai_token, hf_token)
            req = urllib.request.Request(auth_url, headers=auth_headers, method="HEAD")
            with urllib.request.urlopen(req, timeout=5) as resp:
                filename = get_filename_from_headers(resp, url)
        except Exception:
            pass

        target_path = os.path.join(target_dir, filename)
        results[url] = os.path.exists(target_path)

    return web.json_response({"status": "success", "results": results})

@PromptServer.instance.routes.post("/honda/tools/download/cancel")
async def api_cancel_download(request):
    data = await request.json()
    url = data.get("url")
    with DOWNLOADS_LOCK:
        if url in ACTIVE_DOWNLOADS:
            ACTIVE_DOWNLOADS[url]["cancel"] = True
    return web.json_response({"status": "cancelled"})

# Re-verify an already downloaded file against its SHA-256 (🧬 button in the UI).
@PromptServer.instance.routes.post("/honda/tools/download/verify")
async def api_verify_file(request):
    data = await request.json()
    url = data.get("url")
    directory = data.get("directory")
    expected_sha256 = (data.get("sha256") or "").strip()
    filename = os.path.basename(data.get("filename") or "")
    if not url or not directory or not filename or not expected_sha256:
        return web.json_response({"status": "error", "message": "Missing url, directory, filename or sha256"}, status=400)

    if os.path.isabs(directory):
        target_dir = directory
    else:
        target_dir = os.path.join(folder_paths.base_path, directory)
    target_path = os.path.join(target_dir, filename)

    def verify_thread():
        # Hashing a large file can take a while — tell the UI instead of sitting at 0%.
        PromptServer.instance.send_sync("honda_download_progress", {
            "url": url, "progress": 100.0, "status": "verifying", "filename": filename
        })
        if not os.path.exists(target_path):
            PromptServer.instance.send_sync("honda_download_progress", {
                "url": url, "progress": 0.0, "status": "error",
                "error": f"file not found: {filename}", "filename": filename
            })
            return
        if _log_sha_result(filename, target_path, expected_sha256):
            PromptServer.instance.send_sync("honda_download_progress", {
                "url": url, "progress": 100.0, "status": "done", "filename": filename
            })
        else:
            PromptServer.instance.send_sync("honda_download_progress", {
                "url": url, "progress": 100.0, "status": "checksum_mismatch",
                "error": f"SHA-256 mismatch for {filename}", "filename": filename
            })

    threading.Thread(target=verify_thread, daemon=True).start()
    return web.json_response({"status": "started"})


# We will register an API route to handle URL validation (e.g. check if file exists)
@PromptServer.instance.routes.post("/honda/tools/download/check_url")
async def api_check_url(request):
    data = await request.json()
    url = data.get("url")
    civitai_token = data.get("civitai_token", "").strip()
    hf_token = data.get("hf_token", "").strip()
    
    print(f"[Honda Check API] Checking URL: {url}")
    _log_token_presence("[Honda Check API]", url, civitai_token, hf_token)
    
    if not url:
        return web.json_response({"status": "error", "valid": False, "filename": None})

    filename_fallback = os.path.basename(urlparse(url).path) or None

    def is_login_redirect(final_url):
        """Returns True if the server redirected us to an auth/login page."""
        parsed = urlparse(final_url)
        return ("auth.civitai.com" in parsed.netloc.lower() or
                "/login" in parsed.path.lower() or
                "/authorize" in parsed.path.lower())

    def try_head_or_get():
        auth_url, auth_headers = apply_auth(url, civitai_token, hf_token)
        for method in ("HEAD", "GET"):
            req = urllib.request.Request(auth_url, headers=auth_headers, method=method)
            try:
                return urllib.request.urlopen(req, timeout=8)
            except urllib.error.HTTPError as e:
                if method == "HEAD" and e.code in (403, 405):
                    continue
                raise
        return None

    try:
        response = try_head_or_get()
        if response is None:
            return web.json_response({"status": "success", "valid": False, "filename": filename_fallback})
        with response:
            if is_login_redirect(getattr(response, "url", "")):
                return web.json_response({"status": "success", "valid": False, "filename": filename_fallback, "error": "auth_required"})
            filename = get_filename_from_headers(response, url)
            return web.json_response({"status": "success", "valid": response.getcode() < 400, "filename": filename})
    except Exception:
        return web.json_response({"status": "success", "valid": False, "filename": filename_fallback})

# We will register an API route to handle manual downloads directly from the UI.
@PromptServer.instance.routes.post("/honda/tools/download")
async def api_download_file(request):
    data = await request.json()
    url = data.get("url")
    directory = data.get("directory")
    civitai_token = data.get("civitai_token", "").strip()
    hf_token = data.get("hf_token", "").strip()
    expected_sha256 = (data.get("sha256") or "").strip()
    force = bool(data.get("force"))

    print(f"[Honda Download API] Received download request for: {url}")
    _log_token_presence("[Honda Download API]", url, civitai_token, hf_token)
    
    if not url or not directory:
        return web.json_response({"status": "error", "message": "Missing url or directory"}, status=400)

    # Normalize directory
    if os.path.isabs(directory):
        target_dir = directory
    else:
        target_dir = os.path.join(folder_paths.base_path, directory)
        
    os.makedirs(target_dir, exist_ok=True)

    with DOWNLOADS_LOCK:
        ACTIVE_DOWNLOADS.setdefault(url, {"cancel": False})

    def download_thread():
        nonlocal target_dir
        with DOWNLOADS_LOCK:
            entry = ACTIVE_DOWNLOADS.setdefault(url, {"cancel": False})
        canceled = False
        try:
            # Open the connection first so we can read Content-Disposition for the real filename
            auth_url, auth_headers = apply_auth(url, civitai_token, hf_token)
            req = urllib.request.Request(auth_url, headers=auth_headers)

            try:
                response = urllib.request.urlopen(req)
            except urllib.error.HTTPError as e:
                raise e

            # Civitai and other sites redirect to a login page if a token is required.
            # Use precise checks to avoid false positives (e.g. S3 URLs contain "auth" in query params).
            final_url = getattr(response, "url", "")
            final_parsed = urlparse(final_url)
            if ("auth.civitai.com" in final_parsed.netloc.lower() or
                    "/login" in final_parsed.path.lower() or
                    "/authorize" in final_parsed.path.lower()):
                raise Exception("Authentication required. Please configure the API token in the node.")

            # Resolve the real filename from headers (handles Civitai and similar API URLs)
            filename = get_filename_from_headers(response, url)
            target_path = os.path.join(target_dir, filename)

            # Downloads always land in a ".part" sibling first and are moved
            # into place (os.replace) only after the transfer completes and
            # the optional SHA-256 check passes. A canceled/failed download
            # therefore never destroys a good existing file, and a partial
            # transfer is never mistaken for a complete one.
            part_path = target_path + ".part"
            initial_size = 0
            declared_total = int(response.getheader("Content-Length", 0) or 0)

            def _range_response(offset):
                url2, headers2 = apply_auth(url, civitai_token, hf_token)
                headers2["Range"] = f"bytes={offset}-"
                return urllib.request.urlopen(urllib.request.Request(url2, headers=headers2))

            if os.path.exists(part_path):
                # Resume our own scratch file from a previous attempt
                # (including a canceled force re-download).
                part_size = os.path.getsize(part_path)
                response.close()
                try:
                    response = _range_response(part_size)
                    initial_size = part_size
                except urllib.error.HTTPError as e:
                    if e.code != 416:
                        raise
                    if declared_total > 0 and part_size != declared_total:
                        # Stale .part from another version of the file:
                        # discard it and restart the transfer from zero.
                        os.remove(part_path)
                        response = urllib.request.urlopen(urllib.request.Request(auth_url, headers=auth_headers))
                    else:
                        # .part already holds the complete file (e.g. the
                        # process died between transfer and rename).
                        PromptServer.instance.send_sync("honda_download_progress", {
                            "url": url, "progress": 100.0, "status": "verifying", "filename": filename
                        })
                        if _log_sha_result(filename, part_path, expected_sha256):
                            os.replace(part_path, target_path)
                            PromptServer.instance.send_sync("honda_download_progress", {
                                "url": url, "progress": 100.0, "status": "done", "filename": filename
                            })
                        else:
                            PromptServer.instance.send_sync("honda_download_progress", {
                                "url": url, "progress": 100.0, "status": "checksum_mismatch",
                                "error": f"SHA-256 mismatch for {filename}", "filename": filename
                            })
                        return
            elif os.path.exists(target_path) and not force:
                # No scratch file yet: probe the existing file at its real
                # name (complete -> verify as-is; partial -> adopt it as the
                # .part scratch file, which also migrates partials left
                # behind by older versions that wrote straight to target).
                initial_size = os.path.getsize(target_path)
                response.close()
                try:
                    response = _range_response(initial_size)
                except urllib.error.HTTPError as e:
                    if e.code == 416:  # Already complete
                        # No transfer needed, but hashing a large file can take
                        # a while — tell the UI instead of sitting at 0%.
                        PromptServer.instance.send_sync("honda_download_progress", {
                            "url": url, "progress": 100.0, "status": "verifying", "filename": filename
                        })
                        if _log_sha_result(filename, target_path, expected_sha256):
                            PromptServer.instance.send_sync("honda_download_progress", {
                                "url": url, "progress": 100.0, "status": "done", "filename": filename
                            })
                        else:
                            PromptServer.instance.send_sync("honda_download_progress", {
                                "url": url, "progress": 100.0, "status": "checksum_mismatch",
                                "error": f"SHA-256 mismatch for {filename}", "filename": filename
                            })
                        return
                    raise e
                if response.getcode() == 206:
                    os.replace(target_path, part_path)
                else:
                    initial_size = 0
            # Otherwise: fresh transfer (or force re-download) using the
            # first response, streamed into .part; any existing target file
            # stays untouched until the atomic replace at the end.


            is_partial = (response.getcode() == 206)
            if not is_partial:
                initial_size = 0

            mode = "ab" if is_partial else "wb"
            content_length = int(response.getheader('Content-Length', 0))
            totalsize = content_length + initial_size if content_length > 0 else 0
            blocksize = 8192
            downloaded = initial_size

            PromptServer.instance.send_sync("honda_download_progress", {
                "url": url,
                "progress": (downloaded * 100.0 / totalsize) if totalsize > 0 else 0.0,
                "status": "downloading",
            })

            def reporthook():
                if totalsize > 0:
                    percent = min(100.0, downloaded * 100.0 / totalsize)
                else:
                    percent = 0.0
                PromptServer.instance.send_sync("honda_download_progress", {
                    "url": url,
                    "progress": percent,
                    "status": "downloading"
                })

            with open(part_path, mode) as out_file:
                while True:
                    with DOWNLOADS_LOCK:
                        if entry.get("cancel", False):
                            canceled = True
                            break
                    buffer = response.read(blocksize)
                    if not buffer:
                        break
                    out_file.write(buffer)
                    downloaded += len(buffer)
                    # Report progress every few blocks to not spam WebSocket? 
                    # Let's just report every block as before.
                    reporthook()

            if canceled:
                # Keep the .part file so the download can resume later;
                # the target file (if any) was never touched.
                PromptServer.instance.send_sync("honda_download_progress", {
                    "url": url, "progress": 0.0, "status": "idle", "filename": filename
                })
            elif totalsize > 0 and downloaded != totalsize:
                PromptServer.instance.send_sync("honda_download_progress", {
                    "url": url, "progress": 100.0 * downloaded / totalsize, "status": "error",
                    "error": f"incomplete download: {downloaded} of {totalsize} bytes (partial kept for resume)",
                    "filename": filename
                })
            else:
                if expected_sha256:
                    PromptServer.instance.send_sync("honda_download_progress", {
                        "url": url, "progress": 100.0, "status": "verifying", "filename": filename
                    })
                if _log_sha_result(filename, part_path, expected_sha256):
                    # Atomic move into place: same directory, same filesystem.
                    os.replace(part_path, target_path)
                    PromptServer.instance.send_sync("honda_download_progress", {
                        "url": url, "progress": 100.0, "status": "done", "filename": filename
                    })
                else:
                    # Keep the .part for inspection/resume; the previous
                    # target file (if any) remains untouched.
                    PromptServer.instance.send_sync("honda_download_progress", {
                        "url": url, "progress": 100.0, "status": "checksum_mismatch",
                        "error": f"SHA-256 mismatch for {filename}", "filename": filename
                    })
        except Exception as e:
            import traceback
            print(f"[Honda Download Error] Failed to download {url}:")
            traceback.print_exc()
            PromptServer.instance.send_sync("honda_download_progress", {
                "url": url, "progress": 0.0, "status": "error", "error": str(e)
            })
        finally:
            with DOWNLOADS_LOCK:
                if ACTIVE_DOWNLOADS.get(url) is entry:
                    del ACTIVE_DOWNLOADS[url]

    threading.Thread(target=download_thread, daemon=True).start()
    return web.json_response({"status": "started"})


def apply_auth(url, civitai_token, hf_token):
    """Returns a modified URL and a dict of headers based on the API tokens."""
    headers = {"User-Agent": "Mozilla/5.0"}
    domain = urlparse(url).netloc.lower()
    
    if "civitai.com" in domain and civitai_token:
        # We MUST NOT set "Authorization: Bearer" header for Civitai!
        # Civitai redirects to Cloudflare R2 / AWS S3 pre-signed URLs.
        # If the Authorization header is present, S3/R2 strictly rejects the request with 400 Bad Request.
        # So we ONLY append the token to the query string, which survives redirects and authenticates us.
        separator = "&" if "?" in url else "?"
        if "token=" not in url:
            url = f"{url}{separator}token={civitai_token}"
            
    elif "huggingface.co" in domain and hf_token:
        headers["Authorization"] = f"Bearer {hf_token}"
        
    return url, headers


class HondaDownloadFiles(io.ComfyNode):
    @classmethod
    def define_schema(cls) -> io.Schema:
        return io.Schema(
            node_id="Honda_DownloadFiles",
            display_name="🛠️ Download Files",
            category="⚡️ Honda Nodes/🛠️ Tools",
            description="Downloads specified files to specified directories. Triggered manually from the node UI — does not run automatically when the workflow executes. Intended for local use: its HTTP endpoints accept arbitrary URLs and directories without authentication, so do not expose ComfyUI beyond localhost with this node in use.",
            is_output_node=True,
            inputs=[
                io.String.Input(
                    "downloads_config",
                    default="[]",
                    socketless=True,
                    display_name="Downloads",
                    tooltip="Internal JSON configuration of downloads",
                ),
                io.String.Input(
                    "civitai_token",
                    default="",
                    socketless=True,
                    display_name="API Token CivitAI",
                    tooltip="Optional API token for CivitAI to download models that require authentication.",
                ),
                io.String.Input(
                    "hf_token",
                    default="",
                    socketless=True,
                    display_name="API Token HuggingFace",
                    tooltip="Optional API token for HuggingFace to download models from private repositories.",
                ),
            ],
            outputs=[],
        )


    @classmethod
    def execute(cls, downloads_config: str = "[]", civitai_token: str = "", hf_token: str = "") -> io.NodeOutput:
        # Downloads are triggered manually through the node UI.
        # This node intentionally does nothing when the workflow runs.
        return io.NodeOutput()
