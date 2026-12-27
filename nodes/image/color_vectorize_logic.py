"""Macumba Color: raster-to-SVG vectorization for flat color graphics.

Prototype v0.1.0.  The pipeline separates the thick dark outline into its
own layer, quantizes the remaining fill colors to a small palette with a
deterministic weighted k-means over a color histogram, merges small noisy
regions into their neighbours, then traces every color region and finally
the outline with the Macumba Mono core (optimal path, line continuity,
fair-curve and the compact path serializer).  Fills are tucked a few
pixels under the outline so smoothing cannot open white gaps between a
fill and its contour.  Only Pillow and NumPy are used.
"""

from __future__ import annotations

import math
import time
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

from .mono_vectorize_logic import (
    MonoVectorizeConfig,
    _boundary_loops,
    _clean_mask,
    _compact_path_data,
    _label_components,
    _optimal_loop_path,
    _quantize_segments,
    _sample_segments,
    _segments_path_data,
)

COLOR_ALGORITHM_NAME = "Macumba Color"
COLOR_ALGORITHM_VERSION = "0.1.0"


@dataclass(frozen=True)
class ColorVectorizeConfig:
    """Settings for flat color vectorization (Macumba Color)."""

    canvas_size: int = 512
    padding_ratio: float = 0.0625
    # Palette quantization.
    max_colors: int = 14
    merge_color_distance: float = 20.0
    # Outline separation: pixels whose brightest channel is at most this
    # value and which are not strongly saturated count as outline.
    outline_detection: bool = True
    outline_threshold: int = 80
    outline_max_saturation: int = 48
    # Region cleanup.
    min_region_area: int = 40
    cleanup_area: int = 12
    # Pixels each fill is expanded into the outline / neighbouring fills
    # before tracing, so fills tuck under the contour layer.
    tuck_pixels: int = 3
    # Mono core settings used for tracing every region.
    mono: MonoVectorizeConfig = field(default_factory=MonoVectorizeConfig)


@dataclass(frozen=True)
class ColorVectorizeResult:
    svg: str
    metrics: dict


def _foreground(rgba: np.ndarray) -> np.ndarray:
    """Foreground mask from alpha, or from a border-connected background.

    Transparent input uses the alpha channel.  Fully opaque input (white
    or uniform background) treats border-connected pixels close to the
    corner color as background, which keeps interior white fills intact.
    """

    alpha = rgba[..., 3]
    if float((alpha > 128).mean()) < 0.98:
        return alpha > 128
    rgb = rgba[..., :3].astype(np.int32)
    corners = np.array(
        [rgb[0, 0], rgb[0, -1], rgb[-1, 0], rgb[-1, -1]], dtype=np.float64
    )
    background_color = np.median(corners, axis=0)
    distance = np.sqrt(((rgb - background_color) ** 2).sum(axis=2))
    candidate = distance < 28.0
    labels, _areas, touches = _label_components(candidate)
    background = np.zeros(len(touches) + 1, dtype=bool)
    for label, border in enumerate(touches, start=1):
        background[label] = border
    foreground = ~background[labels]
    if foreground.mean() < 0.01 or foreground.mean() > 0.99:
        return np.ones(alpha.shape, dtype=bool)
    return foreground


def _quantize_palette(
    pixels: np.ndarray, max_colors: int, merge_distance: float
) -> np.ndarray:
    """Deterministic weighted k-means palette over a coarse histogram."""

    if len(pixels) == 0:
        return np.zeros((0, 3), dtype=np.float64)
    bins = (pixels >> 3).astype(np.int32)
    keys = (bins[:, 0] << 10) | (bins[:, 1] << 5) | bins[:, 2]
    unique, counts = np.unique(keys, return_counts=True)
    centers = np.stack(
        [
            ((unique >> 10) & 31) * 8 + 4,
            ((unique >> 5) & 31) * 8 + 4,
            (unique & 31) * 8 + 4,
        ],
        axis=1,
    ).astype(np.float64)
    weights = counts.astype(np.float64)
    count = min(max_colors, len(centers))
    # k-means++ style seeding, deterministic: heaviest bin first, then the
    # bin maximizing weight * squared distance to the chosen centers.
    chosen = [int(np.argmax(weights))]
    min_distance = ((centers - centers[chosen[0]]) ** 2).sum(axis=1)
    while len(chosen) < count:
        score = weights * min_distance
        score[chosen] = -1.0
        nxt = int(np.argmax(score))
        if score[nxt] <= 0:
            break
        chosen.append(nxt)
        min_distance = np.minimum(
            min_distance, ((centers - centers[nxt]) ** 2).sum(axis=1)
        )
    palette = centers[chosen].copy()
    for _ in range(40):
        distances = ((centers[:, None, :] - palette[None, :, :]) ** 2).sum(axis=2)
        assignment = np.argmin(distances, axis=1)
        updated = palette.copy()
        for index in range(len(palette)):
            members = assignment == index
            if members.any():
                updated[index] = np.average(
                    centers[members], axis=0, weights=weights[members]
                )
        if np.allclose(updated, palette, atol=0.05):
            palette = updated
            break
        palette = updated
    # Merge palette entries that ended up perceptually identical, keeping
    # the heavier one (shading steps of one flat color collapse here).
    distances = ((centers[:, None, :] - palette[None, :, :]) ** 2).sum(axis=2)
    assignment = np.argmin(distances, axis=1)
    masses = np.array(
        [weights[assignment == index].sum() for index in range(len(palette))]
    )
    order = np.argsort(-masses)
    kept: list[int] = []
    for index in order:
        if masses[index] <= 0:
            continue
        if all(
            math.dist(palette[index], palette[other]) >= merge_distance
            for other in kept
        ):
            kept.append(int(index))
    return palette[sorted(kept)]


def _assign_colors(pixels: np.ndarray, palette: np.ndarray) -> np.ndarray:
    labels = np.empty(len(pixels), dtype=np.int32)
    chunk = 65536
    for start in range(0, len(pixels), chunk):
        part = pixels[start : start + chunk].astype(np.float64)
        distances = ((part[:, None, :] - palette[None, :, :]) ** 2).sum(axis=2)
        labels[start : start + chunk] = np.argmin(distances, axis=1)
    return labels


def _merge_small_regions(
    label_map: np.ndarray, color_count: int, min_area: int
) -> tuple[np.ndarray, int]:
    """Reassign tiny fill regions to their dominant neighbouring color.

    ``label_map`` holds -1 background, -2 outline and >= 0 palette index.
    Returns the updated map and the remaining fill region count.
    """

    merged = 0
    for _pass in range(3):
        changed = False
        for color in range(color_count):
            mask = label_map == color
            if not mask.any():
                continue
            components, areas, _ = _label_components(mask)
            if not any(area < min_area for area in areas):
                continue
            # Coordinates grouped by component in one pass; a nonzero scan
            # per component over the whole canvas dominated conversion.
            flat = np.flatnonzero(components)
            order = np.argsort(components.ravel()[flat], kind="stable")
            flat = flat[order]
            starts = np.concatenate(([0], np.cumsum(areas)))
            height, width = label_map.shape
            for component, area in enumerate(areas, start=1):
                if area >= min_area:
                    continue
                indices = flat[starts[component - 1] : starts[component]]
                ys, xs = np.divmod(indices, width)
                neighbour_values = []
                for dy, dx in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                    ny = np.clip(ys + dy, 0, height - 1)
                    nx = np.clip(xs + dx, 0, width - 1)
                    valid = (ys + dy == ny) & (xs + dx == nx)
                    neighbour_values.append(label_map[ny[valid], nx[valid]])
                values = np.concatenate(neighbour_values)
                values = values[(values >= 0) & (values != color)]
                if len(values):
                    target = int(np.bincount(values).argmax())
                    label_map[ys, xs] = target
                    merged += 1
                    changed = True
        if not changed:
            break
    regions = 0
    for color in range(color_count):
        mask = label_map == color
        if mask.any():
            _labels, areas, _ = _label_components(mask, build_labels=False)
            regions += len(areas)
    return label_map, regions


def _dilate_into(mask: np.ndarray, allowed: np.ndarray, pixels: int) -> np.ndarray:
    grown = mask.copy()
    for _ in range(max(0, pixels)):
        neighbours = grown.copy()
        neighbours[1:, :] |= grown[:-1, :]
        neighbours[:-1, :] |= grown[1:, :]
        neighbours[:, 1:] |= grown[:, :-1]
        neighbours[:, :-1] |= grown[:, 1:]
        grown = neighbours & allowed
    return grown


def _trace_mask(
    mask: np.ndarray,
    transform,
    mono_config: MonoVectorizeConfig,
    cleanup_area: int,
) -> tuple[str, int, list[list[tuple[float, float]]]]:
    """Trace one binary mask with the Macumba Mono core.

    Returns (path data, segment count, sampled polygons for render-back).
    """

    if cleanup_area > 0:
        mask, _metrics = _clean_mask(
            mask, cleanup_area, max(4, cleanup_area // 2),
            protect_details=True,
        )
    if not mask.any():
        return "", 0, []
    parts: list[str] = []
    polygons: list[list[tuple[float, float]]] = []
    segments_total = 0
    for loop in _boundary_loops(mask):
        if len(loop) < 4:
            continue
        scaled = [transform(x, y) for x, y in loop]
        area = abs(
            sum(
                scaled[i][0] * scaled[(i + 1) % len(scaled)][1]
                - scaled[(i + 1) % len(scaled)][0] * scaled[i][1]
                for i in range(len(scaled))
            )
        ) / 2.0
        if area < 2.0:
            continue
        start, segments, _vertices, _info = _optimal_loop_path(scaled, mono_config)
        if mono_config.compact_path:
            q_start, q_segments = _quantize_segments(
                start, segments, mono_config.compact_precision
            )
            parts.append(
                _compact_path_data(q_start, q_segments, mono_config.compact_precision)
            )
            polygons.append(_sample_segments(q_start, q_segments))
        else:
            parts.append(_segments_path_data(start, segments))
            polygons.append(_sample_segments(start, segments))
        segments_total += len(segments)
    return "".join(parts), segments_total, polygons


def _hex(color: np.ndarray) -> str:
    values = [max(0, min(255, round(float(channel)))) for channel in color]
    return "#{:02x}{:02x}{:02x}".format(*values)


def vectorize_color_image(
    image: Image.Image,
    config: ColorVectorizeConfig | None = None,
) -> ColorVectorizeResult:
    """Convert a flat color raster (transparent or white background) to SVG."""

    started = time.perf_counter()
    config = config or ColorVectorizeConfig()
    if config.canvas_size <= 0:
        raise ValueError("canvas_size must be positive")
    if not 0 <= config.padding_ratio < 0.5:
        raise ValueError("padding_ratio must be in [0, 0.5)")
    if config.max_colors < 1:
        raise ValueError("max_colors must be at least 1")

    rgba = np.asarray(image.convert("RGBA"))
    rgb = rgba[..., :3].astype(np.int32)
    foreground = _foreground(rgba)
    if not foreground.any():
        raise ValueError("no foreground found in flat image")

    brightest = rgb.max(axis=2)
    saturation = brightest - rgb.min(axis=2)
    if config.outline_detection:
        outline = (
            foreground
            & (brightest <= config.outline_threshold)
            & (saturation <= config.outline_max_saturation)
        )
    else:
        outline = np.zeros(foreground.shape, dtype=bool)
    # A mostly-dark graphic has no separate contour layer to extract.
    if outline.sum() > 0.65 * foreground.sum():
        outline = np.zeros(foreground.shape, dtype=bool)
    fill = foreground & ~outline

    palette = _quantize_palette(
        rgb[fill].astype(np.uint8), config.max_colors, config.merge_color_distance
    )
    label_map = np.full(foreground.shape, -1, dtype=np.int32)
    label_map[outline] = -2
    if len(palette) and fill.any():
        fill_pixels = rgb[fill].astype(np.float64)
        assignment = _assign_colors(rgb[fill], palette)
        # Refine palette entries to the mean of the actual pixels they
        # own (histogram bin centers are offset by up to 4 per channel),
        # then reassign once against the refined palette.
        for _ in range(2):
            for index in range(len(palette)):
                members = assignment == index
                if members.any():
                    palette[index] = fill_pixels[members].mean(axis=0)
            assignment = _assign_colors(rgb[fill], palette)
        label_map[fill] = assignment
    label_map, region_count = _merge_small_regions(
        label_map, len(palette), config.min_region_area
    )
    outline = label_map == -2

    ys, xs = np.nonzero(foreground)
    min_x, max_x = int(xs.min()), int(xs.max()) + 1
    min_y, max_y = int(ys.min()), int(ys.max()) + 1
    source_width = max_x - min_x
    source_height = max_y - min_y
    padding = config.canvas_size * config.padding_ratio
    available = config.canvas_size - 2 * padding
    scale = min(available / source_width, available / source_height)
    offset_x = (config.canvas_size - source_width * scale) / 2
    offset_y = (config.canvas_size - source_height * scale) / 2

    def transform(x: float, y: float) -> tuple[float, float]:
        return ((x - min_x) * scale + offset_x, (y - min_y) * scale + offset_y)

    mono_config = config.mono
    if mono_config.canvas_size != config.canvas_size:
        from dataclasses import replace

        mono_config = replace(mono_config, canvas_size=config.canvas_size)

    layers: list[tuple[str, str, list]] = []  # fill hex, path data, polygons
    segment_count = 0
    used_colors: list[str] = []
    # Large fills first, small detail fills on top, outline last.
    areas = [
        int((label_map == index).sum()) for index in range(len(palette))
    ]
    for index in sorted(range(len(palette)), key=lambda i: -areas[i]):
        mask = label_map == index
        if not mask.any():
            continue
        tucked = _dilate_into(mask, foreground, config.tuck_pixels)
        path, segments, polygons = _trace_mask(
            tucked, transform, mono_config, config.cleanup_area
        )
        if not path:
            continue
        color = _hex(palette[index])
        used_colors.append(color)
        layers.append((color, path, polygons))
        segment_count += segments

    outline_color = None
    if outline.any():
        median = np.median(rgb[outline], axis=0)
        outline_color = _hex(median)
        path, segments, polygons = _trace_mask(
            outline, transform, mono_config, config.cleanup_area
        )
        if path:
            layers.append((outline_color, path, polygons))
            segment_count += segments

    path_elements = "".join(
        f'<path fill="{color}" fill-rule="evenodd" d="{path}"/>'
        for color, path, _polygons in layers
    )
    svg = (
        f'<svg xmlns="http://www.w3.org/2000/svg" '
        f'viewBox="0 0 {config.canvas_size} {config.canvas_size}">'
        f"{path_elements}</svg>\n"
    )

    # Render-back: rasterize the traced layers and compare with the
    # normalized source (silhouette IoU and mean color error).
    rendered_array = np.zeros(
        (config.canvas_size, config.canvas_size, 4), dtype=np.float64
    )
    for color, _path, polygons in layers:
        rgb_value = tuple(int(color[i : i + 2], 16) for i in (1, 3, 5))
        # Even-odd parity per layer: hole loops must cut out, not fill.
        parity = np.zeros(
            (config.canvas_size, config.canvas_size), dtype=bool
        )
        for polygon in polygons:
            if len(polygon) < 3:
                continue
            loop_mask = Image.new(
                "L", (config.canvas_size, config.canvas_size), 0
            )
            ImageDraw.Draw(loop_mask).polygon(polygon, fill=1)
            parity ^= np.asarray(loop_mask) > 0
        rendered_array[parity, :3] = rgb_value
        rendered_array[parity, 3] = 255
    reference = Image.new(
        "RGBA", (config.canvas_size, config.canvas_size), (0, 0, 0, 0)
    )
    crop = image.convert("RGBA").crop((min_x, min_y, max_x, max_y))
    crop = crop.resize(
        (
            max(1, round(source_width * scale)),
            max(1, round(source_height * scale)),
        ),
        Image.LANCZOS,
    )
    reference.alpha_composite(crop, (round(offset_x), round(offset_y)))
    reference_array = np.asarray(reference).astype(np.float64)
    rendered_fg = rendered_array[..., 3] > 128
    reference_fg = reference_array[..., 3] > 128
    union = rendered_fg | reference_fg
    intersection = rendered_fg & reference_fg
    silhouette_iou = (
        float(intersection.sum() / union.sum()) if union.any() else 1.0
    )
    if intersection.any():
        color_mae = float(
            np.abs(
                rendered_array[..., :3][intersection]
                - reference_array[..., :3][intersection]
            ).mean()
        )
    else:
        color_mae = 255.0

    metrics = {
        "source_size": [image.width, image.height],
        "source_bbox": [min_x, min_y, max_x, max_y],
        "color_count": len(used_colors),
        "palette": used_colors,
        "outline_color": outline_color,
        "outline_ratio": round(float(outline.sum() / foreground.sum()), 6),
        "region_count": region_count,
        "layer_count": len(layers),
        "segment_count": segment_count,
        "command_count": segment_count + len(layers),
        "silhouette_iou": round(silhouette_iou, 6),
        "render_color_mae": round(color_mae, 3),
        "foreground_ratio": round(float(foreground.mean()), 6),
        "svg_bytes": len(svg.encode("utf-8")),
        "seconds": round(time.perf_counter() - started, 4),
    }
    return ColorVectorizeResult(svg=svg, metrics=metrics)


def vectorize_color_file(
    source: str | Path,
    destination: str | Path,
    config: ColorVectorizeConfig | None = None,
) -> ColorVectorizeResult:
    """Vectorize one flat image file and write the resulting SVG."""

    with Image.open(source) as image:
        result = vectorize_color_image(image, config)
    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(result.svg, encoding="utf-8")
    return result
