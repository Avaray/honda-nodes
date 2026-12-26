"""Unit tests for nodes/image/xyz_plot_generate.py.

The ComfyUI sampling internals are monkeypatched: these tests pin the
grid logic (prompt x strength order, labels, validation), while the
actual sampling replicates SamplerCustomAdvanced and is verified live
in ComfyUI.
"""

import numpy as np
import pytest
import torch
from conftest import mod

gen = mod("nodes.image.xyz_plot_generate")


def test_parse_prompts():
    assert gen.parse_prompts("") == []
    assert gen.parse_prompts("cat\n\n van \n") == ["cat", "van"]


def test_parse_strengths():
    assert gen.parse_strengths("0.6, 0.8, 1.0, 1.2") == [0.6, 0.8, 1.0, 1.2]
    assert gen.parse_strengths("0.5\n1\n-0.25") == [0.5, 1.0, -0.25]
    with pytest.raises(ValueError, match="No LoRA strengths"):
        gen.parse_strengths("  ")
    with pytest.raises(ValueError, match="Invalid LoRA strength"):
        gen.parse_strengths("0.6, strong")


def test_format_strength():
    assert gen.format_strength(0.6) == "0.6"
    assert gen.format_strength(1.0) == "1"
    assert gen.format_strength(1.25) == "1.25"


def test_derive_row_label():
    assert gen.derive_row_label("subject: sitting cat, one pictogram cat, symmetrical") == "sitting cat"
    assert gen.derive_row_label("a red van") == "a red van"
    long_label = gen.derive_row_label("subject: " + "x" * 80)
    assert len(long_label) <= 48 and long_label.endswith("...")


def _fake_execute(monkeypatch, honda, unbox, **overrides):
    calls = []

    def fake_encode(clip, text):
        return ("cond", text)

    def fake_model(model, lora, metadata, strength):
        return ("model", strength)

    def fake_sample(model, positive, negative, latent, **kwargs):
        calls.append((positive[1], model[1], kwargs))
        # Encode prompt/strength into pixel values for order checks.
        value = len(calls) / 100.0
        return np.full((1, 4, 4, 3), value, dtype=np.float32)

    def fake_decode(vae, samples):
        return torch.from_numpy(samples).clone()

    monkeypatch.setattr(gen, "_encode_prompt", fake_encode)
    monkeypatch.setattr(gen, "_load_lora", lambda name: ("lora", None))
    monkeypatch.setattr(gen, "_model_for_strength", fake_model)
    monkeypatch.setattr(gen, "_sample_latent", fake_sample)
    monkeypatch.setattr(gen, "_decode_latent", fake_decode)

    kwargs = dict(
        model="base-model", clip="clip", vae="vae",
        latent={"samples": torch.zeros(1, 4, 2, 2)},
        lora_name="stylo/test.safetensors",
        lora_strengths="0.6, 1.0",
        prompts="subject: sitting cat, symmetrical\nsubject: red van, side view",
        row_labels="",
        negative_prompt="blurry",
        seed=42, steps=30, cfg=3.0,
        sampler_name="er_sde", scheduler="simple", denoise=1.0,
    )
    kwargs.update(overrides)
    result = unbox(gen.HondaXYZPlotGenerate.execute(**kwargs))
    return result, calls


def test_execute_grid_order_and_labels(honda, unbox, monkeypatch):
    (images, column_labels, row_labels), calls = _fake_execute(monkeypatch, honda, unbox)
    # Row-major: prompt 1 at both strengths, then prompt 2.
    assert [(prompt, strength) for prompt, strength, _ in calls] == [
        ("subject: sitting cat, symmetrical", 0.6),
        ("subject: sitting cat, symmetrical", 1.0),
        ("subject: red van, side view", 0.6),
        ("subject: red van, side view", 1.0),
    ]
    assert all(kwargs["seed"] == 42 for _, _, kwargs in calls)
    assert [kwargs["progress_offset"] for _, _, kwargs in calls] == [0, 30, 60, 90]
    assert tuple(images.shape) == (4, 4, 4, 3)
    assert column_labels == "0.6\n1"
    assert row_labels == "sitting cat\nred van"


def test_execute_explicit_row_labels(honda, unbox, monkeypatch):
    (_, _, row_labels), _ = _fake_execute(monkeypatch, honda, unbox, row_labels="Cat\nVan")
    assert row_labels == "Cat\nVan"


def test_execute_validation(honda, unbox, monkeypatch):
    with pytest.raises(ValueError, match="No prompts"):
        _fake_execute(monkeypatch, honda, unbox, prompts="  \n")
    with pytest.raises(ValueError, match="row labels"):
        _fake_execute(monkeypatch, honda, unbox, row_labels="only-one")
    with pytest.raises(ValueError, match="batch size must be 1"):
        _fake_execute(monkeypatch, honda, unbox, latent={"samples": torch.zeros(4, 4, 2, 2)})
