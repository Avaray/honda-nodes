"""
"XYZ Plot Generate" - Schema V3 node definition.

Generates every cell of an XYZ comparison grid inside a single node:
rows are prompts, columns are LoRA strengths, and all other settings
(seed, steps, CFG, sampler, scheduler, negative prompt, latent) stay
fixed so the comparison is fair. The output image batch plus row/column
label strings feed straight into the XYZ Plot composer node.

Without this node the same plot needs one sampler branch per cell
(16 branches for a 4x4 grid). Here the loop lives in Python instead of
the graph, replicating the SamplerCustomAdvanced + CFGGuider +
BasicScheduler + RandomNoise pipeline cell by cell.

The model input may already carry patches (for example
SkipLayerGuidanceDiTSimple); the LoRA is applied on a clone of it per
strength, so upstream model patches keep working.
"""

import logging
import re

import folder_paths
import numpy as np
import torch
from comfy_api.latest import io

try:
    import comfy.samplers

    _SAMPLER_NAMES = list(comfy.samplers.SAMPLER_NAMES)
    _SCHEDULER_NAMES = list(comfy.samplers.SCHEDULER_NAMES)
except Exception:  # Outside ComfyUI (unit tests): fall back to common names.
    _SAMPLER_NAMES = ["euler", "euler_ancestral", "heun", "dpmpp_2m", "dpmpp_2m_sde", "dpmpp_3m_sde", "er_sde", "uni_pc", "ddim"]
    _SCHEDULER_NAMES = ["simple", "normal", "karras", "exponential", "sgm_uniform", "beta", "linear_quadratic", "kl_optimal"]

_NO_LORA = "[none]"


def _lora_names() -> list[str]:
    get_list = getattr(folder_paths, "get_filename_list", None)
    names = list(get_list("loras")) if callable(get_list) else []
    return [_NO_LORA, *names]


def parse_prompts(text: str) -> list[str]:
    """One prompt per line; blank lines are ignored."""
    return [line.strip() for line in (text or "").splitlines() if line.strip()]


def parse_strengths(text: str) -> list[float]:
    """Parse LoRA strengths separated by commas, spaces or newlines."""
    parts = [p for p in re.split(r"[\s,;]+", (text or "").strip()) if p]
    if not parts:
        raise ValueError("[Honda XYZPlotGenerate] No LoRA strengths given, e.g. '0.6, 0.8, 1.0, 1.2'.")
    strengths = []
    for part in parts:
        try:
            strengths.append(float(part))
        except ValueError:
            raise ValueError(f"[Honda XYZPlotGenerate] Invalid LoRA strength {part!r}; use numbers like 0.6, 0.8, 1.0.") from None
    return strengths


def format_strength(strength: float) -> str:
    return f"{strength:g}"


def derive_row_label(prompt: str) -> str:
    """Short label from a prompt: its subject phrase, truncated."""
    label = prompt.strip()
    if label.lower().startswith("subject:"):
        label = label[len("subject:"):].strip()
    label = re.split(r"[,;]", label, maxsplit=1)[0].strip()
    if len(label) > 48:
        label = label[:45].rstrip() + "..."
    return label or prompt.strip()[:48]


def _encode_prompt(clip, text: str):
    if clip is None:
        raise RuntimeError("[Honda XYZPlotGenerate] clip input is invalid: None")
    tokens = clip.tokenize(text)
    return clip.encode_from_tokens_scheduled(tokens)


def _load_lora(lora_name: str):
    if not lora_name or lora_name == _NO_LORA:
        return None, None
    import comfy.utils

    lora_path = folder_paths.get_full_path_or_raise("loras", lora_name)
    return comfy.utils.load_torch_file(lora_path, safe_load=True, return_metadata=True)


def _model_for_strength(model, lora, lora_metadata, strength: float):
    if lora is None or strength == 0:
        return model
    import comfy.sd

    model_lora, _ = comfy.sd.load_lora_for_models(model, None, lora, strength, 0, lora_metadata=lora_metadata)
    return model_lora


def _sample_latent(model, positive, negative, latent, seed, steps, cfg, sampler_name, scheduler, denoise, progress_bar=None, progress_offset=0):
    """One cell, replicating BasicScheduler + CFGGuider + SamplerCustomAdvanced."""
    import comfy.sample
    import comfy.samplers
    import comfy.utils

    latent_image = latent["samples"]
    latent_image = comfy.sample.fix_empty_latent_channels(
        model, latent_image,
        latent.get("downscale_ratio_spacial", None),
        latent.get("downscale_ratio_temporal", None),
    )

    # BasicScheduler sigmas.
    total_steps = steps
    if denoise < 1.0:
        if denoise <= 0.0:
            return latent_image
        total_steps = int(steps / denoise)
    sigmas = comfy.samplers.calculate_sigmas(model.get_model_object("model_sampling"), scheduler, total_steps).cpu()
    sigmas = sigmas[-(steps + 1):]

    guider = comfy.samplers.CFGGuider(model)
    guider.set_conds(positive, negative)
    guider.set_cfg(cfg)

    batch_inds = latent.get("batch_index")
    noise = comfy.sample.prepare_noise(latent_image, seed, batch_inds)
    noise_mask = latent.get("noise_mask")

    # One progress bar for the whole grid. latent_preview.prepare_callback
    # would create a second, per-cell bar writing to the same node entry,
    # which makes the UI total progress fight between cell and grid values.
    previewer = None
    try:
        import latent_preview

        previewer = latent_preview.get_previewer(model.load_device, model.model.latent_format)
    except Exception:
        previewer = None

    def callback(step, x0, x, total_steps):
        if progress_bar is None:
            return
        preview_bytes = None
        if previewer is not None:
            preview_latent = x0.tensors[0] if getattr(x0, "is_nested", False) else x0
            preview_bytes = previewer.decode_latent_to_preview_image("JPEG", preview_latent)
        progress_bar.update_absolute(progress_offset + step + 1, preview=preview_bytes)
    disable_pbar = not comfy.utils.PROGRESS_BAR_ENABLED

    sampler = comfy.samplers.sampler_object(sampler_name)
    samples = guider.sample(
        noise, latent_image, sampler, sigmas,
        denoise_mask=noise_mask, callback=callback, disable_pbar=disable_pbar, seed=seed,
    )
    return samples.to(comfy.model_management.intermediate_device())


def _decode_latent(vae, samples):
    latent = samples
    if getattr(latent, "is_nested", False):
        latent = latent.unbind()[0]
    images = vae.decode(latent)
    if len(images.shape) == 5:  # Combine batches, as VAEDecode does.
        images = images.reshape(-1, images.shape[-3], images.shape[-2], images.shape[-1])
    return images


def _cat_images(tensors):
    try:
        return torch.cat(tensors, dim=0)
    except Exception:
        # conftest FakeTensor fallback (no torch.cat)
        array = np.concatenate([t.numpy() for t in tensors], axis=0)
        return torch.from_numpy(array)


class HondaXYZPlotGenerate(io.ComfyNode):
    @classmethod
    def define_schema(cls) -> io.Schema:
        return io.Schema(
            node_id="Honda_XYZPlotGenerate",
            display_name="📊 XYZ Plot Generate",
            category="⚡️ Honda Nodes/🖼 Image",
            description="Generates all cells of an XYZ comparison grid in one node: rows are prompts (one per line), columns are LoRA strengths. Seed and sampling settings stay fixed for a fair comparison. Connect the image batch and label outputs to the XYZ Plot node.",
            inputs=[
                io.Model.Input("model", display_name="Model", tooltip="Diffusion model. Model patches applied upstream (e.g. Skip Layer Guidance) keep working; the LoRA is applied on a clone per strength."),
                io.Clip.Input("clip", display_name="CLIP"),
                io.Vae.Input("vae", display_name="VAE"),
                io.Latent.Input("latent", display_name="Latent", tooltip="Empty latent defining the image size. Batch size must be 1; the same latent and seed are reused for every cell."),
                io.Combo.Input("lora_name", options=_lora_names(), default=_NO_LORA, display_name="LoRA", tooltip="LoRA whose strength varies across columns. [none] generates without a LoRA (strengths still label the columns)."),
                io.String.Input("lora_strengths", default="0.6, 0.8, 1.0, 1.2", display_name="LoRA Strengths", tooltip="Column values, separated by commas or spaces, e.g. '0.6, 0.8, 1.0, 1.2'."),
                io.String.Input("prompts", default="", multiline=True, display_name="Prompts (one per line)", tooltip="Row prompts, one per line. Each prompt is generated at every LoRA strength."),
                io.String.Input("row_labels", default="", multiline=True, display_name="Row Labels", tooltip="Optional short row labels, one per line, matching the prompts. Leave empty to derive labels from the prompts."),
                io.String.Input("negative_prompt", default="", multiline=True, display_name="Negative Prompt"),
                io.Int.Input("seed", default=123456, min=0, max=0xFFFFFFFFFFFFFFFF, control_after_generate=True, display_name="Seed", tooltip="Fixed seed reused for every cell, so only the prompt and LoRA strength differ."),
                io.Int.Input("steps", default=30, min=1, max=10000, display_name="Steps"),
                io.Float.Input("cfg", default=3.0, min=0.0, max=100.0, step=0.1, round=0.01, display_name="CFG"),
                io.Combo.Input("sampler_name", options=_SAMPLER_NAMES, default="er_sde" if "er_sde" in _SAMPLER_NAMES else _SAMPLER_NAMES[0], display_name="Sampler"),
                io.Combo.Input("scheduler", options=_SCHEDULER_NAMES, default="simple" if "simple" in _SCHEDULER_NAMES else _SCHEDULER_NAMES[0], display_name="Scheduler"),
                io.Float.Input("denoise", default=1.0, min=0.0, max=1.0, step=0.01, display_name="Denoise"),
            ],
            outputs=[
                io.Image.Output(display_name="Images"),
                io.String.Output(display_name="Column Labels"),
                io.String.Output(display_name="Row Labels"),
            ],
        )

    @classmethod
    def execute(
        cls,
        model,
        clip,
        vae,
        latent,
        lora_name: str = _NO_LORA,
        lora_strengths: str = "0.6, 0.8, 1.0, 1.2",
        prompts: str = "",
        row_labels: str = "",
        negative_prompt: str = "",
        seed: int = 123456,
        steps: int = 30,
        cfg: float = 3.0,
        sampler_name: str = "er_sde",
        scheduler: str = "simple",
        denoise: float = 1.0,
    ) -> io.NodeOutput:
        prompt_list = parse_prompts(prompts)
        if not prompt_list:
            raise ValueError("[Honda XYZPlotGenerate] No prompts given: add at least one prompt, one per line.")
        strengths = parse_strengths(lora_strengths)

        labels = [line.strip() for line in (row_labels or "").splitlines() if line.strip()]
        if labels and len(labels) != len(prompt_list):
            raise ValueError(f"[Honda XYZPlotGenerate] Expected {len(prompt_list)} row labels (one per prompt) or none, got {len(labels)}.")
        if not labels:
            labels = [derive_row_label(prompt) for prompt in prompt_list]

        samples = latent.get("samples") if isinstance(latent, dict) else None
        if samples is not None and len(samples.shape) > 0 and samples.shape[0] != 1:
            raise ValueError(f"[Honda XYZPlotGenerate] Latent batch size must be 1, got {samples.shape[0]}. The grid itself provides the batch.")

        lora, lora_metadata = _load_lora(lora_name)
        negative = _encode_prompt(clip, negative_prompt or "")
        positives = [_encode_prompt(clip, prompt) for prompt in prompt_list]
        models = [_model_for_strength(model, lora, lora_metadata, strength) for strength in strengths]

        try:
            import comfy.model_management
            import comfy.utils

            # Step-based progress across all cells, so the bar moves from
            # the first sampling step instead of after the first cell.
            progress = comfy.utils.ProgressBar(len(prompt_list) * len(strengths) * steps)
        except Exception:
            comfy = None
            progress = None

        images = []
        cell_index = 0
        for positive in positives:
            for strength, cell_model in zip(strengths, models, strict=True):
                logging.info("[Honda XYZPlotGenerate] cell %d/%d: lora_strength=%s", cell_index + 1, len(positives) * len(models), strength)
                if comfy is not None:
                    comfy.model_management.throw_exception_if_processing_interrupted()
                cell_latent = dict(latent)
                sampled = _sample_latent(
                    cell_model, positive, negative, cell_latent,
                    seed=seed, steps=steps, cfg=cfg,
                    sampler_name=sampler_name, scheduler=scheduler, denoise=denoise,
                    progress_bar=progress, progress_offset=cell_index * steps,
                )
                images.append(_decode_latent(vae, sampled))
                cell_index += 1

        column_labels = "\n".join(format_strength(strength) for strength in strengths)
        return io.NodeOutput(_cat_images(images), column_labels, "\n".join(labels))
