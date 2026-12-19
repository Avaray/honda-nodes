import json

def translate_metadata(meta_str: str, target_format: str) -> str:
    """
    Translates the structure of a metadata JSON string to match the target format
    (e.g., converting PngText <-> UserComment).
    Returns the modified JSON string, or the original if no changes were needed/possible.
    """
    meta_str = (meta_str or "").strip()
    if not meta_str or meta_str == "{}":
        return meta_str

    try:
        meta_dict = json.loads(meta_str)
    except json.JSONDecodeError:
        return meta_str

    if not isinstance(meta_dict, dict):
        return meta_str

    custom = meta_dict.get("custom", {})
    if not isinstance(custom, dict):
        return meta_str

    target_format = target_format.strip().lower()
    
    # We create a new custom dictionary to not mutate in place unexpectedly
    new_custom = dict(custom)
    changed = False
    
    if target_format == "png":
        # PNG stores text chunks in PngText. It does not use UserComment.
        if "UserComment" in new_custom:
            user_comment = new_custom.pop("UserComment")
            png_text = new_custom.get("PngText", {})
            if not isinstance(png_text, dict):
                png_text = {}
            else:
                png_text = dict(png_text)
                
            if isinstance(user_comment, dict):
                png_text.update(user_comment)
            else:
                png_text["UserComment"] = user_comment
                
            new_custom["PngText"] = png_text
            changed = True
            
    elif target_format in ("jpg", "jpeg", "webp"):
        # JPEG/WebP store everything in a single UserComment field.
        if "PngText" in new_custom:
            png_text = new_custom.pop("PngText")
            user_comment = new_custom.get("UserComment", {})
            if not isinstance(user_comment, dict):
                user_comment = {"original_comment": user_comment}
            else:
                user_comment = dict(user_comment)
                
            if isinstance(png_text, dict):
                user_comment.update(png_text)
            else:
                user_comment["PngText"] = png_text
                
            new_custom["UserComment"] = user_comment
            changed = True

    if changed:
        meta_dict["custom"] = new_custom
        return json.dumps(meta_dict, ensure_ascii=False)
        
    return meta_str


_IME_TOP_LEVEL_KEYS = frozenset({"exif", "custom"})


def sanitize_for_ime(meta_str: str, target_format: str) -> str:
    """
    Ensures the metadata JSON only contains keys that ime accepts ('exif', 'custom').
    Any unknown top-level keys are wrapped into custom.UserComment (jpg/webp) or
    custom.PngText (png) so they are preserved without causing ime to reject the payload.
    Also runs translate_metadata to fix PngText<->UserComment mismatches.
    Returns a clean JSON string, or empty string if nothing valid remains.
    """
    meta_str = (meta_str or "").strip()
    if not meta_str or meta_str in ("{}", ""):
        return ""

    try:
        meta_dict = json.loads(meta_str)
    except json.JSONDecodeError:
        return ""

    if not isinstance(meta_dict, dict) or not meta_dict:
        return ""

    unknown_keys = {k: v for k, v in meta_dict.items() if k not in _IME_TOP_LEVEL_KEYS}
    clean = {k: v for k, v in meta_dict.items() if k in _IME_TOP_LEVEL_KEYS}

    if unknown_keys:
        fmt = (target_format or "").strip().lower()
        custom = clean.get("custom", {})
        if not isinstance(custom, dict):
            custom = {}
        else:
            custom = dict(custom)

        if fmt == "png":
            png_text = custom.get("PngText", {})
            if not isinstance(png_text, dict):
                png_text = {}
            else:
                png_text = dict(png_text)
            for k, v in unknown_keys.items():
                if isinstance(v, (dict, list)):
                    png_text[k] = json.dumps(v, ensure_ascii=False)
                else:
                    png_text[k] = str(v)
            custom["PngText"] = png_text
        else:
            user_comment = custom.get("UserComment", {})
            if not isinstance(user_comment, dict):
                user_comment = {}
            else:
                user_comment = dict(user_comment)
            user_comment.update(unknown_keys)
            custom["UserComment"] = user_comment

        clean["custom"] = custom

    if not clean:
        return ""

    result = json.dumps(clean, ensure_ascii=False)
    # Also run structural translation (PngText <-> UserComment)
    return translate_metadata(result, target_format)


def delete_metadata_paths(data: dict, paths) -> dict:
    """Return a copy of ``data`` with the given dotted paths removed.

    Paths use dot notation ("custom.PngText.workflow"); missing paths are
    ignored. Empty parent dicts left behind are kept (ime treats them as
    absent), which keeps this a purely structural operation.
    """
    import copy

    result = copy.deepcopy(data) if isinstance(data, dict) else {}
    for path in paths or []:
        if not isinstance(path, str) or not path:
            continue
        parts = path.split(".")
        node = result
        for part in parts[:-1]:
            if not isinstance(node, dict) or part not in node:
                node = None
                break
            node = node[part]
        if isinstance(node, dict):
            node.pop(parts[-1], None)
    return result


def diff_metadata(a, b) -> dict:
    """Structural diff of two metadata values.

    Returns {"added": {path: new}, "removed": {path: old},
    "changed": {path: [old, new]}} with dot-notation paths. Dicts are
    compared recursively; everything else (including lists) is a leaf.
    """
    added: dict = {}
    removed: dict = {}
    changed: dict = {}

    def walk(old, new, path):
        if isinstance(old, dict) and isinstance(new, dict):
            for key in old:
                child = f"{path}.{key}" if path else key
                if key not in new:
                    removed[child] = old[key]
                else:
                    walk(old[key], new[key], child)
            for key in new:
                if key not in old:
                    child = f"{path}.{key}" if path else key
                    added[child] = new[key]
        elif old != new:
            changed[path] = [old, new]

    walk(a, b, "")
    return {"added": added, "removed": removed, "changed": changed}


def flatten_metadata(data, prefix: str = "") -> dict:
    """Flatten nested metadata into dot-notation paths -> leaf values."""
    flat: dict = {}
    if isinstance(data, dict):
        for key, value in data.items():
            child = f"{prefix}.{key}" if prefix else str(key)
            flat.update(flatten_metadata(value, child))
    else:
        flat[prefix] = data
    return flat


def file_signature(path: str) -> str:
    """State fingerprint of a file for node fingerprint_inputs hooks.

    Hashes path+size+mtime; a stable sentinel is returned for empty or
    missing paths so execute() can raise its usual errors afterwards.
    """
    import hashlib
    import os

    path = (path or "").strip()
    if not path:
        return "empty"
    try:
        st = os.stat(path)
        return hashlib.sha256(f"{path}|{st.st_size}|{st.st_mtime_ns}".encode()).hexdigest()
    except OSError:
        return f"missing:{path}"


def detect_format_from_file(path: str) -> str:
    """Safely detects image format from file magic bytes."""
    try:
        with open(path, "rb") as f:
            header = f.read(12)
            if header.startswith(b'\x89PNG\r\n\x1a\n'):
                return "png"
            if header.startswith(b'\xff\xd8\xff'):
                return "jpg"
            if header.startswith(b'RIFF') and len(header) >= 12 and header[8:12] == b'WEBP':
                return "webp"
    except Exception:
        pass
    return "unknown"
