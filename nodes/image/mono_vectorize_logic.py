"""Makumba Algorithm: raster-to-SVG vectorization for mono-pictograms.

The first implementation deliberately depends only on Pillow and NumPy.  It
thresholds a generated raster, removes small artefacts, traces the foreground
mask with marching squares, simplifies the resulting contours and emits one
``currentColor`` SVG path using the even-odd fill rule for negative space.
"""

from __future__ import annotations

import math
from collections import defaultdict, deque
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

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
    corner_detection: bool = True
    corner_angle: float = 115.0
    limit_curve_offset: bool = True
    max_curve_offset: float = 2.0
    segment_length_smoothing: bool = True
    bezier_fitting: bool = True
    render_back_selection: bool = True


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


Segment = tuple


def _angle_degrees(previous: Point, point: Point, following: Point) -> float:
    v1 = (previous[0] - point[0], previous[1] - point[1])
    v2 = (following[0] - point[0], following[1] - point[1])
    n1 = math.hypot(*v1)
    n2 = math.hypot(*v2)
    if n1 == 0 or n2 == 0:
        return 180.0
    cosine = max(-1.0, min(1.0, (v1[0] * v2[0] + v1[1] * v2[1]) / (n1 * n2)))
    return math.degrees(math.acos(cosine))


def _is_corner(points: list[Point], index: int, config: MonoVectorizeConfig) -> bool:
    if not config.corner_detection:
        return False
    angle = _angle_degrees(
        points[index - 1], points[index], points[(index + 1) % len(points)]
    )
    return angle <= config.corner_angle


def _polygon_segments(points: list[Point]) -> tuple[Point, list[Segment]]:
    return points[0], [("L", point) for point in points[1:] + points[:1]]


def _legacy_smooth_segments(points: list[Point]) -> tuple[Point, list[Segment]]:
    midpoints = [
        (
            (points[i][0] + points[(i + 1) % len(points)][0]) / 2,
            (points[i][1] + points[(i + 1) % len(points)][1]) / 2,
        )
        for i in range(len(points))
    ]
    segments: list[Segment] = []
    for index, point in enumerate(points[1:] + points[:1], start=1):
        segments.append(("Q", point, midpoints[index % len(midpoints)]))
    return midpoints[0], segments


def _adaptive_smooth_segments(
    points: list[Point], config: MonoVectorizeConfig
) -> tuple[Point, list[Segment]]:
    """Round only a bounded neighbourhood of each non-corner vertex.

    The cut distance grows for shallow, arc-like turns and shrinks for
    sharper turns.  When segment-length smoothing is enabled, long straight
    edges receive proportionally less rounding than short arc segments.
    ``max_curve_offset`` bounds how far the quadratic curve may pull away
    from the simplified polygon, preventing large masses from collapsing.
    """
    count = len(points)
    cuts: list[tuple[Point, Point, bool]] = []
    for index, point in enumerate(points):
        previous = points[index - 1]
        following = points[(index + 1) % count]
        len_prev = math.dist(previous, point)
        len_next = math.dist(point, following)
        angle = _angle_degrees(previous, point, following)
        corner = _is_corner(points, index, config)
        if corner:
            cuts.append((point, point, True))
            continue

        # 180 degrees = straight/arc-like, corner_angle = sharpest rounded.
        span = max(1.0, 180.0 - config.corner_angle)
        shallowness = max(0.0, min(1.0, (angle - config.corner_angle) / span))
        proportion = 0.12 + 0.30 * shallowness
        if config.segment_length_smoothing:
            shortest = min(len_prev, len_next)
            # Short segments are usually samples of an arc; long segments
            # are deliberate straight walls and should stay mostly straight.
            length_factor = max(0.25, min(1.0, 18.0 / max(shortest, 1.0)))
            proportion *= length_factor
        cut = min(len_prev, len_next) * proportion
        if config.limit_curve_offset:
            # For a quadratic curve, maximum deviation from the vertex is
            # roughly cut * sin(turn/2) / 2.  Solve conservatively for cut.
            turn = math.radians(max(1.0, 180.0 - angle))
            denominator = max(0.08, math.sin(turn / 2) / 2)
            cut = min(cut, config.max_curve_offset / denominator)
        cut = max(0.0, min(cut, len_prev * 0.49, len_next * 0.49))

        def toward(target: Point, distance: float, point: Point = point) -> Point:
            length = math.dist(point, target)
            if length == 0:
                return point
            ratio = distance / length
            return (
                point[0] + (target[0] - point[0]) * ratio,
                point[1] + (target[1] - point[1]) * ratio,
            )

        cuts.append((toward(previous, cut), toward(following, cut), False))

    start = cuts[0][1]
    segments: list[Segment] = []
    for index in range(1, count + 1):
        vertex_index = index % count
        before, after, corner = cuts[vertex_index]
        point = points[vertex_index]
        if corner:
            segments.append(("L", point))
        else:
            segments.append(("L", before))
            segments.append(("Q", point, after))
    return start, segments


def _unit(vector: Point) -> Point:
    length = math.hypot(*vector)
    if length == 0:
        return (1.0, 0.0)
    return (vector[0] / length, vector[1] / length)


def _cubic_point(p0: Point, p1: Point, p2: Point, p3: Point, t: float) -> Point:
    mt = 1.0 - t
    return (
        mt**3 * p0[0] + 3 * mt**2 * t * p1[0] + 3 * mt * t**2 * p2[0] + t**3 * p3[0],
        mt**3 * p0[1] + 3 * mt**2 * t * p1[1] + 3 * mt * t**2 * p2[1] + t**3 * p3[1],
    )


def _fit_cubic_chain(
    chain: list[Point],
    start_tangent: Point,
    end_tangent: Point,
    tolerance: float,
    depth: int = 0,
) -> list[Segment]:
    if len(chain) <= 2:
        return [("L", chain[-1])]
    p0, p3 = chain[0], chain[-1]
    chord = math.dist(p0, p3)
    if chord == 0:
        return [("L", p3)]

    # Chord-length parameterisation and Schneider-style least squares for
    # the two control-point distances along the endpoint tangents.
    lengths = [0.0]
    for a, b in zip(chain, chain[1:], strict=False):
        lengths.append(lengths[-1] + math.dist(a, b))
    total = lengths[-1] or 1.0
    ts = [value / total for value in lengths]
    t1 = _unit(start_tangent)
    t2 = _unit(end_tangent)
    c00 = c01 = c11 = x0 = x1 = 0.0
    for point, t in zip(chain, ts, strict=True):
        mt = 1.0 - t
        b0, b1, b2, b3 = mt**3, 3 * mt**2 * t, 3 * mt * t**2, t**3
        a1 = (t1[0] * b1, t1[1] * b1)
        a2 = (t2[0] * b2, t2[1] * b2)
        tmp = (
            point[0] - (b0 + b1) * p0[0] - (b2 + b3) * p3[0],
            point[1] - (b0 + b1) * p0[1] - (b2 + b3) * p3[1],
        )
        c00 += a1[0] * a1[0] + a1[1] * a1[1]
        c01 += a1[0] * a2[0] + a1[1] * a2[1]
        c11 += a2[0] * a2[0] + a2[1] * a2[1]
        x0 += a1[0] * tmp[0] + a1[1] * tmp[1]
        x1 += a2[0] * tmp[0] + a2[1] * tmp[1]
    determinant = c00 * c11 - c01 * c01
    if abs(determinant) < 1e-9:
        alpha1 = alpha2 = chord / 3
    else:
        alpha1 = (x0 * c11 - x1 * c01) / determinant
        alpha2 = (c00 * x1 - c01 * x0) / determinant
    # Keep control points sane; wild handles are what distort large masses.
    limit = chord * 0.75
    alpha1 = max(0.0, min(limit, alpha1))
    alpha2 = max(0.0, min(limit, alpha2))
    p1 = (p0[0] + t1[0] * alpha1, p0[1] + t1[1] * alpha1)
    p2 = (p3[0] + t2[0] * alpha2, p3[1] + t2[1] * alpha2)

    errors = [
        math.dist(point, _cubic_point(p0, p1, p2, p3, t))
        for point, t in zip(chain, ts, strict=True)
    ]
    max_error = max(errors)
    split = int(np.argmax(errors))
    if max_error > tolerance and 0 < split < len(chain) - 1 and depth < 8:
        split_tangent = _unit(
            (chain[split + 1][0] - chain[split - 1][0],
             chain[split + 1][1] - chain[split - 1][1])
        )
        return _fit_cubic_chain(
            chain[: split + 1], start_tangent,
            (-split_tangent[0], -split_tangent[1]), tolerance, depth + 1,
        ) + _fit_cubic_chain(
            chain[split:], split_tangent, end_tangent, tolerance, depth + 1,
        )
    return [("C", p1, p2, p3)]


def _bezier_segments(
    dense: list[Point], simplified: list[Point], config: MonoVectorizeConfig
) -> tuple[Point, list[Segment]]:
    if len(dense) < 4 or len(simplified) < 3:
        return _adaptive_smooth_segments(simplified, config)

    # Simplified vertices come from the dense loop; recover their indices
    # monotonically so each dense chain can be fitted independently.
    indices: list[int] = []
    search_from = 0
    doubled = dense + dense
    for point in simplified:
        best_index = min(
            range(search_from, search_from + len(dense)),
            key=lambda i: math.dist(doubled[i], point),
        )
        indices.append(best_index)
        search_from = best_index + 1
    if indices[-1] - indices[0] >= len(dense):
        return _adaptive_smooth_segments(simplified, config)

    tolerance = max(0.6, config.simplify_epsilon)
    if config.limit_curve_offset:
        tolerance = min(tolerance, max(0.6, config.max_curve_offset))
    segments: list[Segment] = []
    count = len(simplified)
    for index in range(count):
        start_index = indices[index]
        end_index = indices[index + 1] if index + 1 < count else indices[0] + len(dense)
        chain = doubled[start_index : end_index + 1]
        if len(chain) <= 2:
            segments.append(("L", simplified[(index + 1) % count]))
            continue
        point = simplified[index]
        following = simplified[(index + 1) % count]
        if _is_corner(simplified, index, config):
            start_tangent = (chain[min(3, len(chain) - 1)][0] - chain[0][0],
                             chain[min(3, len(chain) - 1)][1] - chain[0][1])
        else:
            previous = simplified[index - 1]
            start_tangent = (following[0] - previous[0], following[1] - previous[1])
        next_index = (index + 1) % count
        if _is_corner(simplified, next_index, config):
            end_tangent = (chain[-1][0] - chain[max(0, len(chain) - 4)][0],
                           chain[-1][1] - chain[max(0, len(chain) - 4)][1])
            end_tangent = (-end_tangent[0], -end_tangent[1])
        else:
            after = simplified[(index + 2) % count]
            end_tangent = (point[0] - after[0], point[1] - after[1])
        segments.extend(_fit_cubic_chain(chain, start_tangent, end_tangent, tolerance))
    return simplified[0], segments


def _sample_segments(start: Point, segments: list[Segment]) -> list[Point]:
    points = [start]
    current = start
    for segment in segments:
        if segment[0] == "L":
            points.append(segment[1])
            current = segment[1]
        elif segment[0] == "Q":
            _, control, end = segment
            for step in range(1, 17):
                t = step / 16
                mt = 1.0 - t
                points.append((
                    mt**2 * current[0] + 2 * mt * t * control[0] + t**2 * end[0],
                    mt**2 * current[1] + 2 * mt * t * control[1] + t**2 * end[1],
                ))
            current = end
        elif segment[0] == "C":
            _, c1, c2, end = segment
            for step in range(1, 25):
                points.append(_cubic_point(current, c1, c2, end, step / 24))
            current = end
    return points


def _loop_iou(dense: list[Point], sampled: list[Point], canvas_size: int) -> float:
    all_points = dense + sampled
    min_x = max(0, int(math.floor(min(point[0] for point in all_points))) - 2)
    min_y = max(0, int(math.floor(min(point[1] for point in all_points))) - 2)
    max_x = min(canvas_size, int(math.ceil(max(point[0] for point in all_points))) + 3)
    max_y = min(canvas_size, int(math.ceil(max(point[1] for point in all_points))) + 3)

    def mask(points: list[Point]) -> np.ndarray:
        image = Image.new("L", (max(1, max_x - min_x), max(1, max_y - min_y)), 0)
        if len(points) >= 3:
            shifted = [(x - min_x, y - min_y) for x, y in points]
            ImageDraw.Draw(image).polygon(shifted, fill=255)
        return np.asarray(image) > 0

    reference = mask(dense)
    candidate = mask(sampled)
    union = np.logical_or(reference, candidate).sum()
    if union == 0:
        return 1.0
    return float(np.logical_and(reference, candidate).sum() / union)


def _choose_loop_path(
    dense: list[Point], simplified: list[Point], config: MonoVectorizeConfig
) -> tuple[Point, list[Segment], str, float]:
    if not config.smooth or len(simplified) < 4:
        start, segments = _polygon_segments(simplified)
        return start, segments, "polygon", 1.0

    candidates: dict[str, tuple[Point, list[Segment]]] = {
        "polygon": _polygon_segments(simplified),
        "adaptive": _adaptive_smooth_segments(simplified, config),
        "legacy": _legacy_smooth_segments(simplified),
    }
    if config.bezier_fitting:
        candidates["bezier"] = _bezier_segments(dense, simplified, config)

    if not config.render_back_selection:
        name = "bezier" if config.bezier_fitting else "adaptive"
        start, segments = candidates[name]
        return start, segments, name, 1.0

    # Render-back selection: fidelity dominates, with a small bonus for
    # genuinely smooth candidates so a merely angular polygon does not win
    # by a negligible IoU margin, and a tiny complexity penalty.
    bonuses = {"polygon": 0.0, "legacy": 0.0004, "adaptive": 0.0012, "bezier": 0.0016}
    best_name = "adaptive"
    best_score = -1.0
    best_iou = 0.0
    for name, (start, segments) in candidates.items():
        iou = _loop_iou(dense, _sample_segments(start, segments), config.canvas_size)
        score = iou + bonuses[name] - min(0.002, len(segments) * 0.000004)
        if score > best_score:
            best_name, best_score, best_iou = name, score, iou
    start, segments = candidates[best_name]
    return start, segments, best_name, best_iou


def _segments_path_data(start: Point, segments: list[Segment]) -> str:
    path = f"M{_format_number(start[0])} {_format_number(start[1])}"
    for segment in segments:
        if segment[0] == "L":
            path += f"L{_format_number(segment[1][0])} {_format_number(segment[1][1])}"
        elif segment[0] == "Q":
            path += (
                f"Q{_format_number(segment[1][0])} {_format_number(segment[1][1])} "
                f"{_format_number(segment[2][0])} {_format_number(segment[2][1])}"
            )
        elif segment[0] == "C":
            path += (
                f"C{_format_number(segment[1][0])} {_format_number(segment[1][1])} "
                f"{_format_number(segment[2][0])} {_format_number(segment[2][1])} "
                f"{_format_number(segment[3][0])} {_format_number(segment[3][1])}"
            )
    return path + "Z"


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

    if not 0 < config.corner_angle < 180:
        raise ValueError("corner_angle must be between 0 and 180")
    if config.max_curve_offset < 0:
        raise ValueError("max_curve_offset must not be negative")

    loops = _marching_squares(mask)
    transformed: list[list[Point]] = []
    path_parts: list[str] = []
    selected_modes: dict[str, int] = {}
    iou_total = 0.0
    segment_count = 0
    for loop in loops:
        scaled = [
            ((x - min_x) * scale + offset_x, (y - min_y) * scale + offset_y)
            for x, y in loop
        ]
        simplified = _simplify_closed(scaled, config.simplify_epsilon)
        transformed.append(simplified)
        start, segments, mode, iou = _choose_loop_path(scaled, simplified, config)
        path_parts.append(_segments_path_data(start, segments))
        selected_modes[mode] = selected_modes.get(mode, 0) + 1
        iou_total += iou
        segment_count += len(segments)

    path = "".join(path_parts)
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
        "segment_count": segment_count,
        "selected_path_modes": selected_modes,
        "render_back_iou": round(iou_total / len(transformed), 6) if transformed else 1.0,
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
