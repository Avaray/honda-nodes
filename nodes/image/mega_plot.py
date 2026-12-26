"""
"Mega Plot" - Schema V3 node definition.

The all-in-one XYZ comparison node: generation and plot composition in
a single node, with the whole configuration in one place. The X and Y
axes each pick a parameter type (prompt, LoRA strength, seed, steps,
CFG, sampler, scheduler, denoise) and its values; every other setting
stays at its base value, so cells differ only by the two axis values.
Built-in Skip Layer Guidance and a prompt prefix/suffix keep common
workflows free of extra nodes.

The simpler XYZ Plot (compose only) and XYZ Plot Generate (prompts x
LoRA strengths) nodes remain for workflows that prefer them; Mega Plot
reuses their generation and composition cores.
"""

import logging
import re

import numpy as np
import torch
from comfy_api.latest import io

from .xyz_plot import _tensor_to_pil_images, compose_xyz_plot
from .xyz_plot_generate import (
    _SAMPLER_NAMES,
    _SCHEDULER_NAMES,
    _cat_images,
    _decode_latent,
    _encode_prompt,
    _load_lora,
    _lora_names,
    _model_for_strength,
    _sample_latent,
    derive_row_label,
    format_strength,
    parse_prompts,
)

AXIS_LABELS = {
    "prompt": "Prompt",
    "model": "Model",
    "lora_strength": "LoRA strength",
    "seed": "Seed",
    "steps": "Steps",
    "cfg": "CFG",
    "sampler": "Sampler",
    "scheduler": "Scheduler",
    "denoise": "Denoise",
}

_AXIS_DEFAULT_VALUES = {
    "prompt": "a sitting cat\na red van",
    "model": "Model 1\nModel 2",
    "lora_strength": "0.6, 0.8, 1.0, 1.2",
    "seed": "1, 2, 3",
    "steps": "20, 30, 40",
    "cfg": "2, 3, 4",
    "sampler": "er_sde, euler",
    "scheduler": "simple, normal",
    "denoise": "0.7, 0.85, 1.0",
}


def _split_values(text: str) -> list[str]:
    return [part for part in re.split(r"[\s,;]+", (text or "").strip()) if part]


def parse_axis(axis, axis_id: str):
    """Parse a DynamicCombo axis value into (type, values, labels)."""
    if not isinstance(axis, dict) or axis_id not in axis:
        raise ValueError(f"[Honda MegaPlot] Axis {axis_id} is missing its type selection.")
    axis_type = axis[axis_id]
    raw = axis.get("values", "")
    if axis_type not in AXIS_LABELS:
        raise ValueError(f"[Honda MegaPlot] Unknown axis type {axis_type!r}.")

    if axis_type == "model":
        labels = [line.strip() for line in (raw or "").splitlines() if line.strip()]
        if not labels:
            raise ValueError(f"[Honda MegaPlot] Axis {axis_id} (Model): add one label per line, e.g. 'Base' and 'SFT'.")
        if len(labels) > 2:
            raise ValueError("[Honda MegaPlot] The Model axis supports at most two models: the Model and Model 2 inputs, one label per line.")
        return axis_type, list(range(len(labels))), labels

    if axis_type == "prompt":
        values = parse_prompts(raw)
        if not values:
            raise ValueError(f"[Honda MegaPlot] Axis {axis_id}: add at least one prompt, one per line.")
        return axis_type, values, [derive_row_label(value) for value in values]

    parts = _split_values(raw)
    if not parts:
        raise ValueError(f"[Honda MegaPlot] Axis {axis_id} ({AXIS_LABELS[axis_type]}): no values given.")

    if axis_type in ("sampler", "scheduler"):
        known = _SAMPLER_NAMES if axis_type == "sampler" else _SCHEDULER_NAMES
        unknown = [part for part in parts if part not in known]
        if unknown:
            raise ValueError(f"[Honda MegaPlot] Unknown {axis_type} name(s): {', '.join(unknown)}. Available: {', '.join(known)}")
        return axis_type, parts, list(parts)

    values = []
    for part in parts:
        try:
            value = int(part) if axis_type in ("seed", "steps") else float(part)
        except ValueError:
            raise ValueError(f"[Honda MegaPlot] Invalid {AXIS_LABELS[axis_type]} value {part!r} on axis {axis_id}.") from None
        if axis_type == "seed" and value < 0:
            raise ValueError("[Honda MegaPlot] Seed values must be >= 0.")
        if axis_type == "steps" and value < 1:
            raise ValueError("[Honda MegaPlot] Steps values must be >= 1.")
        if axis_type == "cfg" and value < 0:
            raise ValueError("[Honda MegaPlot] CFG values must be >= 0.")
        if axis_type == "denoise" and not 0.0 <= value <= 1.0:
            raise ValueError("[Honda MegaPlot] Denoise values must be between 0 and 1.")
        values.append(value)
    labels = [format_strength(value) if isinstance(value, float) else str(value) for value in values]
    return axis_type, values, labels


def _apply_slg(model, single_layers: str, double_layers: str, start_percent: float, end_percent: float):
    """Skip Layer Guidance (DiT, simple variant), as SkipLayerGuidanceDiTSimple."""
    single = [int(i) for i in re.findall(r"\d+", single_layers or "")]
    double = [int(i) for i in re.findall(r"\d+", double_layers or "")]
    if not single and not double:
        return model

    import comfy.model_patcher
    import comfy.samplers

    def skip(args, extra_args):
        return args

    model_sampling = model.get_model_object("model_sampling")
    sigma_start = model_sampling.percent_to_sigma(start_percent)
    sigma_end = model_sampling.percent_to_sigma(end_percent)

    def calc_cond_batch_function(args):
        x = args["input"]
        inner_model = args["model"]
        conds = args["conds"]
        sigma = args["sigma"]
        model_options = args["model_options"]
        slg_model_options = model_options.copy()
        for layer in double:
            slg_model_options = comfy.model_patcher.set_model_options_patch_replace(slg_model_options, skip, "dit", "double_block", layer)
        for layer in single:
            slg_model_options = comfy.model_patcher.set_model_options_patch_replace(slg_model_options, skip, "dit", "single_block", layer)
        cond, uncond = conds
        sigma_ = sigma[0].item()
        if sigma_ >= sigma_end and sigma_ <= sigma_start and uncond is not None:
            cond_out, _ = comfy.samplers.calc_cond_batch(inner_model, [cond, None], x, sigma, model_options)
            _, uncond_out = comfy.samplers.calc_cond_batch(inner_model, [None, uncond], x, sigma, slg_model_options)
            return [cond_out, uncond_out]
        return comfy.samplers.calc_cond_batch(inner_model, conds, x, sigma, model_options)

    patched = model.clone()
    patched.set_model_sampler_calc_cond_batch_function(calc_cond_batch_function)
    return patched


def _axis_input(axis_id: str, display_name: str, first_type: str):
    types = [first_type, *[t for t in AXIS_LABELS if t != first_type]]
    return io.DynamicCombo.Input(
        axis_id,
        display_name=display_name,
        tooltip="Parameter varied along this axis, and its values (prompts one per line; other values separated by commas).",
        options=[
            io.DynamicCombo.Option(axis_type, [
                io.String.Input("values", default=_AXIS_DEFAULT_VALUES[axis_type], multiline=True, display_name=f"{AXIS_LABELS[axis_type]} Values"),
            ])
            for axis_type in types
        ],
    )


class HondaMegaPlot(io.ComfyNode):
    @classmethod
    def define_schema(cls) -> io.Schema:
        return io.Schema(
            node_id="Honda_MegaPlot",
            display_name="📊 Mega Plot",
            category="⚡️ Honda Nodes/🖼 Image",
            description="All-in-one XYZ comparison plot: pick a parameter type and values for the X and Y axes (prompt, model, LoRA strength, seed, steps, CFG, sampler, scheduler, denoise), keep every other setting fixed, and get the labelled plot plus the cell image batch. Includes optional Skip Layer Guidance and prompt prefix/suffix.",
            inputs=[
                io.Model.Input("model", display_name="Model", tooltip="Diffusion model. Upstream model patches keep working; LoRA and SLG are applied on clones."),
                io.Model.Input("model_2", display_name="Model 2", optional=True, tooltip="Second diffusion model, used when an axis varies the model (second label line)."),
                io.Clip.Input("clip", display_name="CLIP"),
                io.Vae.Input("vae", display_name="VAE"),
                io.Latent.Input("latent", display_name="Latent", tooltip="Empty latent defining the image size. Batch size must be 1."),
                io.String.Input("prompts_input", display_name="Prompts Input", optional=True, force_input=True, tooltip="Optional prompts from another node (one per line), e.g. generated by TextGenerate. When connected, they replace the values of the prompt axis."),
                _axis_input("axis_x", "Axis X (columns)", "lora_strength"),
                _axis_input("axis_y", "Axis Y (rows)", "prompt"),
                io.String.Input("prompt", default="", multiline=True, display_name="Base Prompt", tooltip="Used only when neither axis varies the prompt; axis prompts override it."),
                io.String.Input("negative_prompt", default="", multiline=True, display_name="Negative Prompt"),
                io.String.Input("prompt_prefix", default="", multiline=True, display_name="Prompt Prefix", tooltip="Added before every prompt, so axis prompts can stay short subjects."),
                io.String.Input("prompt_suffix", default="", multiline=True, display_name="Prompt Suffix", tooltip="Added after every prompt."),
                io.Combo.Input("lora_name", options=_lora_names(), default="[none]", display_name="LoRA"),
                io.Float.Input("lora_strength", default=1.0, min=-100.0, max=100.0, step=0.01, display_name="Base LoRA Strength", tooltip="Used only when neither axis varies LoRA strength; axis values override it per cell."),
                io.Int.Input("seed", default=123456, min=0, max=0xFFFFFFFFFFFFFFFF, control_after_generate=True, display_name="Base Seed", tooltip="Used only when neither axis varies the seed; axis values override it per cell."),
                io.Int.Input("steps", default=30, min=1, max=10000, display_name="Base Steps", tooltip="Used only when neither axis varies steps; axis values override it per cell."),
                io.Float.Input("cfg", default=3.0, min=0.0, max=100.0, step=0.1, round=0.01, display_name="Base CFG", tooltip="Used only when neither axis varies CFG; axis values override it per cell."),
                io.Combo.Input("sampler_name", options=_SAMPLER_NAMES, default="er_sde" if "er_sde" in _SAMPLER_NAMES else _SAMPLER_NAMES[0], display_name="Base Sampler", tooltip="Used only when neither axis varies the sampler; axis values override it per cell."),
                io.Combo.Input("scheduler", options=_SCHEDULER_NAMES, default="simple" if "simple" in _SCHEDULER_NAMES else _SCHEDULER_NAMES[0], display_name="Base Scheduler", tooltip="Used only when neither axis varies the scheduler; axis values override it per cell."),
                io.Float.Input("denoise", default=1.0, min=0.0, max=1.0, step=0.01, display_name="Base Denoise", tooltip="Used only when neither axis varies denoise; axis values override it per cell."),
                io.String.Input("slg_single_layers", default="", display_name="SLG Single Layers", tooltip="Skip Layer Guidance single-block layers, e.g. '22' for MOSS-Image. Empty disables SLG.", advanced=True),
                io.String.Input("slg_double_layers", default="", display_name="SLG Double Layers", advanced=True),
                io.Float.Input("slg_start_percent", default=0.0, min=0.0, max=1.0, step=0.001, display_name="SLG Start %", advanced=True),
                io.Float.Input("slg_end_percent", default=0.5, min=0.0, max=1.0, step=0.001, display_name="SLG End %", advanced=True),
                io.String.Input("title", default="", display_name="Plot Title", advanced=True),
                io.Int.Input("cell_width", default=0, min=0, max=8192, display_name="Cell Width (px)", tooltip="0 keeps the original image size.", advanced=True),
                io.Int.Input("font_size", default=0, min=0, max=512, display_name="Font Size", tooltip="0 chooses automatically from the cell width.", advanced=True),
                io.Int.Input("gap", default=8, min=0, max=256, display_name="Gap (px)", advanced=True),
                io.Int.Input("padding", default=16, min=0, max=512, display_name="Padding (px)", advanced=True),
                io.String.Input("background_color", default="#111111", display_name="Background Color", advanced=True),
                io.String.Input("text_color", default="#FFFFFF", display_name="Text Color", advanced=True),
            ],
            outputs=[
                io.Image.Output(display_name="Plot"),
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
        model_2=None,
        prompts_input: str | None = None,
        axis_x=None,
        axis_y=None,
        prompt: str = "",
        negative_prompt: str = "",
        prompt_prefix: str = "",
        prompt_suffix: str = "",
        lora_name: str = "[none]",
        lora_strength: float = 1.0,
        seed: int = 123456,
        steps: int = 30,
        cfg: float = 3.0,
        sampler_name: str = "er_sde",
        scheduler: str = "simple",
        denoise: float = 1.0,
        slg_single_layers: str = "",
        slg_double_layers: str = "",
        slg_start_percent: float = 0.0,
        slg_end_percent: float = 0.5,
        title: str = "",
        cell_width: int = 0,
        font_size: int = 0,
        gap: int = 8,
        padding: int = 16,
        background_color: str = "#111111",
        text_color: str = "#FFFFFF",
    ) -> io.NodeOutput:
        x_type, x_values, x_labels = parse_axis(axis_x, "axis_x")
        y_type, y_values, y_labels = parse_axis(axis_y, "axis_y")
        if x_type == y_type:
            raise ValueError(f"[Honda MegaPlot] Both axes vary {AXIS_LABELS[x_type]}; pick two different parameter types.")

        if prompts_input and prompts_input.strip():
            generated = parse_prompts(prompts_input)
            if not generated:
                raise ValueError("[Honda MegaPlot] Prompts Input is connected but contains no prompts.")
            labels = [derive_row_label(value) for value in generated]
            if x_type == "prompt":
                x_values, x_labels = generated, labels
            elif y_type == "prompt":
                y_values, y_labels = generated, labels
            else:
                raise ValueError("[Honda MegaPlot] Prompts Input is connected but neither axis varies the prompt.")

        samples = latent.get("samples") if isinstance(latent, dict) else None
        if samples is not None and len(samples.shape) > 0 and samples.shape[0] != 1:
            raise ValueError(f"[Honda MegaPlot] Latent batch size must be 1, got {samples.shape[0]}. The grid itself provides the batch.")

        if (x_type == "model" and len(x_values) > 1 or y_type == "model" and len(y_values) > 1) and model_2 is None:
            raise ValueError("[Honda MegaPlot] The Model axis has two labels but nothing is connected to the Model 2 input.")

        base = {
            "model": 0,
            "prompt": prompt or "",
            "lora_strength": lora_strength,
            "seed": seed,
            "steps": steps,
            "cfg": cfg,
            "sampler": sampler_name,
            "scheduler": scheduler,
            "denoise": denoise,
        }

        def cell_settings(x_value, y_value):
            settings = dict(base)
            settings[y_type] = y_value
            settings[x_type] = x_value
            return settings

        def full_prompt(text: str) -> str:
            parts = [part.strip() for part in (prompt_prefix, text, prompt_suffix) if part and part.strip()]
            return " ".join(parts)

        lora, lora_metadata = _load_lora(lora_name)
        input_models = [model, model_2]
        slg_models = {}

        def slg_model_for(model_index: int):
            if model_index not in slg_models:
                slg_models[model_index] = _apply_slg(input_models[model_index], slg_single_layers, slg_double_layers, slg_start_percent, slg_end_percent)
            return slg_models[model_index]
        negative = _encode_prompt(clip, negative_prompt or "")

        positives = {}
        models = {}

        def positive_for(text: str):
            if text not in positives:
                positives[text] = _encode_prompt(clip, text)
            return positives[text]

        def model_for(model_index: int, strength: float):
            key = (model_index, strength)
            if key not in models:
                models[key] = _model_for_strength(slg_model_for(model_index), lora, lora_metadata, strength)
            return models[key]

        cells = [cell_settings(x_value, y_value) for y_value in y_values for x_value in x_values]

        try:
            import comfy.model_management
            import comfy.utils

            progress = comfy.utils.ProgressBar(sum(cell["steps"] for cell in cells))
        except Exception:
            comfy = None
            progress = None

        images = []
        progress_offset = 0
        for cell_index, settings in enumerate(cells):
            logging.info(
                "[Honda MegaPlot] cell %d/%d: %s=%s, %s=%s (lora_strength=%s, seed=%s, steps=%s, cfg=%s, sampler=%s, scheduler=%s, denoise=%s)",
                cell_index + 1, len(cells), AXIS_LABELS[y_type], settings[y_type], AXIS_LABELS[x_type], settings[x_type],
                settings["lora_strength"], settings["seed"], settings["steps"], settings["cfg"], settings["sampler"], settings["scheduler"], settings["denoise"],
            )
            if comfy is not None:
                comfy.model_management.throw_exception_if_processing_interrupted()
            sampled = _sample_latent(
                model_for(settings["model"], settings["lora_strength"]),
                positive_for(full_prompt(settings["prompt"])),
                negative,
                dict(latent),
                seed=settings["seed"],
                steps=settings["steps"],
                cfg=settings["cfg"],
                sampler_name=settings["sampler"],
                scheduler=settings["scheduler"],
                denoise=settings["denoise"],
                progress_bar=progress,
                progress_offset=progress_offset,
            )
            progress_offset += settings["steps"]
            images.append(_decode_latent(vae, sampled))

        images_batch = _cat_images(images)
        plot = compose_xyz_plot(
            _tensor_to_pil_images(images_batch),
            columns=len(x_values),
            column_labels=x_labels,
            row_labels=y_labels,
            title=title or "",
            column_axis_label=AXIS_LABELS[x_type],
            row_axis_label=AXIS_LABELS[y_type],
            order="row_major",
            cell_width=cell_width,
            font_size=font_size,
            gap=gap,
            padding=padding,
            background_color=background_color,
            text_color=text_color,
        )
        array = np.array(plot).astype(np.float32) / 255.0
        plot_tensor = torch.from_numpy(array).clone()[None,]
        return io.NodeOutput(plot_tensor, images_batch, "\n".join(x_labels), "\n".join(y_labels))
