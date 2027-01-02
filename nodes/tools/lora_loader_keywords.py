"""
"LoRA Loader + Keywords" - Schema V3 node definition.

Drop-in alternative to the official LoRA loader that also outputs the
LoRA's trained trigger keywords as text, ready to feed into a prompt.
Keywords come from CivitAI (looked up by the file's SHA-256) through the
Model Keywords Finder backend, so both nodes share one on-disk cache:
the first run of a LoRA may hash the file and query CivitAI, every later
run is instant and works offline. A failed lookup (offline, model not on
CivitAI, no trained words) yields an empty string and never fails the
workflow.
"""

import re

import folder_paths
from comfy_api.latest import io

from .model_keywords_finder import list_lora_files, lookup

# Everything that is not a word character or a hyphen becomes a space.
# Underscore and hyphen survive on purpose: they are part of many trigger
# words (HDA_Lingerie, moss_real, score_9, moto-retcom), so replacing
# them would break the very keywords this node exists to deliver.
_SPECIAL_CHARS = re.compile(r"[^\w-]+", re.UNICODE)
_WHITESPACE = re.compile(r"\s+")


def normalize_keywords(keywords) -> str:
    """CivitAI trainedWords -> one clean line of text.

    Entries are joined, newlines and special characters become spaces,
    runs of spaces collapse to one, and the result is trimmed. Underscore
    and hyphen are kept (see _SPECIAL_CHARS). Example:
    ["decarloxl, retro colors, 60s,", "HDA_Lingerie"] becomes
    "decarloxl retro colors 60s HDA_Lingerie".
    """
    text = " ".join(str(k) for k in (keywords or []))
    text = _SPECIAL_CHARS.sub(" ", text)
    return _WHITESPACE.sub(" ", text).strip()


def keywords_for_lora(lora_name: str) -> str:
    """Normalized trigger keywords for a LoRA file, "" on any failure.

    Uses the shared Model Keywords Finder cache; a CivitAI miss is cached
    as not-found there, so unknown LoRAs are not re-queried every run.
    """
    try:
        result = lookup(lora_name)
    except Exception:
        return ""
    return normalize_keywords(result["entry"].get("keywords"))


def _apply_lora(model, clip, lora_name: str, strength_model: float, strength_clip: float):
    if strength_model == 0 and (clip is None or strength_clip == 0):
        return model, clip
    import comfy.sd
    import comfy.utils

    lora_path = folder_paths.get_full_path_or_raise("loras", lora_name)
    lora, lora_metadata = comfy.utils.load_torch_file(lora_path, safe_load=True, return_metadata=True)
    return comfy.sd.load_lora_for_models(
        model, clip, lora, strength_model, strength_clip if clip is not None else 0,
        lora_metadata=lora_metadata)


class HondaLoraLoaderKeywords(io.ComfyNode):
    @classmethod
    def define_schema(cls) -> io.Schema:
        files = list_lora_files()
        return io.Schema(
            node_id="Honda_LoraLoaderKeywords",
            display_name="🛠️ LoRA Loader + Keywords",
            category="⚡️ Honda Nodes/🛠️ Tools",
            description="Alternative to the official LoRA loader that also outputs the LoRA's trained trigger keywords as text. Keywords are fetched from CivitAI by the file's SHA-256 and cached on disk (shared with Model Keywords Finder), so repeat runs are instant and offline. CLIP is optional, covering the model-only loader case in the same node. A failed keyword lookup outputs an empty string and never fails the workflow.",
            inputs=[
                io.Model.Input("model", display_name="Model"),
                io.Clip.Input("clip", display_name="CLIP", optional=True,
                              tooltip="Optional. Leave unconnected for model-only LoRA loading; Strength CLIP is then ignored."),
                io.Combo.Input("lora_name", options=files or [""], default=files[0] if files else "",
                               display_name="LoRA Name"),
                io.Float.Input("strength_model", default=1.0, min=-100.0, max=100.0, step=0.01,
                               display_name="Strength Model"),
                io.Float.Input("strength_clip", default=1.0, min=-100.0, max=100.0, step=0.01,
                               display_name="Strength CLIP"),
                io.Boolean.Input("fetch_keywords", default=True, display_name="Fetch Keywords",
                                 tooltip="Look the LoRA's SHA-256 up on CivitAI for its trained trigger keywords (cached on disk, shared with Model Keywords Finder). Off: Keywords output is always empty and no hashing or network happens."),
            ],
            outputs=[
                io.Model.Output(display_name="MODEL"),
                io.Clip.Output(display_name="CLIP"),
                io.String.Output(display_name="Keywords"),
            ],
        )

    @classmethod
    def execute(cls, model, clip=None, lora_name: str = "", strength_model: float = 1.0,
                strength_clip: float = 1.0, fetch_keywords: bool = True) -> io.NodeOutput:
        model_out, clip_out = _apply_lora(model, clip, lora_name, strength_model, strength_clip)
        keywords = keywords_for_lora(lora_name) if fetch_keywords and lora_name else ""
        return io.NodeOutput(model_out, clip_out, keywords)
