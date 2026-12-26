"""
"Model Keywords Finder" - Schema V3 node definition.

ComfyUI recreation of the author's Forge/WebUI extension
lora-keywords-finder (https://github.com/Avaray/lora-keywords-finder):
pick a local LoRA file in the node panel, its SHA-256 is looked up on
CivitAI, and the trained keywords, model metadata and example images
(with their prompts) are shown inside the node. Results are cached on
disk, so repeat lookups work offline and instantly.

The panel works without executing the workflow (backend routes under
/honda/tools/model_keywords/...). When the workflow does execute, the
node either returns the values last fetched in the panel (Run Mode:
Manual, the default) or performs the lookup itself (Run Mode:
On Execute), so keywords can feed the prompt automatically.
"""

import contextlib
import hashlib
import json
import os
import threading
import urllib.error
import urllib.parse
import urllib.request

import folder_paths
from aiohttp import web
from comfy_api.latest import io
from server import PromptServer

CIVITAI_SINGLE_URL = "https://civitai.com/api/v1/model-versions/by-hash/{hash}"
CIVITAI_BATCH_URL = "https://civitai.com/api/v1/model-versions/by-hash"
CIVITAI_IMAGES_URL = "https://civitai.com/api/v1/images"
USER_AGENT = "honda-nodes Model Keywords Finder"
MODEL_EXTENSIONS = (".safetensors", ".ckpt", ".pt", ".gguf", ".onnx")
RUN_MANUAL = "Manual (panel only)"
RUN_ON_EXECUTE = "On Execute (lookup in workflow)"

_fetch_all_cancel = threading.Event()
_fetch_all_lock = threading.Lock()
_fetch_all_running = False


# ---------------------------------------------------------------------------
# Cache locations
# ---------------------------------------------------------------------------

def cache_dir() -> str:
    """Cache under the ComfyUI user directory so it survives pack updates."""
    get_user = getattr(folder_paths, "get_user_directory", None)
    base = get_user() if callable(get_user) else folder_paths.base_path
    path = os.path.join(base, "honda-nodes", "model-keywords-cache")
    os.makedirs(path, exist_ok=True)
    return path


def _entry_path(file_hash: str) -> str:
    return os.path.join(cache_dir(), f"{file_hash}.json")


def _load_entry(file_hash: str):
    try:
        with open(_entry_path(file_hash), encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) and data.get("hash") == file_hash else None
    except (OSError, ValueError):
        return None


def _save_entry(entry: dict) -> None:
    path = _entry_path(entry["hash"])
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(entry, f)
    os.replace(tmp, path)


def _hash_index_path() -> str:
    return os.path.join(cache_dir(), "hash-index.json")


def _load_hash_index() -> dict:
    try:
        with open(_hash_index_path(), encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save_hash_index(index: dict) -> None:
    path = _hash_index_path()
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(index, f)
    os.replace(tmp, path)


# ---------------------------------------------------------------------------
# Local files and hashing
# ---------------------------------------------------------------------------

def list_lora_files() -> list:
    get_list = getattr(folder_paths, "get_filename_list", None)
    if not callable(get_list):
        return []
    try:
        files = get_list("loras") or []
    except Exception:
        return []
    return sorted(f for f in files if f.lower().endswith(MODEL_EXTENSIONS))


def resolve_lora_path(name: str):
    """Full path for a LoRA name from the list, or None. Names outside the
    known LoRA list are rejected, so the routes cannot read arbitrary files."""
    if not name or name not in list_lora_files():
        return None
    get_full = getattr(folder_paths, "get_full_path", None)
    if callable(get_full):
        path = get_full("loras", name)
        if path and os.path.isfile(path):
            return path
    return None


def sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(8 * 1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def hash_for_file(path: str) -> str:
    """SHA-256 with a (path, size, mtime) index, so large files hash once."""
    stat = os.stat(path)
    index = _load_hash_index()
    record = index.get(path)
    if record and record.get("size") == stat.st_size and record.get("mtime") == stat.st_mtime:
        return record["hash"]
    file_hash = sha256_file(path)
    index[path] = {"size": stat.st_size, "mtime": stat.st_mtime, "hash": file_hash}
    _save_hash_index(index)
    return file_hash


# ---------------------------------------------------------------------------
# CivitAI API
# ---------------------------------------------------------------------------

def _http_json(url: str, payload=None, timeout: int = 15):
    """GET (payload None) or POST JSON; returns (status, parsed_json_or_None)."""
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(url, data=data, headers={"User-Agent": USER_AGENT, "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8", "replace"))
    except urllib.error.HTTPError as e:
        return e.code, None


def is_allowed_image_url(url: str) -> bool:
    try:
        host = urllib.parse.urlparse(url or "").hostname or ""
    except ValueError:
        return False
    return host == "image.civitai.com" or host.endswith(".civitai.com") or host.endswith(".civitai.red")


def is_placeholder_prompt(text: str) -> bool:
    return (text or "").strip().lower() in ("", "none", "null", "n/a", "-")


def build_entry(file_hash: str, api_data: dict) -> dict:
    model_id = api_data.get("modelId")
    version_id = api_data.get("id")
    model = api_data.get("model") or {}
    download_url = ""
    for f in api_data.get("files") or []:
        if (f.get("hashes") or {}).get("SHA256", "").upper() == file_hash.upper():
            download_url = f.get("downloadUrl") or ""
            break
    if not download_url and api_data.get("files"):
        download_url = api_data["files"][0].get("downloadUrl") or ""
    images = []
    for img in api_data.get("images") or []:
        meta = img.get("meta") or {}
        images.append({
            "id": img.get("id"),
            "url": img.get("url", ""),
            "prompt": meta.get("prompt", "") or "",
            "negativePrompt": meta.get("negativePrompt", "") or "",
            "nsfwLevel": img.get("nsfwLevel"),
        })
    return {
        "hash": file_hash,
        "model_id": model_id,
        "version_id": version_id,
        "model_name": model.get("name"),
        "model_url": f"https://civitai.com/models/{model_id}?modelVersionId={version_id}" if model_id else None,
        "keywords": api_data.get("trainedWords") or [],
        "base_model": api_data.get("baseModel"),
        "model_type": model.get("type"),
        "licensing_fee": api_data.get("licensingFee"),
        "download_url": download_url,
        "images": images,
        "not_found": False,
    }


def not_found_entry(file_hash: str) -> dict:
    return {"hash": file_hash, "model_id": None, "version_id": None, "model_name": None,
            "model_url": None, "keywords": [], "images": [], "not_found": True}


def fetch_single(file_hash: str) -> dict:
    status, data = _http_json(CIVITAI_SINGLE_URL.format(hash=file_hash))
    if status == 200 and isinstance(data, dict):
        return build_entry(file_hash, data)
    if status == 404:
        return not_found_entry(file_hash)
    raise RuntimeError(f"CivitAI API error (HTTP {status})")


def parse_batch_response(raw) -> dict:
    """Normalise the batch response into {lowercase_hash: api_object}."""
    result = {}
    items = raw if isinstance(raw, list) else list(raw.values()) if isinstance(raw, dict) else []
    for item in items:
        if not isinstance(item, dict):
            continue
        for f in item.get("files") or []:
            sha = (f.get("hashes") or {}).get("SHA256", "")
            if sha:
                result[sha.lower()] = item
    return result


def fetch_batch_chunk(chunk: list):
    """POST up to 100 hashes; returns (ok, {hash: api_object}).

    The body must be a bare JSON array of hash strings. HTTP 404 means no
    hash in the chunk matched anything, which is a clean empty result.
    """
    for attempt in range(2):
        try:
            status, data = _http_json(CIVITAI_BATCH_URL, payload=chunk, timeout=30)
            if status == 200:
                return True, parse_batch_response(data)
            if status == 404:
                return True, {}
        except Exception:
            pass
        if attempt == 0:
            threading.Event().wait(1)
    return False, {}


def fetch_community_images(version_id, show_nsfw: bool = False) -> list:
    params = {"modelVersionId": str(version_id), "sort": "Most Reactions", "period": "AllTime",
              "limit": "100", "withMeta": "true"}
    if show_nsfw:
        params["nsfw"] = "true"
    else:
        params["browsingLevel"] = "3"
    status, data = _http_json(f"{CIVITAI_IMAGES_URL}?{urllib.parse.urlencode(params)}", timeout=10)
    if status != 200 or not isinstance(data, dict):
        return []
    images = []
    for item in data.get("items") or []:
        meta = item.get("meta") or {}
        if not meta.get("prompt") and not meta.get("negativePrompt"):
            continue
        resources = meta.get("civitaiResources") or []
        if resources:
            used = {str(r.get("modelVersionId")) for r in resources if r.get("modelVersionId")}
            if str(version_id) not in used:
                continue
        images.append({"id": item.get("id"), "url": item.get("url", ""),
                       "prompt": meta.get("prompt", "") or "",
                       "negativePrompt": meta.get("negativePrompt", "") or "",
                       "nsfwLevel": item.get("nsfwLevel")})
        if len(images) >= 21:
            break
    return images


def visible_images(entry: dict, include_community: bool = False, show_nsfw: bool = False) -> list:
    """Author images first, community appended; NSFW and prompt-less filtered."""
    images = list(entry.get("images") or [])
    if include_community and entry.get("version_id"):
        images += fetch_community_images(entry["version_id"], show_nsfw)
    result, seen = [], set()
    for img in images:
        url = img.get("url", "")
        if not is_allowed_image_url(url) or url in seen:
            continue
        if not show_nsfw and img.get("nsfwLevel") not in ("None", "Soft", "PG", "PG-13", 1, 2, None):
            continue
        prompt = "" if is_placeholder_prompt(img.get("prompt")) else img.get("prompt", "")
        negative = "" if is_placeholder_prompt(img.get("negativePrompt")) else img.get("negativePrompt", "")
        if not prompt and not negative:
            continue
        seen.add(url)
        result.append({**img, "prompt": prompt, "negativePrompt": negative})
    return result


def lookup(name: str, include_community: bool = False, show_nsfw: bool = False, force: bool = False) -> dict:
    path = resolve_lora_path(name)
    if not path:
        raise FileNotFoundError(f"LoRA file not found: {name}")
    file_hash = hash_for_file(path)
    entry = None if force else _load_entry(file_hash)
    cached = entry is not None
    if entry is None:
        entry = fetch_single(file_hash)
        _save_entry(entry)
    return {"file": name, "hash": file_hash, "cached": cached, "entry": entry,
            "images": visible_images(entry, include_community, show_nsfw)}


# ---------------------------------------------------------------------------
# Fetch-all background job
# ---------------------------------------------------------------------------

def _send_progress(payload: dict) -> None:
    with contextlib.suppress(Exception):
        PromptServer.instance.send_sync("honda_model_keywords_progress", payload)


def _fetch_all_worker() -> None:
    global _fetch_all_running
    try:
        files = list_lora_files()
        _send_progress({"status": "hashing", "done": 0, "total": len(files)})
        hashes = {}
        for i, name in enumerate(files):
            if _fetch_all_cancel.is_set():
                _send_progress({"status": "cancelled", "done": i, "total": len(files)})
                return
            path = resolve_lora_path(name)
            if path:
                hashes[hash_for_file(path)] = name
            _send_progress({"status": "hashing", "done": i + 1, "total": len(files)})
        todo = [h for h in hashes if _load_entry(h) is None]
        skipped = len(hashes) - len(todo)
        done = 0
        for start in range(0, len(todo), 100):
            if _fetch_all_cancel.is_set():
                _send_progress({"status": "cancelled", "done": done, "total": len(todo)})
                return
            chunk = todo[start:start + 100]
            ok, found = fetch_batch_chunk(chunk)
            for file_hash in chunk:
                if _fetch_all_cancel.is_set():
                    break
                if ok:
                    entry = build_entry(file_hash, found[file_hash]) if file_hash in found else not_found_entry(file_hash)
                    _save_entry(entry)
                else:
                    with contextlib.suppress(Exception):
                        _save_entry(fetch_single(file_hash))
                done += 1
                _send_progress({"status": "fetching", "done": done, "total": len(todo), "skipped": skipped})
        _send_progress({"status": "done", "done": done, "total": len(todo), "skipped": skipped})
    except Exception as e:
        _send_progress({"status": "error", "error": str(e)})
    finally:
        with _fetch_all_lock:
            _fetch_all_running = False


# ---------------------------------------------------------------------------
# Backend routes (panel works without executing the workflow)
# ---------------------------------------------------------------------------

@PromptServer.instance.routes.post("/honda/tools/model_keywords/list")
async def api_list(request):
    return web.json_response({"files": list_lora_files()})


@PromptServer.instance.routes.post("/honda/tools/model_keywords/lookup")
async def api_lookup(request):
    import asyncio
    data = await request.json()
    try:
        result = await asyncio.get_running_loop().run_in_executor(
            None, lambda: lookup(data.get("file", ""), bool(data.get("include_community")),
                                 bool(data.get("show_nsfw")), bool(data.get("force"))))
        return web.json_response({"status": "success", **result})
    except FileNotFoundError as e:
        return web.json_response({"status": "error", "error": str(e)}, status=404)
    except Exception as e:
        return web.json_response({"status": "error", "error": str(e)}, status=502)


@PromptServer.instance.routes.post("/honda/tools/model_keywords/fetch_all")
async def api_fetch_all(request):
    global _fetch_all_running
    with _fetch_all_lock:
        if _fetch_all_running:
            return web.json_response({"status": "running"})
        _fetch_all_running = True
    _fetch_all_cancel.clear()
    threading.Thread(target=_fetch_all_worker, daemon=True).start()
    return web.json_response({"status": "started"})


@PromptServer.instance.routes.post("/honda/tools/model_keywords/cancel")
async def api_cancel(request):
    _fetch_all_cancel.set()
    return web.json_response({"status": "cancelling"})


@PromptServer.instance.routes.post("/honda/tools/model_keywords/clear_cache")
async def api_clear_cache(request):
    removed = 0
    for name in os.listdir(cache_dir()):
        if name.endswith(".json"):
            os.remove(os.path.join(cache_dir(), name))
            removed += 1
    return web.json_response({"status": "success", "removed": removed})


# ---------------------------------------------------------------------------
# Node
# ---------------------------------------------------------------------------

def _state_values(state: dict, lora_file: str):
    if state.get("file") != lora_file:
        return "", "", "", "", "", "", ""
    return (state.get("keywords", ""), state.get("positive", ""), state.get("negative", ""),
            state.get("model_name", ""), state.get("base_model", ""),
            state.get("model_url", ""), state.get("sha256", ""))


class HondaModelKeywordsFinder(io.ComfyNode):
    @classmethod
    def define_schema(cls) -> io.Schema:
        files = list_lora_files()
        return io.Schema(
            node_id="Honda_ModelKeywordsFinder",
            display_name="🛠️ Model Keywords Finder",
            category="⚡️ Honda Nodes/🛠️ Tools",
            description="Finds trained keywords, metadata and example images for a local LoRA by looking its SHA-256 up on CivitAI. Use the panel inside the node without executing the workflow; Run Mode decides whether execution only returns the panel values (Manual) or performs the lookup itself (On Execute).",
            inputs=[
                io.Combo.Input("lora_file", options=files or [""], default=files[0] if files else "",
                               display_name="LoRA File", tooltip="Local LoRA file to look up. The panel below keeps this in sync."),
                io.Combo.Input("run_mode", options=[RUN_MANUAL, RUN_ON_EXECUTE], default=RUN_MANUAL,
                               display_name="Run Mode",
                               tooltip="Manual: execution returns the values last fetched in the panel, with no hashing or network. On Execute: the lookup runs as part of the workflow."),
                io.String.Input("finder_state", default="{}", socketless=True,
                                display_name="Finder State", tooltip="Internal JSON state written by the panel."),
            ],
            outputs=[
                io.String.Output(display_name="Keywords"),
                io.String.Output(display_name="Positive Prompt"),
                io.String.Output(display_name="Negative Prompt"),
                io.String.Output(display_name="Model Name"),
                io.String.Output(display_name="Base Model"),
                io.String.Output(display_name="Model URL"),
                io.String.Output(display_name="SHA-256"),
            ],
        )

    @classmethod
    def execute(cls, lora_file: str = "", run_mode: str = RUN_MANUAL, finder_state: str = "{}") -> io.NodeOutput:
        try:
            state = json.loads(finder_state or "{}")
        except ValueError:
            state = {}
        if run_mode != RUN_ON_EXECUTE or not lora_file:
            return io.NodeOutput(*_state_values(state, lora_file))
        result = lookup(lora_file)
        entry = result["entry"]
        _, positive, negative, *_ = _state_values(state, lora_file)
        if not positive and result["images"]:
            positive = result["images"][0].get("prompt", "")
            negative = result["images"][0].get("negativePrompt", "")
        return io.NodeOutput(
            ", ".join(entry.get("keywords") or []), positive, negative,
            entry.get("model_name") or "", entry.get("base_model") or "",
            entry.get("model_url") or "", result["hash"])

    @classmethod
    def fingerprint_inputs(cls, lora_file: str = "", run_mode: str = RUN_MANUAL, finder_state: str = "{}", **kwargs):
        # Manual values come from the panel state, so state changes must
        # re-run downstream; On Execute must not serve stale lookups.
        return float("nan") if run_mode == RUN_ON_EXECUTE else (lora_file, finder_state)
