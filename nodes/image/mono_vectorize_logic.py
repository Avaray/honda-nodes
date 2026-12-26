"""Makumba Algorithm: raster-to-SVG vectorization for mono-pictograms.

The first implementation deliberately depends only on Pillow and NumPy.  It
thresholds a generated raster, removes small artefacts, traces the foreground
mask with marching squares, simplifies the resulting contours and emits one
``currentColor`` SVG path using the even-odd fill rule for negative space.
"""

from __future__ import annotations

import math
from collections import defaultdict, deque
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from PIL import Image

Point = tuple[float, float]

ALGORITHM_NAME = "Makumba"


@dataclass(frozen=True)
class MonoVectorizeConfig:
    """Settings for mono-pictogram vectorization."""

    canvas_size: int = 512
    padding_ratio: float = 0.0625
    threshold: int | None = None
    min_component_area: int = 12
    min_hole_area: int = 12
    simplify_epsilon: float = 1.0
    smooth: bool = True


@dataclass(frozen=True)
class MonoVectorizeResult:
    svg: str
    metrics: dict


def _image_to_mask(image: Image.Image, threshold: int | None) -> np.ndarray:
    rgba = image.convert("RGBA")
    background = Image.new("RGBA", rgba.size, (255, 255, 255, 255))
    background.alpha_composite(rgba)
    gray = np.asarray(background.convert("L"), dtype=np.uint8)
    if threshold is None:
        threshold = _otsu_threshold(gray)
    return gray < threshold


def _otsu_threshold(gray: np.ndarray) -> int:
    histogram = np.bincount(gray.ravel(), minlength=256).astype(np.float64)
    total = gray.size
    probabilities = histogram / total
    omega = np.cumsum(probabilities)
    means = np.cumsum(probabilities * np.arange(256))
    global_mean = means[-1]
    denominator = omega * (1.0 - omega)
    valid = denominator > 0
    if not np.any(valid):
        return 128
    between_class_variance = np.zeros(256, dtype=np.float64)
    between_class_variance[valid] = (
        (global_mean * omega[valid] - means[valid]) ** 2 / denominator[valid]
    )
    return int(np.argmax(between_class_variance)) + 1


def _label_components(mask: np.ndarray) -> tuple[np.ndarray, list[int], list[bool]]:
    """Label 4-connected components and return areas/border-touch flags."""

    height, width = mask.shape
    labels = np.zeros((height, width), dtype=np.int32)
    areas: list[int] = []
    touches_border: list[bool] = []
    current = 0

    for start_y in range(height):
        for start_x in range(width):
            if not mask[start_y, start_x] or labels[start_y, start_x]:
                continue
            current += 1
            queue: deque[tuple[int, int]] = deque([(start_y, start_x)])
            labels[start_y, start_x] = current
            area = 0
            border = False
            while queue:
                y, x = queue.popleft()
                area += 1
                if y == 0 or x == 0 or y == height - 1 or x == width - 1:
                    border = True
                for next_y, next_x in ((y - 1, x), (y + 1, x), (y, x - 1), (y, x + 1)):
                    if (
                        0 <= next_y < height
                        and 0 <= next_x < width
                        and mask[next_y, next_x]
                        and not labels[next_y, next_x]
                    ):
                        labels[next_y, next_x] = current
                        queue.append((next_y, next_x))
            areas.append(area)
            touches_border.append(border)
    return labels, areas, touches_border


def _clean_mask(
    mask: np.ndarray,
    min_component_area: int,
    min_hole_area: int,
) -> tuple[np.ndarray, dict]:
    labels, areas, _ = _label_components(mask)
    cleaned = mask.copy()
    removed = 0
    for label, area in enumerate(areas, start=1):
        if area < min_component_area:
            cleaned[labels == label] = False
            removed += 1

    background_labels, background_areas, touches_border = _label_components(~cleaned)
    filled = 0
    holes = 0
    for label, (area, border) in enumerate(
        zip(background_areas, touches_border, strict=True), start=1
    ):
        if border:
            continue
        if area < min_hole_area:
            cleaned[background_labels == label] = True
            filled += 1
        else:
            holes += 1

    _, component_areas, _ = _label_components(cleaned)
    return cleaned, {
        "component_count": len(component_areas),
        "hole_count": holes,
        "removed_component_count": removed,
        "filled_hole_count": filled,
    }


def _marching_squares(mask: np.ndarray) -> list[list[Point]]:
    """Trace closed iso-contours around a binary mask."""

    padded = np.pad(mask, 1, constant_values=False)
    segments: list[tuple[Point, Point]] = []

    # Edge midpoints for a cell whose corners are:
    #   a b
    #   c d
    # Coordinates use pixel-corner space, so a filled pixel spans one unit.
    for y in range(padded.shape[0] - 1):
        for x in range(padded.shape[1] - 1):
            a = bool(padded[y, x])
            b = bool(padded[y, x + 1])
            c = bool(padded[y + 1, x])
            d = bool(padded[y + 1, x + 1])
            case = (int(a) << 3) | (int(b) << 2) | (int(d) << 1) | int(c)
            if case in (0, 15):
                continue

            top = (x + 0.5, float(y))
            right = (x + 1.0, y + 0.5)
            bottom = (x + 0.5, y + 1.0)
            left = (float(x), y + 0.5)
            table: dict[int, list[tuple[Point, Point]]] = {
                1: [(left, bottom)],
                2: [(bottom, right)],
                3: [(left, right)],
                4: [(top, right)],
                5: [(left, top), (bottom, right)],
                6: [(top, bottom)],
                7: [(left, top)],
                8: [(left, top)],
                9: [(top, bottom)],
                10: [(top, right), (left, bottom)],
                11: [(top, right)],
                12: [(left, right)],
                13: [(bottom, right)],
                14: [(left, bottom)],
            }
            segments.extend(table[case])

    adjacency: dict[Point, list[Point]] = defaultdict(list)
    for start, end in segments:
        adjacency[start].append(end)
        adjacency[end].append(start)

    unused = {frozenset(segment) for segment in segments}
    loops: list[list[Point]] = []
    while unused:
        first = next(iter(unused))
        start, current = tuple(first)
        unused.remove(first)
        loop = [start, current]
        previous = start
        while current != start:
            candidates = [
                point
                for point in adjacency[current]
                if point != previous and frozenset((current, point)) in unused
            ]
            if not candidates:
                break
            next_point = candidates[0]
            unused.remove(frozenset((current, next_point)))
            previous, current = current, next_point
            if current != start:
                loop.append(current)
        if len(loop) >= 3:
            # Remove padding and convert edge-midpoint coordinates to
            # pixel-corner coordinates.
            loops.append([(x - 0.5, y - 0.5) for x, y in loop])
    return loops


def _distance_to_segment(point: Point, start: Point, end: Point) -> float:
    if start == end:
        return math.dist(point, start)
    vx, vy = end[0] - start[0], end[1] - start[1]
    wx, wy = point[0] - start[0], point[1] - start[1]
    t = max(0.0, min(1.0, (wx * vx + wy * vy) / (vx * vx + vy * vy)))
    projection = (start[0] + t * vx, start[1] + t * vy)
    return math.dist(point, projection)


def _simplify_open(points: list[Point], epsilon: float) -> list[Point]:
    if len(points) <= 2 or epsilon <= 0:
        return points
    start, end = points[0], points[-1]
    distances = [_distance_to_segment(point, start, end) for point in points]
    index = int(np.argmax(distances))
    if distances[index] <= epsilon:
        return [start, end]
    left = _simplify_open(points[: index + 1], epsilon)
    right = _simplify_open(points[index:], epsilon)
    return left[:-1] + right


def _simplify_closed(points: list[Point], epsilon: float) -> list[Point]:
    if len(points) <= 4 or epsilon <= 0:
        return points
    # Split the ring at two distant points, then simplify both chains.
    first = 0
    second = max(range(len(points)), key=lambda i: math.dist(points[first], points[i]))
    chain_a = points[first : second + 1]
    chain_b = points[second:] + points[: first + 1]
    simplified = _simplify_open(chain_a, epsilon)[:-1] + _simplify_open(chain_b, epsilon)[:-1]
    return simplified if len(simplified) >= 3 else points


def _format_number(value: float) -> str:
    rounded = round(value, 2)
    if rounded.is_integer():
        return str(int(rounded))
    return f"{rounded:.2f}".rstrip("0").rstrip(".")


def _path_data(loops: Iterable[list[Point]], smooth: bool) -> str:
    commands: list[str] = []
    for points in loops:
        if len(points) < 3:
            continue
        if not smooth or len(points) < 4:
            commands.append(
                "M"
                + "L".join(
                    f"{_format_number(x)} {_format_number(y)}" for x, y in points
                )
                + "Z"
            )
            continue
        midpoints = [
            ((points[i][0] + points[(i + 1) % len(points)][0]) / 2,
             (points[i][1] + points[(i + 1) % len(points)][1]) / 2)
            for i in range(len(points))
        ]
        path = f"M{_format_number(midpoints[0][0])} {_format_number(midpoints[0][1])}"
        for index, point in enumerate(points[1:] + points[:1], start=1):
            midpoint = midpoints[index % len(midpoints)]
            path += (
                f"Q{_format_number(point[0])} {_format_number(point[1])} "
                f"{_format_number(midpoint[0])} {_format_number(midpoint[1])}"
            )
        commands.append(path + "Z")
    return "".join(commands)


def vectorize_mono_image(
    image: Image.Image,
    config: MonoVectorizeConfig | None = None,
) -> MonoVectorizeResult:
    """Convert a black-on-white or transparent mono raster to SVG."""

    config = config or MonoVectorizeConfig()
    if config.canvas_size <= 0:
        raise ValueError("canvas_size must be positive")
    if not 0 <= config.padding_ratio < 0.5:
        raise ValueError("padding_ratio must be in [0, 0.5)")

    mask = _image_to_mask(image, config.threshold)
    mask, cleanup_metrics = _clean_mask(
        mask, config.min_component_area, config.min_hole_area
    )
    ys, xs = np.nonzero(mask)
    if len(xs) == 0:
        raise ValueError("no foreground found in mono-pictogram image")

    min_x, max_x = int(xs.min()), int(xs.max()) + 1
    min_y, max_y = int(ys.min()), int(ys.max()) + 1
    source_width = max_x - min_x
    source_height = max_y - min_y
    padding = config.canvas_size * config.padding_ratio
    available = config.canvas_size - 2 * padding
    scale = min(available / source_width, available / source_height)
    offset_x = (config.canvas_size - source_width * scale) / 2
    offset_y = (config.canvas_size - source_height * scale) / 2

    loops = _marching_squares(mask)
    transformed: list[list[Point]] = []
    for loop in loops:
        scaled = [
            ((x - min_x) * scale + offset_x, (y - min_y) * scale + offset_y)
            for x, y in loop
        ]
        transformed.append(_simplify_closed(scaled, config.simplify_epsilon))

    path = _path_data(transformed, config.smooth)
    svg = (
        f'<svg xmlns="http://www.w3.org/2000/svg" '
        f'viewBox="0 0 {config.canvas_size} {config.canvas_size}" '
        f'fill="currentColor" fill-rule="evenodd"><path d="{path}"/></svg>\n'
    )
    all_points = [point for loop in transformed for point in loop]
    content_bbox = [
        round(min(point[0] for point in all_points), 2),
        round(min(point[1] for point in all_points), 2),
        round(max(point[0] for point in all_points), 2),
        round(max(point[1] for point in all_points), 2),
    ]
    metrics = {
        **cleanup_metrics,
        "source_size": [image.width, image.height],
        "source_bbox": [min_x, min_y, max_x, max_y],
        "content_bbox": content_bbox,
        "path_count": len(transformed),
        "point_count": sum(len(loop) for loop in transformed),
        "foreground_ratio": round(float(mask.mean()), 6),
        "svg_bytes": len(svg.encode("utf-8")),
    }
    return MonoVectorizeResult(svg=svg, metrics=metrics)


def vectorize_mono_file(
    source: str | Path,
    destination: str | Path,
    config: MonoVectorizeConfig | None = None,
) -> MonoVectorizeResult:
    """Vectorize one image file and write the resulting SVG."""

    with Image.open(source) as image:
        result = vectorize_mono_image(image, config)
    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(result.svg, encoding="utf-8")
    return result
