"""Unit tests for nodes/image/mega_plot.py.

Sampling internals are monkeypatched (as in test_xyz_plot_generate.py);
these tests pin axis parsing, cell setting resolution, label/plot
outputs and validation. Plot composition runs for real via PIL.
"""

import numpy as np
import pytest
import torch
from conftest import mod

mega = mod("nodes.image.mega_plot")


def test_parse_axis_prompt():
    axis_type, values, labels = mega.parse_axis(
        {"axis_y": "prompt", "values": "subject: sitting cat, symmetrical\nred van"}, "axis_y")
    assert axis_type == "prompt"
    assert values == ["subject: sitting cat, symmetrical", "red van"]
    assert labels == ["sitting cat", "red van"]


def test_parse_axis_numeric_and_names():
    assert mega.parse_axis({"axis_x": "cfg", "values": "2, 3.5"}, "axis_x") == ("cfg", [2.0, 3.5], ["2", "3.5"])
    assert mega.parse_axis({"axis_x": "seed", "values": "1 2"}, "axis_x") == ("seed", [1, 2], ["1", "2"])
    assert mega.parse_axis({"axis_x": "sampler", "values": "er_sde, euler"}, "axis_x")[1] == ["er_sde", "euler"]


def test_parse_axis_validation():
    with pytest.raises(ValueError, match="Unknown sampler"):
        mega.parse_axis({"axis_x": "sampler", "values": "nope"}, "axis_x")
    with pytest.raises(ValueError, match="Denoise values"):
        mega.parse_axis({"axis_x": "denoise", "values": "1.5"}, "axis_x")
    with pytest.raises(ValueError, match="no values"):
        mega.parse_axis({"axis_x": "steps", "values": " "}, "axis_x")
    with pytest.raises(ValueError, match="missing"):
        mega.parse_axis(None, "axis_x")


def _fake_execute(monkeypatch, unbox, **overrides):
    calls = []
    encoded = []

    def fake_encode(clip, text):
        encoded.append(text)
        return ("cond", text)

    def fake_sample(model, positive, negative, latent, **kwargs):
        calls.append((model, positive[1], kwargs))
        return np.full((1, 16, 16, 3), 0.5, dtype=np.float32)

    monkeypatch.setattr(mega, "_encode_prompt", fake_encode)
    monkeypatch.setattr(mega, "_load_lora", lambda name: ("lora", None))
    monkeypatch.setattr(mega, "_apply_slg", lambda model, *args: ("slg", model))
    monkeypatch.setattr(mega, "_model_for_strength", lambda model, lora, meta, strength: (model, strength))
    monkeypatch.setattr(mega, "_sample_latent", fake_sample)
    monkeypatch.setattr(mega, "_decode_latent", lambda vae, samples: torch.from_numpy(samples).clone())

    kwargs = dict(
        model="base", clip="clip", vae="vae",
        latent={"samples": torch.zeros(1, 4, 2, 2)},
        axis_x={"axis_x": "cfg", "values": "2, 4"},
        axis_y={"axis_y": "prompt", "values": "sitting cat\nred van"},
        prompt_prefix="pictogram of",
        prompt_suffix="black on white",
        lora_name="stylo/test.safetensors",
        lora_strength=0.9,
        seed=7, steps=10, cfg=3.0,
        sampler_name="er_sde", scheduler="simple", denoise=1.0,
        title="Test plot",
    )
    kwargs.update(overrides)
    result = unbox(mega.HondaMegaPlot.execute(**kwargs))
    return result, calls, encoded


def test_execute_grid_settings_and_outputs(unbox, monkeypatch):
    (plot, images, column_labels, row_labels), calls, encoded = _fake_execute(monkeypatch, unbox)
    # Row-major: prompt rows, CFG columns; base settings elsewhere.
    assert [(prompt, kwargs["cfg"], kwargs["seed"], kwargs["steps"]) for _, prompt, kwargs in calls] == [
        ("pictogram of sitting cat black on white", 2.0, 7, 10),
        ("pictogram of sitting cat black on white", 4.0, 7, 10),
        ("pictogram of red van black on white", 2.0, 7, 10),
        ("pictogram of red van black on white", 4.0, 7, 10),
    ]
    # SLG model + base LoRA strength for every cell.
    assert all(model == (("slg", "base"), 0.9) for model, _, _ in calls)
    # Progress offsets accumulate steps per cell.
    assert [kwargs["progress_offset"] for _, _, kwargs in calls] == [0, 10, 20, 30]
    assert tuple(images.shape) == (4, 16, 16, 3)
    assert plot.shape[0] == 1 and plot.shape[3] == 3
    assert plot.shape[1] > 32 and plot.shape[2] > 32  # labels/title add space
    assert column_labels == "2\n4"
    assert row_labels == "sitting cat\nred van"
    # Negative encoded once, each distinct prompt once.
    assert encoded.count("") == 1


def test_execute_seed_axis_and_duplicate_axis(unbox, monkeypatch):
    (_, _, column_labels, _), calls, _ = _fake_execute(
        monkeypatch, unbox,
        axis_x={"axis_x": "seed", "values": "11, 22"},
        axis_y={"axis_y": "steps", "values": "5, 10"},
        prompt="a cat",
    )
    assert [(kwargs["seed"], kwargs["steps"], kwargs["progress_offset"]) for _, _, kwargs in calls] == [
        (11, 5, 0), (22, 5, 5), (11, 10, 10), (22, 10, 20),
    ]
    assert column_labels == "11\n22"
    with pytest.raises(ValueError, match="Both axes"):
        _fake_execute(
            monkeypatch, unbox,
            axis_x={"axis_x": "seed", "values": "1"},
            axis_y={"axis_y": "seed", "values": "2"},
        )


def test_axis_lora_strength_overrides_base(unbox, monkeypatch):
    # The base LoRA Strength field must not override axis values: with
    # LoRA strength on an axis, each cell uses its axis value.
    (_, _, column_labels, _), calls, _ = _fake_execute(
        monkeypatch, unbox,
        axis_x={"axis_x": "lora_strength", "values": "0.1, 0.2, 0.4, 0.6, 0.8, 1"},
        axis_y={"axis_y": "prompt", "values": "sitting cat"},
        lora_strength=1.0,
    )
    assert [model[1] for model, _, _ in calls] == [0.1, 0.2, 0.4, 0.6, 0.8, 1.0]
    assert column_labels == "0.1\n0.2\n0.4\n0.6\n0.8\n1"


def test_parse_axis_model():
    assert mega.parse_axis({"axis_x": "model", "values": "MOSS Base\nMOSS SFT"}, "axis_x") == (
        "model", [0, 1], ["MOSS Base", "MOSS SFT"])
    with pytest.raises(ValueError, match="at most two"):
        mega.parse_axis({"axis_x": "model", "values": "A\nB\nC"}, "axis_x")


def test_execute_model_axis_side_by_side(unbox, monkeypatch):
    (_, _, column_labels, row_labels), calls, _ = _fake_execute(
        monkeypatch, unbox,
        model="base-model", model_2="sft-model",
        axis_x={"axis_x": "model", "values": "MOSS Base\nMOSS SFT"},
        axis_y={"axis_y": "prompt", "values": "sitting cat\nred van"},
        lora_strength=0.6,
    )
    # Row-major: each prompt generated by both models at the base LoRA strength.
    assert [model for model, _, _ in calls] == [
        (("slg", "base-model"), 0.6), (("slg", "sft-model"), 0.6),
        (("slg", "base-model"), 0.6), (("slg", "sft-model"), 0.6),
    ]
    assert column_labels == "MOSS Base\nMOSS SFT"
    assert row_labels == "sitting cat\nred van"
    with pytest.raises(ValueError, match="Model 2"):
        _fake_execute(
            monkeypatch, unbox,
            axis_x={"axis_x": "model", "values": "A\nB"},
            axis_y={"axis_y": "prompt", "values": "sitting cat"},
        )


def test_execute_prompts_input_overrides_prompt_axis(unbox, monkeypatch):
    # LLM-generated list with numbering replaces the prompt axis values.
    (_, _, _, row_labels), calls, _ = _fake_execute(
        monkeypatch, unbox,
        prompts_input="1. subject: sitting cat, symmetrical\n2) subject: red van, front view\n- subject: oak tree",
    )
    assert [prompt for _, prompt, _ in calls] == [
        "pictogram of subject: sitting cat, symmetrical black on white",
        "pictogram of subject: sitting cat, symmetrical black on white",
        "pictogram of subject: red van, front view black on white",
        "pictogram of subject: red van, front view black on white",
        "pictogram of subject: oak tree black on white",
        "pictogram of subject: oak tree black on white",
    ]
    assert row_labels == "sitting cat\nred van\noak tree"
    with pytest.raises(ValueError, match="neither axis"):
        _fake_execute(
            monkeypatch, unbox,
            axis_x={"axis_x": "seed", "values": "1"},
            axis_y={"axis_y": "cfg", "values": "3"},
            prompt="a cat",
            prompts_input="subject: sitting cat",
        )
