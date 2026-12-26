"""Unit tests for nodes/image/xyz_plot.py."""

import numpy as np
import pytest
import torch
from conftest import mod
from PIL import Image

xyz = mod("nodes.image.xyz_plot")

RED = (255, 0, 0)
GREEN = (0, 200, 0)
BLUE = (0, 0, 255)
YELLOW = (255, 255, 0)


def solid(color, size=(10, 8)):
    return Image.new("RGB", size, color)


def center_pixel(img, x, y):
    return img.convert("RGB").getpixel((x, y))


# --------------------------------------------------------------------------
# parse_labels
# --------------------------------------------------------------------------


def test_parse_labels():
    assert xyz.parse_labels("") == []
    assert xyz.parse_labels("  \n \n") == []
    assert xyz.parse_labels("0.6\n0.8\n1.0") == ["0.6", "0.8", "1.0"]
    assert xyz.parse_labels(" a \n b \n\n") == ["a", "b"]
    # An intentionally blank label in the middle is kept.
    assert xyz.parse_labels("a\n\nc") == ["a", "", "c"]


# --------------------------------------------------------------------------
# compose_xyz_plot layout
# --------------------------------------------------------------------------


def test_compose_without_labels_exact_size_and_order():
    images = [solid(RED), solid(GREEN), solid(BLUE), solid(YELLOW)]
    plot = xyz.compose_xyz_plot(images, columns=2, gap=4, padding=5)
    # width: 5 + 10 + 4 + 10 + 5; height: 5 + 8 + 4 + 8 + 5
    assert plot.size == (34, 30)
    # Row-major: red green / blue yellow, sampled at cell centers.
    assert center_pixel(plot, 10, 9) == RED
    assert center_pixel(plot, 24, 9) == GREEN
    assert center_pixel(plot, 10, 21) == BLUE
    assert center_pixel(plot, 24, 21) == YELLOW


def test_compose_column_major_order():
    images = [solid(RED), solid(GREEN), solid(BLUE), solid(YELLOW)]
    plot = xyz.compose_xyz_plot(images, columns=2, gap=4, padding=5, order="column_major")
    # Column-major: red blue / green yellow.
    assert center_pixel(plot, 10, 9) == RED
    assert center_pixel(plot, 24, 9) == BLUE
    assert center_pixel(plot, 10, 21) == GREEN
    assert center_pixel(plot, 24, 21) == YELLOW


def test_compose_incomplete_last_row_leaves_empty_cell():
    images = [solid(RED), solid(GREEN), solid(BLUE)]
    plot = xyz.compose_xyz_plot(images, columns=2, gap=4, padding=5, background_color="#111111")
    assert plot.size == (34, 30)
    assert center_pixel(plot, 24, 21) == (17, 17, 17)


def test_compose_labels_title_and_axes_grow_canvas():
    images = [solid(RED, (64, 64)), solid(GREEN, (64, 64)), solid(BLUE, (64, 64)), solid(YELLOW, (64, 64))]
    plain = xyz.compose_xyz_plot(images, columns=2, gap=4, padding=5)
    labelled = xyz.compose_xyz_plot(
        images, columns=2, gap=4, padding=5,
        column_labels=["0.6", "1.0"], row_labels=["cat", "van"],
        title="LoRA strength test", column_axis_label="LoRA strength", row_axis_label="Prompt",
    )
    assert labelled.width > plain.width  # row-label gutter
    assert labelled.height > plain.height  # title + axis + column header


def test_compose_label_count_mismatch_raises():
    images = [solid(RED), solid(GREEN), solid(BLUE), solid(YELLOW)]
    with pytest.raises(ValueError, match="column labels"):
        xyz.compose_xyz_plot(images, columns=2, column_labels=["only-one"])
    with pytest.raises(ValueError, match="row labels"):
        xyz.compose_xyz_plot(images, columns=2, row_labels=["a", "b", "c"])


def test_compose_validation():
    with pytest.raises(ValueError, match="empty"):
        xyz.compose_xyz_plot([], columns=2)
    with pytest.raises(ValueError, match="columns"):
        xyz.compose_xyz_plot([solid(RED)], columns=0)
    with pytest.raises(ValueError, match="exceeds"):
        xyz.compose_xyz_plot([solid(RED)], columns=2)
    with pytest.raises(ValueError, match="order"):
        xyz.compose_xyz_plot([solid(RED)], columns=1, order="diagonal")
    with pytest.raises(ValueError, match="hex color"):
        xyz.compose_xyz_plot([solid(RED)], columns=1, background_color="banana")


def test_compose_cell_width_scales_cells():
    images = [solid(RED, (100, 50)), solid(GREEN, (100, 50))]
    plot = xyz.compose_xyz_plot(images, columns=2, gap=0, padding=0, cell_width=40)
    assert plot.size == (80, 20)


def test_compose_mixed_sizes_centered_not_stretched():
    big = solid(RED, (20, 20))
    small = solid(GREEN, (10, 10))
    plot = xyz.compose_xyz_plot([big, small], columns=2, gap=0, padding=0, background_color="#000000")
    assert plot.size == (40, 20)
    # Small image is centered in its 20x20 cell: corner stays background.
    assert center_pixel(plot, 21, 1) == (0, 0, 0)
    assert center_pixel(plot, 30, 10) == GREEN


def test_compose_long_row_label_wraps_within_gutter_cap():
    images = [solid(RED, (128, 128)), solid(GREEN, (128, 128))]
    long_prompt = "a very long prompt describing a levitating person surrounded by healing signs and sparkles"
    plot = xyz.compose_xyz_plot(images, columns=1, gap=0, padding=0, row_labels=[long_prompt, "cat"])
    # Gutter is capped (<= 360 + label padding), so the plot stays bounded.
    assert plot.width <= 128 + 360 + 32
    assert plot.width > 128


def test_compose_light_background():
    plot = xyz.compose_xyz_plot([solid(RED)], columns=1, gap=0, padding=4,
                                background_color="#FFFFFF", text_color="#000000", title="T")
    assert center_pixel(plot, 1, 1) == (255, 255, 255)


# --------------------------------------------------------------------------
# Node execute()
# --------------------------------------------------------------------------


def _batch(images):
    tensors = []
    for img in images:
        arr = np.array(img).astype(np.float32) / 255.0
        tensors.append(torch.from_numpy(arr).clone()[None,])
    try:
        return torch.cat(tensors, dim=0)
    except Exception:
        # conftest FakeTensor fallback (no torch.cat)
        arr = np.concatenate([t.numpy() for t in tensors], axis=0)
        return type(tensors[0])(arr)


def test_execute_returns_plot_tensor_and_size(honda, unbox):
    cls = xyz.HondaXYZPlot
    batch = _batch([solid(RED, (32, 32)), solid(GREEN, (32, 32)),
                    solid(BLUE, (32, 32)), solid(YELLOW, (32, 32))])
    tensor, width, height = unbox(cls.execute(
        batch, columns=2, column_labels="0.6\n1.0", row_labels="cat\nvan",
        title="Test", column_axis_label="LoRA strength", row_axis_label="Prompt",
    ))
    assert tuple(tensor.shape) == (1, height, width, 3)
    assert width > 64 and height > 64  # labels/title add to the 2x2 grid


def test_execute_defaults(honda, unbox):
    cls = xyz.HondaXYZPlot
    batch = _batch([solid(RED, (16, 16))] * 4)
    tensor, width, height = unbox(cls.execute(batch))
    # 4 columns, one row, gap 8, padding 16, no labels.
    assert (width, height) == (16 * 2 + 4 * 16 + 3 * 8, 16 * 2 + 16)
    assert tuple(tensor.shape) == (1, height, width, 3)
