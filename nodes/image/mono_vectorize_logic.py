"""Macumba Algorithm: raster-to-SVG vectorization for mono-pictograms.

The first implementation deliberately depends only on Pillow and NumPy.  It
thresholds a generated raster, removes small artefacts, traces the foreground
mask with marching squares, simplifies the resulting contours and emits one
``currentColor`` SVG path using the even-odd fill rule for negative space.
"""

from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import dataclass, replace
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

Point = tuple[float, float]

ALGORITHM_NAME = "Macumba"
ALGORITHM_VERSION = "2.4.0"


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
    # Optimal-path stage: exact pixel-boundary tracing, dynamic-programming
    # polygon approximation with a per-vertex penalty, then selective cubic
    # fitting of the polygon edges.  Disable to use the legacy
    # marching-squares / Douglas-Peucker engine above.
    optimal_path: bool = True
    optimal_path_penalty: float = 1.1
    optimal_path_max_span: int = 400
    optimal_curve_deviation: float = 0.7
    # Continuity stage (Macumba v2.1.0): refit smooth runs between
    # persistent corners jointly, with multiscale predicted tangents, so a
    # one-pixel restarted-stroke glitch does not become a tangent break.
    continuity: bool = True
    continuity_tolerance: float = 1.6
    continuity_min_run: float = 10.0
    # Macumba v2.2.0 stages (accepted by Dawid 2026-12-27, toggleable):
    # compact SVG path serialization with error-aware
    # coordinate quantization, and perceptual MDL node merging that removes
    # a join only when the saved bytes/commands outweigh the multiscale
    # shape, curvature and topology risk.
    compact_path: bool = True
    compact_precision: float = 0.1
    mdl_merge: bool = False
    mdl_merge_tolerance: float = 0.9
    mdl_merge_weight: float = 0.5
    # Curve fairness: a cubic must not overshoot the boundary chain it
    # replaces (a one-pixel staircase step otherwise becomes a visible
    # S-wave on long near-straight silhouette edges), and continuity
    # acceptance weighs heading fairness against a small, explicit
    # render-back IoU budget instead of fidelity to pixel staircases.
    curve_fairness: bool = True
    fairness_iou_budget: float = 0.005
    # Intent DP candidate (after v2.2.0, toggleable): dynamic programming
    # over dominant points with tangent-class state; actions are line,
    # arc/biarc cubic and Hermite cubic, priced by MDL (compact SVG bytes)
    # plus robust residual and tangent-jump penalties.  A loop result is
    # accepted only through IoU/topology gates against the v2.2.0 path.
    intent_dp: bool = False
    intent_dp_byte_weight: float = 1.5
    intent_dp_curvature_weight: float = 0.05
    # Coverage/SDF residual option: weight Intent DP chain residuals by
    # grayscale coverage certainty, so anti-aliased edge pixels (alpha
    # near 0.5) pull the fit less than certain black/white pixels.
    intent_dp_coverage: bool = False
    # Stage candidates after v2.2.0 (each opt-in until its TEST-24 gate
    # passes): coverage/SDF subpixel boundary, semantic detail
    # protection, collection-grammar optical normalization and
    # small-size-first SDF polish.  Only stages passing their gate
    # become defaults and bump the version (semantic protection:
    # v2.3.0); the rest stay opt-in candidates.
    coverage_sdf: bool = False
    # Semantic detail protection passed its TEST-24 gate (topology
    # totals 18/82 -> 9/78, IoU/bytes/commands/time unchanged), so it
    # is on by default from Macumba v2.3.0.
    semantic_detail_protection: bool = True
    collection_grammar: bool = False
    # Leave-one-out collection prior: (median foreground ratio,
    # heterogeneity IQR/median).  Grammar disables itself when the
    # collection is heterogeneous or no prior is supplied.
    collection_prior: tuple[float, float] | None = None
    small_size_polish: bool = False
    # Fair-curve candidate: continuity split anchors are moved to a
    # local quadratic (Savitzky-Golay) estimate of the intended stroke
    # instead of sitting exactly on the noisy pixel boundary, control
    # distances are regularised toward the clothoid-like chord/3, and
    # spans may deviate a little further before splitting.  Long limb
    # edges then read as one fair curve instead of a chain of bumps
    # faithfully following raster noise.
    # Passed its TEST-24 gate (legs 00009 commands 147 -> 102 and
    # glitches 23 -> 16, topology totals unchanged, IoU32 median up),
    # so it is on by default from Macumba v2.4.0.  The per-loop gate
    # in _optimal_loop_path keeps the standard path whenever the fair
    # candidate does not earn its smoothing.
    fair_curve: bool = True
    fair_curve_tolerance: float = 1.6
    fair_curve_window: float = 12.0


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


def _label_components(
    mask: np.ndarray, build_labels: bool = True
) -> tuple[np.ndarray, list[int], list[bool]]:
    """Label 4-connected components and return areas/border-touch flags.

    Run-length labelling with union-find over row runs; this avoids a
    per-pixel Python flood fill, which dominated conversion time on
    512x512 rasters.
    """

    height, width = mask.shape
    labels = np.zeros((height, width), dtype=np.int32) if build_labels else None
    parent: list[int] = []
    runs: list[tuple[int, int, int, int]] = []  # y, x0, x1, provisional id

    def find(item: int) -> int:
        while parent[item] != item:
            parent[item] = parent[parent[item]]
            item = parent[item]
        return item

    def union(first: int, second: int) -> None:
        root_first, root_second = find(first), find(second)
        if root_first != root_second:
            parent[max(root_first, root_second)] = min(root_first, root_second)

    padded = np.zeros((height, width + 2), dtype=np.int8)
    padded[:, 1:-1] = mask
    transitions = np.diff(padded, axis=1)
    start_ys, start_xs = np.nonzero(transitions == 1)
    end_xs = np.nonzero(transitions == -1)[1]
    previous: list[tuple[int, int, int]] = []  # x0, x1, provisional id
    current: list[tuple[int, int, int]] = []
    current_y = -2
    prev_index = 0
    for y, x0, x1 in zip(
        start_ys.tolist(), start_xs.tolist(), end_xs.tolist(), strict=True
    ):
        if y != current_y:
            previous = current if y == current_y + 1 else []
            current = []
            current_y = y
            prev_index = 0
        provisional = len(parent)
        parent.append(provisional)
        while prev_index < len(previous) and previous[prev_index][1] <= x0:
            prev_index += 1
        scan = prev_index
        while scan < len(previous) and previous[scan][0] < x1:
            other = previous[scan][2]
            root = other
            while parent[root] != root:
                parent[root] = parent[parent[root]]
                root = parent[root]
            if root != provisional:
                # provisional is its own root at creation; later unions in
                # this row may have attached it under a smaller root.
                own = provisional
                while parent[own] != own:
                    parent[own] = parent[parent[own]]
                    own = parent[own]
                if own != root:
                    parent[max(own, root)] = min(own, root)
            scan += 1
        runs.append((y, x0, x1, provisional))
        current.append((x0, x1, provisional))

    compact: dict[int, int] = {}
    areas: list[int] = []
    touches_border: list[bool] = []
    for y, x0, x1, provisional in runs:
        root = find(provisional)
        if root not in compact:
            compact[root] = len(areas) + 1
            areas.append(0)
            touches_border.append(False)
        label = compact[root]
        if labels is not None:
            labels[y, x0:x1] = label
        areas[label - 1] += x1 - x0
        if y == 0 or y == height - 1 or x0 == 0 or x1 == width:
            touches_border[label - 1] = True
    return labels, areas, touches_border


def _component_stats(mask: np.ndarray) -> tuple[list[int], list[bool]]:
    """Areas/border flags only; skips building the label image."""
    _, areas, touches = _label_components(mask, build_labels=False)
    return areas, touches


def _structured_region(region: np.ndarray, area: int) -> bool:
    """Heuristic semantic detail: elongated line or compact eye/window."""
    if area < 4:
        return False
    ys, xs = np.nonzero(region)
    height = int(ys.max() - ys.min() + 1)
    width = int(xs.max() - xs.min() + 1)
    elongation = max(height, width) / max(1, min(height, width))
    fill = area / (height * width)
    return (max(height, width) >= 5 and elongation >= 2.0) or (
        min(height, width) >= 2 and fill >= 0.45
    )


def _clean_mask(
    mask: np.ndarray,
    min_component_area: int,
    min_hole_area: int,
    protect_details: bool = False,
) -> tuple[np.ndarray, dict]:
    labels, areas, _ = _label_components(mask)
    removed = 0
    protected_components = 0
    keep = np.ones(len(areas) + 1, dtype=bool)
    for label, area in enumerate(areas, start=1):
        if area < min_component_area:
            if protect_details and _structured_region(labels == label, area):
                protected_components += 1
                continue
            keep[label] = False
            removed += 1
    cleaned = mask & keep[labels]

    background_labels, background_areas, touches_border = _label_components(~cleaned)
    filled = 0
    holes = 0
    protected_holes = 0
    fill = np.zeros(len(background_areas) + 1, dtype=bool)
    for label, (area, border) in enumerate(
        zip(background_areas, touches_border, strict=True), start=1
    ):
        if border:
            continue
        if area < min_hole_area:
            if protect_details and _structured_region(
                background_labels == label, area
            ):
                protected_holes += 1
                holes += 1
                continue
            fill[label] = True
            filled += 1
        else:
            holes += 1
    if filled:
        cleaned = cleaned | fill[background_labels]
    _, component_areas, _ = _label_components(cleaned, build_labels=False)
    return cleaned, {
        "component_count": len(component_areas),
        "hole_count": holes,
        "removed_component_count": removed,
        "filled_hole_count": filled,
        "protected_component_count": protected_components,
        "protected_hole_count": protected_holes,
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


def _boundary_loops(mask: np.ndarray) -> list[list[Point]]:
    """Trace exact pixel-edge boundary loops of a binary mask.

    Every exposed pixel side becomes a directed edge with the foreground on
    its right (screen coordinates, y down), so outer loops run clockwise and
    hole loops counter-clockwise.  At vertices where foreground pixels touch
    only diagonally, the successor edge is chosen by preferring a right turn,
    then straight, then left, which keeps such components in separate loops.
    Coordinates are pixel corners: a filled pixel (x, y) spans
    [x, x+1] x [y, y+1].
    """

    height, width = mask.shape
    edges_from: dict[Point, list[tuple[Point, Point]]] = defaultdict(list)
    all_edges: list[tuple[Point, Point]] = []

    def add(start: Point, end: Point) -> None:
        edge = (start, end)
        edges_from[start].append(edge)
        all_edges.append(edge)

    padded = np.zeros((height + 2, width + 2), dtype=bool)
    padded[1:-1, 1:-1] = mask
    interior = (
        padded[:-2, 1:-1] & padded[2:, 1:-1]
        & padded[1:-1, :-2] & padded[1:-1, 2:]
    )
    rows = [row.tobytes() for row in padded]
    ys, xs = np.nonzero(mask & ~interior)
    for y, x in zip(ys.tolist(), xs.tolist(), strict=True):
        if not rows[y][x + 1]:
            add((float(x), float(y)), (float(x + 1), float(y)))
        if not rows[y + 1][x + 2]:
            add((float(x + 1), float(y)), (float(x + 1), float(y + 1)))
        if not rows[y + 2][x + 1]:
            add((float(x + 1), float(y + 1)), (float(x), float(y + 1)))
        if not rows[y + 1][x]:
            add((float(x), float(y + 1)), (float(x), float(y)))

    direction = {(1.0, 0.0): 0, (0.0, 1.0): 1, (-1.0, 0.0): 2, (0.0, -1.0): 3}
    turn_rank = {1: 0, 0: 1, 3: 2, 2: 3}  # right, straight, left, back
    unused = set(all_edges)
    loops: list[list[Point]] = []
    while unused:
        edge = next(iter(unused))
        unused.remove(edge)
        start = edge[0]
        loop = [start]
        current = edge
        while current[1] != start:
            loop.append(current[1])
            heading = direction[
                (current[1][0] - current[0][0], current[1][1] - current[0][1])
            ]
            candidates = [e for e in edges_from[current[1]] if e in unused]
            if not candidates:
                break

            def rank(candidate: tuple[Point, Point], heading: int = heading) -> int:
                nxt = direction[
                    (
                        candidate[1][0] - candidate[0][0],
                        candidate[1][1] - candidate[0][1],
                    )
                ]
                return turn_rank[(nxt - heading) % 4]

            current = min(candidates, key=rank)
            unused.remove(current)
        if len(loop) >= 4:
            loops.append(loop)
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


def _cubic_basis(steps: int) -> np.ndarray:
    """Bernstein coefficients for t = 0..1 in ``steps`` intervals.

    Computed with the same float operations as ``_cubic_point`` so sampled
    points are bit-identical to the scalar version.
    """
    basis = np.empty((steps + 1, 4), dtype=np.float64)
    for index in range(steps + 1):
        t = index / steps
        mt = 1.0 - t
        basis[index] = (mt**3, 3 * mt**2 * t, 3 * mt * t**2, t**3)
    return basis


_CUBIC_BASIS_24 = _cubic_basis(24)
_CUBIC_BASIS_32 = _cubic_basis(32)
_CUBIC_BASIS_40 = _cubic_basis(40)


def _cubic_samples(p0, p1, p2, p3, basis: np.ndarray) -> np.ndarray:
    return (
        basis[:, 0:1] * np.asarray(p0, dtype=np.float64)
        + basis[:, 1:2] * np.asarray(p1, dtype=np.float64)
        + basis[:, 2:3] * np.asarray(p2, dtype=np.float64)
        + basis[:, 3:4] * np.asarray(p3, dtype=np.float64)
    )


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


def _optimal_polygon_indices(
    loop: list[Point], penalty: float, max_span: int
) -> list[int]:
    """Choose polygon vertices by dynamic programming over the boundary.

    The cost of a candidate edge is the sum of squared perpendicular
    deviations of the boundary points it replaces, plus ``penalty`` per
    vertex, so the result is the cheapest polygon for that trade-off rather
    than a greedy simplification.  Prefix sums make every interval cost O(1).
    The ring is broken at its leftmost point; edges may span at most
    ``max_span`` boundary steps.
    """

    points = np.asarray(loop, dtype=np.float64)
    count = len(points)
    if count <= 4:
        return list(range(count))
    start = int(np.lexsort((points[:, 1], points[:, 0]))[0])
    ring = np.vstack([points[start:], points[:start], points[start : start + 1]])

    def prefix(values: np.ndarray) -> np.ndarray:
        return np.concatenate([[0.0], np.cumsum(values)])

    sum_x = prefix(ring[:, 0])
    sum_y = prefix(ring[:, 1])
    sum_xx = prefix(ring[:, 0] ** 2)
    sum_yy = prefix(ring[:, 1] ** 2)
    sum_xy = prefix(ring[:, 0] * ring[:, 1])

    # Edge SSE for every (start, end) pair within max_span, vectorised by
    # offset so the sequential DP scan below is a lean argmin per end.
    # Elementwise formulas are unchanged, so costs are bit-identical.
    span_limit = min(max_span, count)
    # sse_by_end[end, start]: contiguous rows for the DP scan.
    sse_by_end = np.full((count + 1, count + 1), np.inf)
    ring_x = ring[:, 0]
    ring_y = ring[:, 1]
    for offset in range(1, span_limit + 1):
        n = count + 1 - offset
        sizes = float(offset + 1)
        sx = sum_x[offset + 1 : offset + 1 + n] - sum_x[:n]
        sy = sum_y[offset + 1 : offset + 1 + n] - sum_y[:n]
        sxx = sum_xx[offset + 1 : offset + 1 + n] - sum_xx[:n]
        syy = sum_yy[offset + 1 : offset + 1 + n] - sum_yy[:n]
        sxy = sum_xy[offset + 1 : offset + 1 + n] - sum_xy[:n]
        ax = ring_x[:n]
        ay = ring_y[:n]
        vx = ring_x[offset : offset + n] - ax
        vy = ring_y[offset : offset + n] - ay
        cross_offset = ax * vy - ay * vx
        cross_sse = (
            vy * vy * sxx
            + vx * vx * syy
            - 2 * vx * vy * sxy
            - 2 * cross_offset * (vy * sx - vx * sy)
            + sizes * cross_offset**2
        )
        length_sq = vx * vx + vy * vy
        rows = np.arange(offset, offset + n)
        sse_by_end[rows, np.arange(n)] = np.where(
            length_sq > 1e-9,
            cross_sse / np.maximum(length_sq, 1e-9),
            np.inf,
        )

    best = np.full(count + 1, np.inf)
    best[0] = 0.0
    previous = np.full(count + 1, -1, dtype=int)
    for end in range(2, count + 1):
        first = max(0, end - max_span)
        totals = best[first:end] + sse_by_end[end, first:end] + penalty
        choice = int(np.argmin(totals))
        best[end] = totals[choice]
        previous[end] = first + choice

    if previous[count] < 0:
        return list(range(count))
    indices: list[int] = []
    end = count
    while end > 0:
        indices.append(end)
        end = int(previous[end])
    indices.append(0)
    ring_indices = indices[::-1][:-1]
    return sorted((start + index) % count for index in ring_indices)


def _fit_edge_cubic(chain: list[Point]) -> Segment:
    """Fit one cubic Bezier to a boundary chain with free control points.

    Control points come from linear least squares with the endpoints fixed,
    then points are reparameterised by their nearest sampled curve point and
    the fit is repeated, which measures geometric distance instead of the
    parameterisation error that makes staircase boundaries split excessively.
    """

    points = np.asarray(chain, dtype=np.float64)
    start, end = points[0], points[-1]
    steps = np.hypot(np.diff(points[:, 0]), np.diff(points[:, 1]))
    params = np.concatenate([[0.0], np.cumsum(steps)])
    params = params / (params[-1] or 1.0)
    control1 = start + (end - start) / 3
    control2 = start + 2 * (end - start) / 3
    for _ in range(3):
        rest = 1.0 - params
        basis1 = 3 * rest**2 * params
        basis2 = 3 * rest * params**2
        rhs = points - (rest**3)[:, None] * start - (params**3)[:, None] * end
        matrix = np.array(
            [
                [basis1 @ basis1, basis1 @ basis2],
                [basis1 @ basis2, basis2 @ basis2],
            ]
        )
        try:
            controls = np.linalg.solve(
                matrix, np.array([basis1 @ rhs, basis2 @ rhs])
            )
            control1, control2 = controls[0], controls[1]
        except np.linalg.LinAlgError:
            break
        samples = _cubic_samples(start, control1, control2, end, _CUBIC_BASIS_32)
        distances_sq = ((points[:, None, :] - samples[None, :, :]) ** 2).sum(axis=2)
        params = np.linspace(0.0, 1.0, 33)[np.argmin(distances_sq, axis=1)]
        params[0] = 0.0
        params[-1] = 1.0
    return ("C", tuple(control1), tuple(control2), tuple(end))


def _chain_between(loop: list[Point], first: int, last: int) -> list[Point]:
    if last > first:
        return loop[first : last + 1]
    return loop[first:] + loop[: last + 1]


def _cached_edge_segment(
    loop: list[Point],
    first: int,
    last: int,
    config: MonoVectorizeConfig,
    cache: dict[tuple[int, int], Segment] | None,
) -> Segment:
    """Edge segment for a boundary chain, memoised per loop.

    The segment depends only on the chain endpoints and config flags that
    stay fixed while one loop is processed, yet prune/refit/fair passes
    recomputed it for every removal iteration and candidate.
    """
    if cache is None:
        return _optimal_edge_segment(_chain_between(loop, first, last), config)
    key = (first, last)
    segment = cache.get(key)
    if segment is None:
        segment = _optimal_edge_segment(_chain_between(loop, first, last), config)
        cache[key] = segment
    return segment


def _optimal_edge_segment(
    chain: list[Point], config: MonoVectorizeConfig
) -> Segment:
    """Line or selective cubic for one optimal-polygon edge chain."""

    scale = config.canvas_size / 512.0
    end = chain[-1]
    if not config.smooth or len(chain) <= 2:
        return ("L", end)
    points = np.asarray(chain, dtype=np.float64)
    chord = points[-1] - points[0]
    length = float(np.hypot(*chord))
    if length == 0:
        return ("L", end)
    deviations = np.abs(
        (points[:, 0] - points[0, 0]) * chord[1]
        - (points[:, 1] - points[0, 1]) * chord[0]
    ) / length
    chain_deviation = float(deviations.max(initial=0.0))
    if (
        chain_deviation > config.optimal_curve_deviation * scale
        and length > 10.0 * scale
    ):
        cubic = _fit_edge_cubic(chain)
        if config.curve_fairness:
            # Overshoot guard: free-control least squares turns a single
            # staircase step into an S-wave whose deviation from the chord
            # exceeds the boundary chain's own deviation.  Such a cubic is
            # less fair than the straight line it replaces.
            sampled = np.asarray(
                _sample_segments(chain[0], [cubic]), dtype=np.float64
            )
            sampled_deviation = np.abs(
                (sampled[:, 0] - points[0, 0]) * chord[1]
                - (sampled[:, 1] - points[0, 1]) * chord[0]
            ) / length
            if float(sampled_deviation.max(initial=0.0)) > (
                chain_deviation + 0.15 * scale
            ):
                return ("L", end)
        return cubic
    return ("L", end)



def _intent_candidates(
    loop: list[Point], config: MonoVectorizeConfig
) -> tuple[list[int], set[int]]:
    """Dominant points for Intent DP: optimal-polygon vertices at a finer
    penalty, persistent corners, and curvature-turn local maxima."""
    count = len(loop)
    scale = config.canvas_size / 512.0
    steps = [
        math.dist(loop[index], loop[(index + 1) % count])
        for index in range(count)
    ]
    mean_step = sum(steps) / count if count else 1.0
    penalty = config.optimal_path_penalty * scale * scale * mean_step
    candidates = set(
        _optimal_polygon_indices(
            loop, penalty * 0.45, config.optimal_path_max_span
        )
    )
    points = np.asarray(loop, dtype=np.float64)

    def turns(window: int) -> np.ndarray:
        before = np.roll(points, window, axis=0)
        after = np.roll(points, -window, axis=0)
        first = np.arctan2(points[:, 1] - before[:, 1], points[:, 0] - before[:, 0])
        second = np.arctan2(after[:, 1] - points[:, 1], after[:, 0] - points[:, 0])
        diff = np.abs(np.degrees(second - first)) % 360.0
        return np.minimum(diff, 360.0 - diff)

    turn8, turn12, turn16, turn32 = turns(8), turns(12), turns(16), turns(32)
    corners: set[int] = set()
    for index in range(count):
        if (turn16[index] >= 50.0 and turn32[index] >= 38.0) or (
            turn8[index] >= 75.0 and turn16[index] >= 55.0
        ):
            corners.add(index)
            candidates.add(index)
        if (
            turn12[index] >= 28.0
            and turn12[index] >= turn12[(index - 4) % count]
            and turn12[index] >= turn12[(index + 4) % count]
        ):
            candidates.add(index)
    ordered = sorted(candidates)
    if len(ordered) > 200:
        stride = len(ordered) / 200
        ordered = sorted(
            corners | {ordered[int(k * stride)] for k in range(200)}
        )
    return ordered, corners


def _arc_segment(chain: list[Point]) -> Segment | None:
    """Circular-arc action as one cubic, when the chain is arc-like."""
    points = np.asarray(chain, dtype=np.float64)
    if len(points) < 6:
        return None
    x, y = points[:, 0], points[:, 1]
    matrix = np.column_stack([2 * x, 2 * y, np.ones(len(points))])
    try:
        solution, *_ = np.linalg.lstsq(matrix, x * x + y * y, rcond=None)
    except np.linalg.LinAlgError:
        return None
    cx, cy, offset = solution
    radius = math.sqrt(max(offset + cx * cx + cy * cy, 0.0))
    if not 8.0 < radius < 900.0:
        return None
    deviation = np.abs(np.hypot(x - cx, y - cy) - radius)
    if float(deviation.max(initial=0.0)) > 1.6:
        return None
    start, end = points[0], points[-1]
    angle0 = math.atan2(start[1] - cy, start[0] - cx)
    angle1 = math.atan2(end[1] - cy, end[0] - cx)
    middle = points[len(points) // 2]
    angle_mid = math.atan2(middle[1] - cy, middle[0] - cx)

    def normalize_angle(angle: float) -> float:
        while angle <= -math.pi:
            angle += 2 * math.pi
        while angle > math.pi:
            angle -= 2 * math.pi
        return angle

    sweep = normalize_angle(angle1 - angle0)
    if abs(normalize_angle(angle_mid - angle0)) > abs(sweep) + 0.2:
        sweep = sweep - 2 * math.pi if sweep > 0 else sweep + 2 * math.pi
    if not 0.12 < abs(sweep) < 1.9:
        return None
    kappa = 4.0 / 3.0 * math.tan(sweep / 4.0)
    sign = 1.0 if sweep > 0 else -1.0

    def tangent(angle: float) -> np.ndarray:
        return np.array([-math.sin(angle), math.cos(angle)]) * sign

    control1 = start + tangent(angle0) * kappa * radius
    control2 = end - tangent(angle1) * kappa * radius
    return ("C", tuple(control1), tuple(control2), tuple(end))


def _intent_edge_actions(
    loop: list[Point], first: int, last: int, config: MonoVectorizeConfig,
    coverage: np.ndarray | None = None,
) -> list[tuple[Segment, float, float, float]]:
    """Line / arc / Hermite-cubic actions for one candidate edge.

    Cost is MDL: robust (Huber) residual of the boundary chain against the
    segment plus ``intent_dp_byte_weight`` times the real compact-SVG byte
    length of the segment.  Returns (segment, cost, outgoing angle,
    incoming angle) tuples.
    """
    chain = _chain_between(loop, first, last)
    if len(chain) < 2:
        return []
    start = chain[0]
    points = np.asarray(chain, dtype=np.float64)
    chord = points[-1] - points[0]
    length = float(np.hypot(*chord))
    actions: list[Segment] = [("L", chain[-1])]
    if length > 10.0:
        deviation = np.abs(
            (points[:, 0] - points[0, 0]) * chord[1]
            - (points[:, 1] - points[0, 1]) * chord[0]
        ) / length
        chain_deviation = float(deviation.max(initial=0.0))
        if chain_deviation > config.optimal_curve_deviation:
            reach = max(1, len(chain) // 7)
            tangent0 = np.asarray(chain[reach], dtype=np.float64) - points[0]
            tangent0 = tangent0 / max(float(np.hypot(*tangent0)), 1e-9)
            tangent1 = points[-1] - np.asarray(chain[-1 - reach], dtype=np.float64)
            tangent1 = tangent1 / max(float(np.hypot(*tangent1)), 1e-9)
            cubic: Segment = (
                "C",
                tuple(points[0] + tangent0 * length / 3.0),
                tuple(points[-1] - tangent1 * length / 3.0),
                tuple(points[-1]),
            )
            if config.curve_fairness:
                sampled = np.asarray(_sample_segments(start, [cubic]), dtype=np.float64)
                sampled_deviation = np.abs(
                    (sampled[:, 0] - points[0, 0]) * chord[1]
                    - (sampled[:, 1] - points[0, 1]) * chord[0]
                ) / length
                if float(sampled_deviation.max(initial=0.0)) <= (
                    chain_deviation + 0.15
                ):
                    actions.append(cubic)
            else:
                actions.append(cubic)
            arc = _arc_segment(chain)
            if arc is not None:
                actions.append(arc)
    chain_points = points[:: max(1, len(chain) // 60)]
    priced = []
    for segment in actions:
        sampled = np.asarray(_sample_segments(start, [segment]), dtype=np.float64)
        distances = np.sqrt(
            ((chain_points[:, None, :] - sampled[None, :, :]) ** 2).sum(axis=2)
        ).min(axis=1)
        huber = np.where(distances <= 1.5, distances**2, 3.0 * distances - 2.25)
        if coverage is not None:
            # Bilinear coverage certainty at chain points (canvas coords).
            xs = np.clip(chain_points[:, 0], 0, coverage.shape[1] - 1.001)
            ys = np.clip(chain_points[:, 1], 0, coverage.shape[0] - 1.001)
            x0, y0 = xs.astype(int), ys.astype(int)
            fx, fy = xs - x0, ys - y0
            alpha = (
                coverage[y0, x0] * (1 - fx) * (1 - fy)
                + coverage[y0, x0 + 1] * fx * (1 - fy)
                + coverage[y0 + 1, x0] * (1 - fx) * fy
                + coverage[y0 + 1, x0 + 1] * fx * fy
            )
            certainty = 0.35 + 0.65 * np.abs(2.0 * alpha - 1.0)
            huber = huber * certainty
        residual = float(huber.sum())
        byte_count = len(_compact_path_data(start, [segment], 0.1))
        _, incoming, outgoing, _ = _segment_endpoint_tangents(start, [segment])
        priced.append(
            (
                segment,
                residual + config.intent_dp_byte_weight * byte_count,
                outgoing[0],
                incoming[0],
            )
        )
    return priced


def _intent_loop_path(
    loop: list[Point], config: MonoVectorizeConfig,
    coverage: np.ndarray | None = None,
) -> tuple[Point, list[Segment]] | None:
    """Intent DP over dominant points with tangent-class state.

    The state is (candidate position, incoming tangent class of 22.5
    degrees); transitions pay the MDL edge cost plus a quadratic tangent
    -jump penalty, waived at persistent corners where a designed corner
    may turn freely.  The ring is broken at the first candidate and the
    closing edge returns to it.
    """
    candidates, corners = _intent_candidates(loop, config)
    count = len(candidates)
    if count < 3:
        return None
    ring = len(loop)
    max_candidate_span = 10
    max_boundary_span = 220
    edges: dict[tuple[int, int], list[tuple[Segment, float, float, float]]] = {}
    for first in range(count):
        for last in range(first + 1, min(count, first + max_candidate_span + 1)):
            span = (candidates[last] - candidates[first]) % ring
            if span == 0 or span > max_boundary_span:
                continue
            actions = _intent_edge_actions(
                loop, candidates[first], candidates[last], config, coverage
            )
            if actions:
                edges[(first, last)] = actions
        if first > 0:
            span = (candidates[0] - candidates[first]) % ring
            if 0 < span <= max_boundary_span:
                actions = _intent_edge_actions(
                    loop, candidates[first], candidates[0], config, coverage
                )
                if actions:
                    edges[(first, count)] = actions

    def tangent_class(angle: float) -> int:
        return int(round(angle / 22.5)) % 16

    # dp[position][tangent class] = (cost, previous position, previous
    # class, segment); position == count is the closing return to start.
    dp: list[dict] = [dict() for _ in range(count + 1)]
    dp[0][None] = (0.0, None, None, None)
    for first in range(count):
        if not dp[first]:
            continue
        for last in range(first + 1, min(count + 1, first + max_candidate_span + 1)):
            actions = edges.get((first, last))
            if not actions:
                continue
            for segment, cost, outgoing, incoming in actions:
                cls = tangent_class(incoming)
                for previous_class, (previous_cost, _, _, _) in list(
                    dp[first].items()
                ):
                    jump_penalty = 0.0
                    if previous_class is not None and candidates[first] not in corners:
                        jump = _angle_difference(previous_class * 22.5, outgoing)
                        jump_penalty = (
                            config.intent_dp_curvature_weight * jump * jump / 10.0
                        )
                    total = previous_cost + cost + jump_penalty
                    current = dp[last].get(cls)
                    if current is None or total < current[0]:
                        dp[last][cls] = (total, first, previous_class, segment)
    if not dp[count]:
        return None
    best_class = min(dp[count], key=lambda cls: dp[count][cls][0])
    segments: list[Segment] = []
    position, cls = count, best_class
    while position > 0:
        _, previous_position, previous_class, segment = dp[position][cls]
        segments.append(segment)
        position, cls = previous_position, previous_class
    segments.reverse()
    return loop[candidates[0]], segments


def _optimal_loop_path(
    loop: list[Point], config: MonoVectorizeConfig,
    coverage: np.ndarray | None = None,
) -> tuple[Point, list[Segment], list[Point]]:
    """Optimal-polygon path for one exact boundary loop.

    Straight polygon edges stay lines; an edge becomes a cubic only when the
    boundary deviates from the chord by more than
    ``optimal_curve_deviation`` and the edge is long enough for a curve to
    help, which keeps file size and command count down.
    """

    scale = config.canvas_size / 512.0
    # The penalty was tuned for boundary steps of about one canvas pixel.
    # Squared-deviation sums grow with step length, so scale the penalty by
    # the mean step to keep behaviour stable for smaller source rasters.
    steps = [
        math.dist(loop[index], loop[(index + 1) % len(loop)])
        for index in range(len(loop))
    ]
    mean_step = sum(steps) / len(steps) if steps else 1.0
    penalty = config.optimal_path_penalty * scale * scale * mean_step
    indices = _optimal_polygon_indices(loop, penalty, config.optimal_path_max_span)
    vertices = [loop[index] for index in indices]
    edge_cache: dict[tuple[int, int], Segment] = {}
    segments = [
        _cached_edge_segment(
            loop,
            indices[position],
            indices[(position + 1) % len(indices)],
            config,
            edge_cache,
        )
        for position in range(len(indices))
    ]
    info = {"continuity_accepted": False, "continuity_repairs": 0,
            "intent_accepted": False, "fair_accepted": False}
    start = vertices[0]
    if config.continuity and config.smooth:
        if config.fair_curve:
            # Per-loop fair-curve gate: the fair candidate must earn its
            # smoothing.  It wins only when heading fairness improves
            # materially (or the loop simplifies a lot without getting
            # less fair), topology is unchanged and render-back IoU
            # stays within a small explicit budget versus the standard
            # continuity path.  Detailed small loops where smoothing
            # would erase intended structure keep the standard path.
            pruned = _prune_glitch_vertices(loop, indices, config, edge_cache)
            std = _continuity_refit(
                loop, indices, list(vertices), list(segments),
                replace(config, fair_curve=False), pruned_indices=pruned,
                edge_cache=edge_cache,
            )
            fair = _continuity_refit(
                loop, indices, list(vertices), list(segments), config,
                pruned_indices=pruned, edge_cache=edge_cache,
            )
            std_fairness = _fairness_score(std[0], std[1])
            fair_fairness = _fairness_score(fair[0], fair[1])
            earns = (
                fair_fairness <= std_fairness * 0.92
                or (
                    len(fair[1]) <= 0.85 * len(std[1])
                    and fair_fairness <= std_fairness
                )
            ) and len(fair[1]) <= len(std[1]) + max(2, len(std[1]) // 10)
            # Pre-gate: raster IoU/topology only when fairness already earns
            # the smoothing; the acceptance outcome is unchanged.
            topology_same = False
            fair_iou = std_iou = 0.0
            if earns:
                std_sampled = _sample_segments(std[0], std[1])
                fair_sampled = _sample_segments(fair[0], fair[1])
                std_iou = _loop_iou(loop, std_sampled, config.canvas_size)
                fair_iou = _loop_iou(loop, fair_sampled, config.canvas_size)
                topology_same = _loop_topology(
                    fair_sampled, config.canvas_size
                ) == _loop_topology(std_sampled, config.canvas_size)
            if (
                topology_same
                and earns
                and fair_iou >= std_iou - 0.0035
            ):
                start, segments, vertices, accepted, repairs = fair
                info["fair_accepted"] = True
            else:
                start, segments, vertices, accepted, repairs = std
        else:
            start, segments, vertices, accepted, repairs = _continuity_refit(
                loop, indices, vertices, segments, config, edge_cache=edge_cache
            )
        info["continuity_accepted"] = accepted
        info["continuity_repairs"] = repairs
    if config.intent_dp and config.smooth:
        intent = _intent_loop_path(loop, config, coverage)
        if intent is not None:
            intent_start, intent_segments = intent
            standard_iou = _loop_iou(
                loop, _sample_segments(start, segments), config.canvas_size
            )
            intent_sampled = _sample_segments(intent_start, intent_segments)
            intent_iou = _loop_iou(loop, intent_sampled, config.canvas_size)
            # Acceptance gates: fidelity and topology must not regress
            # against the v2.2.0 path, and the Intent result must actually
            # simplify (fewer segments) or match fidelity, so thin details
            # and the fairness/leg fixes are never traded away silently.
            if (
                intent_iou >= standard_iou - 0.0008
                and _loop_topology(intent_sampled, config.canvas_size)
                == _loop_topology(
                    _sample_segments(start, segments), config.canvas_size
                )
                and (
                    len(intent_segments) < len(segments)
                    or intent_iou >= standard_iou
                )
            ):
                start, segments = intent_start, intent_segments
                vertices = [start] + [_segment_end(seg) for seg in segments]
                info["intent_accepted"] = True
    return start, segments, vertices, info


def _direction_angle(vector: Point) -> float:
    return math.degrees(math.atan2(vector[1], vector[0]))


def _angle_difference(first: float, second: float) -> float:
    difference = abs(first - second) % 360.0
    return min(difference, 360.0 - difference)


def _segment_endpoint_tangents(
    start: Point, segments: list[Segment]
) -> tuple[list[Point], list[float], list[float], list[float]]:
    """Return vertices, incoming/outgoing tangent angles and chord lengths."""

    vertices = [start]
    incoming: list[float] = []
    outgoing: list[float] = []
    lengths: list[float] = []
    current = start
    for segment in segments:
        if segment[0] == "L":
            end = segment[1]
            out_vector = (end[0] - current[0], end[1] - current[1])
            in_vector = out_vector
        elif segment[0] == "Q":
            _, control, end = segment
            out_vector = (control[0] - current[0], control[1] - current[1])
            in_vector = (end[0] - control[0], end[1] - control[1])
        else:
            _, control1, control2, end = segment
            out_vector = (control1[0] - current[0], control1[1] - current[1])
            in_vector = (end[0] - control2[0], end[1] - control2[1])
        outgoing.append(_direction_angle(out_vector))
        incoming.append(_direction_angle(in_vector))
        lengths.append(math.dist(current, end))
        vertices.append(end)
        current = end
    return vertices, incoming, outgoing, lengths


def _boundary_turn(loop: list[Point], index: int, window: int) -> float:
    """Turn measured over a boundary window, in boundary steps."""

    count = len(loop)
    if count < 5:
        return 0.0
    window = max(1, min(window, count // 2))
    point = loop[index]
    before = loop[(index - window) % count]
    after = loop[(index + window) % count]
    return _angle_difference(
        _direction_angle((point[0] - before[0], point[1] - before[1])),
        _direction_angle((after[0] - point[0], after[1] - point[1])),
    )


def _persistent_corner(loop: list[Point], index: int) -> bool:
    """Distinguish a designed corner from an isolated staircase glitch.

    A designed corner keeps turning when the measurement window grows.  A
    one-pixel offset or dot turns sharply only at the smallest scale and
    then the boundary resumes its earlier heading, so its turn decays.
    """

    turn8 = _boundary_turn(loop, index, 8)
    turn16 = _boundary_turn(loop, index, 16)
    turn32 = _boundary_turn(loop, index, 32)
    return (turn16 >= 50.0 and turn32 >= 38.0) or (
        turn8 >= 75.0 and turn16 >= 55.0
    )


def _predicted_tangent(chain: list[Point], position: int, scale: float) -> Point:
    """Estimate the intended heading from several boundary scales.

    Headings from short, medium and long chords around the anchor are
    averaged as unit vectors.  The long chords predict where the stroke was
    going before a one-pixel interruption; the short chord keeps genuine
    local curvature.  At run ends only the available side is used, which
    preserves the corner at the boundary of a smooth run.
    """

    count = len(chain)
    if count < 2:
        return (1.0, 0.0)

    def at_distance(direction: int, target: float) -> Point:
        travelled = 0.0
        index = position
        while 0 <= index + direction < count:
            nxt = index + direction
            step = math.dist(chain[index], chain[nxt])
            if travelled + step >= target:
                ratio = (target - travelled) / step if step else 0.0
                return (
                    chain[index][0] + ratio * (chain[nxt][0] - chain[index][0]),
                    chain[index][1] + ratio * (chain[nxt][1] - chain[index][1]),
                )
            travelled += step
            index = nxt
        return chain[index]

    weighted = np.zeros(2)
    for window, weight in ((6.0, 1.0), (12.0, 2.0), (24.0, 2.0)):
        before = at_distance(-1, window * scale)
        after = at_distance(1, window * scale)
        vector = np.array([after[0] - before[0], after[1] - before[1]])
        norm = float(np.hypot(*vector))
        if norm > 1e-9:
            weighted += weight * vector / norm
    if float(np.hypot(*weighted)) < 1e-9:
        before = chain[max(0, position - 1)]
        after = chain[min(count - 1, position + 1)]
        return _unit((after[0] - before[0], after[1] - before[1]))
    return _unit((float(weighted[0]), float(weighted[1])))

def _smoothed_anchor(chain: list[Point], position: int, scale: float) -> Point:
    """Move an interior anchor a little toward its local boundary centroid.

    This removes the residual one-pixel sideways offset of a restarted
    stroke.  Movement is capped, and run endpoints (persistent corners) are
    never moved by the caller.
    """

    point = chain[position]
    neighbours = chain[max(0, position - 3) : position + 4]
    centroid = (
        sum(item[0] for item in neighbours) / len(neighbours),
        sum(item[1] for item in neighbours) / len(neighbours),
    )
    offset = (centroid[0] - point[0], centroid[1] - point[1])
    distance = math.hypot(*offset)
    cap = 0.7 * scale
    if distance > cap and distance > 0:
        offset = (offset[0] * cap / distance, offset[1] * cap / distance)
    return (point[0] + offset[0], point[1] + offset[1])


def _fair_anchor(
    chain: list[Point], position: int, scale: float, window: float
) -> Point:
    """Quadratic local estimate of the intended stroke at an anchor.

    A weighted quadratic fit of x(s), y(s) over +/- ``window`` px of arc
    (Savitzky-Golay) preserves genuine curvature trend while averaging
    out the one-pixel raster noise that otherwise becomes a visible
    bump at every continuity split anchor.  Movement is capped.
    """

    point = chain[position]
    limit = window * scale
    offsets: list[float] = [0.0]
    points: list[Point] = [point]
    for direction in (-1, 1):
        travelled = 0.0
        index = position
        while 0 <= index + direction < len(chain):
            nxt = index + direction
            step = math.dist(chain[index], chain[nxt])
            travelled += step
            if travelled > limit:
                break
            offsets.append(direction * travelled)
            points.append(chain[nxt])
            index = nxt
    if len(points) < 7:
        return _smoothed_anchor(chain, position, scale)
    s_values = np.asarray(offsets, dtype=np.float64)
    coords = np.asarray(points, dtype=np.float64)
    weights = np.maximum(0.05, 1.0 - np.abs(s_values) / max(limit, 1e-9))
    design = np.column_stack([np.ones_like(s_values), s_values, s_values**2])
    weighted = design * np.sqrt(weights)[:, None]
    try:
        coeffs, *_ = np.linalg.lstsq(
            weighted, coords * np.sqrt(weights)[:, None], rcond=None
        )
    except np.linalg.LinAlgError:
        return _smoothed_anchor(chain, position, scale)
    estimate = coeffs[0]
    offset = estimate - np.asarray(point)
    distance = float(np.hypot(*offset))
    cap = 1.6 * scale
    if distance > cap and distance > 0:
        offset = offset * cap / distance
    moved = np.asarray(point) + offset
    return (float(moved[0]), float(moved[1]))


def _fit_predictive_span(
    chain: list[Point],
    config: MonoVectorizeConfig,
    scale: float,
    *,
    start_position: int = 0,
    end_position: int | None = None,
    move_start: bool = False,
    move_end: bool = False,
    depth: int = 0,
) -> list[Segment]:
    """Fit one smooth run as G1 cubic Hermite spans with predicted tangents.

    The whole run is fitted jointly instead of segment by segment: every
    interior anchor receives one predicted tangent, estimated from the full
    run on both sides of the anchor, shared by the cubic before and after
    it, so tangent continuity is exact there by construction.  Control-point
    distances along those tangents are fitted by least squares.  A span is
    split at its largest geometric error when a single cubic cannot follow
    the boundary within the tolerance, which keeps genuine curvature.
    """

    if end_position is None:
        end_position = len(chain) - 1
    span = chain[start_position : end_position + 1]
    if len(span) < 2:
        return []
    fair = config.fair_curve
    start = (
        _fair_anchor(chain, start_position, scale, config.fair_curve_window)
        if move_start and fair
        else _smoothed_anchor(chain, start_position, scale)
        if move_start
        else chain[start_position]
    )
    end = (
        _fair_anchor(chain, end_position, scale, config.fair_curve_window)
        if move_end and fair
        else _smoothed_anchor(chain, end_position, scale)
        if move_end
        else chain[end_position]
    )
    chord = math.dist(start, end)
    arc = sum(math.dist(a, b) for a, b in zip(span, span[1:], strict=False))
    points = np.asarray(span, dtype=np.float64)

    # A run that is already straight within a sub-pixel band becomes one
    # line; this is what removes restarted-stroke offsets on long straights.
    if chord > 0:
        direction = np.array([end[0] - start[0], end[1] - start[1]]) / chord
        deviations = np.abs(
            (points[:, 0] - start[0]) * direction[1]
            - (points[:, 1] - start[1]) * direction[0]
        )
        if float(deviations.max(initial=0.0)) <= (1.1 if fair else 0.8) * scale:
            return [("L", end)]

    start_tangent = _predicted_tangent(chain, start_position, scale)
    end_tangent = _predicted_tangent(chain, end_position, scale)
    # Least-squares control distances along the predicted tangents, with
    # chord-length parameterisation of the boundary span.
    steps = np.hypot(np.diff(points[:, 0]), np.diff(points[:, 1]))
    params = np.concatenate([[0.0], np.cumsum(steps)])
    params = params / (params[-1] or 1.0)
    rest = 1.0 - params
    basis1 = 3 * rest**2 * params
    basis2 = 3 * rest * params**2
    start_array = np.array(start)
    end_array = np.array(end)
    rhs = (
        points
        - (rest**3 + basis1)[:, None] * start_array
        - (basis2 + params**3)[:, None] * end_array
    )
    tangent1 = np.array(start_tangent)
    tangent2 = np.array(end_tangent)
    matrix = np.array(
        [
            [basis1 @ basis1, -(basis1 @ basis2) * float(tangent1 @ tangent2)],
            [-(basis1 @ basis2) * float(tangent1 @ tangent2), basis2 @ basis2],
        ]
    )
    vector = np.array(
        [basis1 @ (rhs @ tangent1), -(basis2 @ (rhs @ tangent2))]
    )
    if fair:
        # Clothoid prior: control distances near chord/3 give near-
        # constant curvature; penalise wild asymmetry that reads as
        # heading wiggle even when endpoints and tangents are fair.
        ridge = 0.20 * np.diag(matrix).copy()
        matrix = matrix + np.diag(ridge)
        vector = vector + ridge * (chord / 3.0)
    try:
        alpha1, alpha2 = np.linalg.solve(matrix, vector)
    except np.linalg.LinAlgError:
        alpha1 = alpha2 = chord / 3.0
    limit = max(chord * 0.75, 1.0)
    alpha1 = float(max(0.0, min(limit, alpha1)))
    alpha2 = float(max(0.0, min(limit, alpha2)))
    control1 = (start[0] + start_tangent[0] * alpha1,
                start[1] + start_tangent[1] * alpha1)
    control2 = (end[0] - end_tangent[0] * alpha2,
                end[1] - end_tangent[1] * alpha2)
    samples = _cubic_samples(start, control1, control2, end, _CUBIC_BASIS_40)
    distances_sq = ((points[:, None, :] - samples[None, :, :]) ** 2).sum(
        axis=2
    ).min(axis=1)
    split = int(np.argmax(distances_sq))
    distances = np.sqrt(distances_sq)
    tolerance = (
        max(config.continuity_tolerance, config.fair_curve_tolerance)
        if fair
        else config.continuity_tolerance
    ) * scale
    if (
        float(distances[split]) > tolerance
        and arc > 12.0 * scale
        and 1 <= split <= len(span) - 2
        and depth < 10
    ):
        middle = start_position + split
        return _fit_predictive_span(
            chain, config, scale,
            start_position=start_position, end_position=middle,
            move_start=move_start, move_end=fair, depth=depth + 1,
        ) + _fit_predictive_span(
            chain, config, scale,
            start_position=middle, end_position=end_position,
            move_start=fair, move_end=move_end, depth=depth + 1,
        )
    return [("C", control1, control2, end)]

def _continuity_score(
    start: Point, segments: list[Segment], corner_vertices: set[int]
) -> float:
    """Weighted tangent-jump score outside persistent corners."""

    _, incoming, outgoing, lengths = _segment_endpoint_tangents(start, segments)
    score = 0.0
    for index in range(len(segments)):
        if index in corner_vertices:
            continue
        jump = _angle_difference(incoming[index - 1], outgoing[index])
        weight = min(lengths[index - 1], lengths[index], 20.0) / 20.0
        score += max(0.0, jump - 12.0) * (0.25 + weight)
    return score


def _open_run_score(start: Point, segments: list[Segment]) -> float:
    """Tangent-jump score of the interior joins of one open run."""

    if len(segments) < 2:
        return 0.0
    _, incoming, outgoing, lengths = _segment_endpoint_tangents(start, segments)
    score = 0.0
    for index in range(1, len(segments)):
        jump = _angle_difference(incoming[index - 1], outgoing[index])
        weight = min(lengths[index - 1], lengths[index], 20.0) / 20.0
        score += max(0.0, jump - 12.0) * (0.25 + weight)
    return score


def _fairness_score(start: Point, segments: list[Segment]) -> float:
    """Heading-wiggle score: deviation from locally smoothed heading.

    Tangent-jump scores are blind to low-frequency waviness whose joins
    each turn by only a few degrees, yet the eye reads that waviness as a
    ragged line.  Sampling the path every few pixels and comparing each
    heading with a circular moving average over roughly +/-16 px measures
    exactly that oscillation, while a genuinely turning smooth curve
    stays close to its local average heading.
    """

    points = _sample_segments(start, segments)
    if len(points) < 3:
        return 0.0
    resampled = [points[0]]
    travelled = 0.0
    for first, second in zip(points, points[1:], strict=False):
        travelled += math.dist(first, second)
        if travelled >= 4.0:
            resampled.append(second)
            travelled = 0.0
    if len(resampled) < 3:
        return 0.0
    headings = [
        math.atan2(second[1] - first[1], second[0] - first[0])
        for first, second in zip(resampled, resampled[1:], strict=False)
    ]
    total = 0.0
    for index, heading in enumerate(headings):
        window = headings[max(0, index - 4) : index + 5]
        average = math.atan2(
            sum(math.sin(item) for item in window),
            sum(math.cos(item) for item in window),
        )
        total += abs((heading - average + math.pi) % (2 * math.pi) - math.pi)
    return math.degrees(total)


def _chain_deviation(
    chain: list[Point],
    start: Point,
    segments: list[Segment],
    cap: float | None = None,
) -> float:
    sampled = np.asarray(_sample_segments(start, segments), dtype=np.float64)
    points = np.asarray(chain, dtype=np.float64)
    if len(sampled) < 2 or len(points) == 0:
        return float("inf")
    # Distance to the sampled polyline, not merely to its sample points:
    # point-to-point distance overestimates deviation on long spans.
    starts = sampled[:-1]
    vectors = sampled[1:] - starts
    lengths_sq = (vectors**2).sum(axis=1)
    worst_sq = 0.0
    for begin in range(0, len(points), 64):
        chunk = points[begin : begin + 64]
        relative = chunk[:, None, :] - starts[None, :, :]
        ratios = np.where(
            lengths_sq > 0,
            (relative * vectors[None, :, :]).sum(axis=2)
            / np.maximum(lengths_sq, 1e-12),
            0.0,
        )
        ratios = np.clip(ratios, 0.0, 1.0)
        projections = starts[None, :, :] + ratios[:, :, None] * vectors[None, :, :]
        nearest_sq = ((chunk[:, None, :] - projections) ** 2).sum(axis=2).min(axis=1)
        if len(nearest_sq):
            worst_sq = max(worst_sq, float(nearest_sq.max()))
            if cap is not None and worst_sq > cap * cap:
                return math.sqrt(worst_sq)
    return math.sqrt(worst_sq)


def _repair_glitch_joins(
    loop: list[Point],
    start: Point,
    segments: list[Segment],
    vertices: list[Point],
    anchor_vertices: set[Point],
    config: MonoVectorizeConfig,
) -> tuple[Point, list[Segment], list[Point], int]:
    """Locally refit spans around isolated tangent breaks.

    A glitch is a join whose tangent jump is much larger than the turn the
    boundary itself makes over a long window: the stroke was heading one
    way, interrupted, and resumed slightly displaced.  The four segments
    around such a join are replaced by a predictive-tangent refit of the
    underlying boundary chain, with tangents estimated from boundary
    context beyond the span so the repair does not move the break to its
    own endpoints.  Persistent corners are never repaired away.
    """

    scale = config.canvas_size / 512.0
    loop_array = np.asarray(loop, dtype=np.float64)
    repairs = 0
    failed: set[Point] = set()
    for _ in range(24):
        count = len(segments)
        if count < 8:
            break
        _, incoming, outgoing, lengths = _segment_endpoint_tangents(start, segments)
        worst_index = -1
        worst_excess = 20.0
        for index, vertex in enumerate(vertices):
            if vertex in anchor_vertices or vertex in failed:
                continue
            jump = _angle_difference(incoming[index - 1], outgoing[index])
            if jump <= 25.0 or max(lengths[index - 1], lengths[index]) < 10.0 * scale:
                continue
            nearest = int(
                np.argmin(((loop_array - np.asarray(vertex)) ** 2).sum(axis=1))
            )
            predicted_turn = _boundary_turn(loop, nearest, 32)
            excess = jump - predicted_turn
            if excess > worst_excess:
                worst_excess = excess
                worst_index = index
        if worst_index < 0:
            break
        # Rotate the ring so the repair span does not wrap.
        if worst_index < 2 or worst_index >= count - 2:
            shift = count // 2
            segments = segments[shift:] + segments[:shift]
            vertices = vertices[shift:] + vertices[:shift]
            start = vertices[0]
            worst_index = (worst_index - shift) % count
        first = worst_index - 2
        last = worst_index + 2
        span_start = vertices[first]
        span_end = vertices[last % count]
        start_index = int(
            np.argmin(((loop_array - np.asarray(span_start)) ** 2).sum(axis=1))
        )
        end_index = int(
            np.argmin(((loop_array - np.asarray(span_end)) ** 2).sum(axis=1))
        )
        if end_index > start_index:
            chain = loop[start_index : end_index + 1]
        else:
            chain = loop[start_index:] + loop[: end_index + 1]
        if len(chain) < 8:
            failed.add(vertices[worst_index])
            continue
        # Boundary context on both sides for tangent prediction.
        context = 40
        extended = [
            loop[(start_index - context + offset) % len(loop)]
            for offset in range(len(chain) + 2 * context)
        ]
        replacement = _fit_predictive_span(
            extended,
            config,
            scale,
            start_position=context,
            end_position=context + len(chain) - 1,
        )
        if not replacement or len(replacement) > 6:
            failed.add(vertices[worst_index])
            continue
        # Local fidelity guard: the repaired span must stay near the
        # boundary chain it replaces.
        if _chain_deviation(chain, span_start, replacement, cap=3.0 * scale) > 3.0 * scale:
            failed.add(vertices[worst_index])
            continue
        new_vertices = vertices[: first + 1]
        current = span_start
        for segment in replacement[:-1]:
            current = segment[-1]
            new_vertices.append(current)
        new_vertices.extend(vertices[last % count :] if last < count else vertices[: last - count + 1])
        # When last == count the end vertex is vertices[0], already the
        # ring start; the slice above would duplicate it.
        if last == count:
            new_vertices = vertices[: first + 1] + new_vertices[first + 1 :]
        segments = segments[:first] + replacement + segments[last:]
        vertices = new_vertices[: len(segments)]
        start = vertices[0]
        repairs += 1
    return start, segments, vertices, repairs

def _prune_glitch_vertices(
    loop: list[Point],
    indices: list[int],
    config: MonoVectorizeConfig,
    edge_cache: dict[tuple[int, int], Segment] | None = None,
) -> list[int]:
    """Remove vertices that interrupt an otherwise predictable stroke.

    A vertex is pruned when its tangent jump far exceeds the turn the
    boundary makes over a long window and the merged boundary chain can be
    represented within a small deviation.  This is the restarted-pencil
    case: the vertex exists because the raster stroke shifted by a pixel,
    not because the intended line turned there.  Persistent corners are
    never pruned.
    """

    scale = config.canvas_size / 512.0
    indices = list(indices)
    max_removals = max(1, len(indices) // 3)
    removals = 0
    while removals < max_removals and len(indices) > 6:
        vertices = [loop[index] for index in indices]
        segments = [
            _cached_edge_segment(
                loop,
                indices[position],
                indices[(position + 1) % len(indices)],
                config,
                edge_cache,
            )
            for position in range(len(indices))
        ]
        _, incoming, outgoing, lengths = _segment_endpoint_tangents(
            vertices[0], segments
        )
        best_position = -1
        best_excess = 15.0
        for position, index in enumerate(indices):
            if _persistent_corner(loop, index):
                continue
            jump = _angle_difference(incoming[position - 1], outgoing[position])
            if jump <= 25.0:
                continue
            excess = jump - _boundary_turn(loop, index, 32)
            if excess <= best_excess:
                continue
            previous_index = indices[position - 1]
            next_index = indices[(position + 1) % len(indices)]
            chain = _chain_between(loop, previous_index, next_index)
            if len(chain) < 3:
                continue
            merged = _cached_edge_segment(
                loop, previous_index, next_index, config, edge_cache
            )
            deviation = _chain_deviation(chain, chain[0], [merged], cap=1.6 * scale)
            if deviation <= 1.6 * scale:
                best_excess = excess
                best_position = position
        if best_position < 0:
            break
        del indices[best_position]
        removals += 1
    return indices

def _loop_topology(points: list[Point], canvas_size: int) -> tuple[int, int]:
    """Component/hole counts of a sampled closed loop rasterised alone."""

    if len(points) < 3:
        return (0, 0)
    min_x = max(0, int(math.floor(min(point[0] for point in points))) - 2)
    min_y = max(0, int(math.floor(min(point[1] for point in points))) - 2)
    max_x = min(canvas_size, int(math.ceil(max(point[0] for point in points))) + 3)
    max_y = min(canvas_size, int(math.ceil(max(point[1] for point in points))) + 3)
    image = Image.new("L", (max(1, max_x - min_x), max(1, max_y - min_y)), 0)
    ImageDraw.Draw(image).polygon(
        [(x - min_x, y - min_y) for x, y in points], fill=255
    )
    mask = np.asarray(image) > 0
    areas, _ = _component_stats(mask)
    background_areas, touches = _component_stats(~mask)
    holes = sum(
        1
        for area, border in zip(background_areas, touches, strict=True)
        if not border and area >= 4
    )
    return (len([area for area in areas if area >= 4]), holes)


def _continuity_refit(
    loop: list[Point],
    indices: list[int],
    vertices: list[Point],
    segments: list[Segment],
    config: MonoVectorizeConfig,
    pruned_indices: list[int] | None = None,
    edge_cache: dict[tuple[int, int], Segment] | None = None,
) -> tuple[Point, list[Segment], list[Point], bool, int]:
    """Refit smooth runs between persistent corners with predicted tangents.

    Returns the original v2.0.0 path unchanged when the candidate does not
    improve continuity without a meaningful render-back IoU loss.
    """

    scale = config.canvas_size / 512.0
    original_vertices = vertices
    original_segments = segments
    if len(indices) < 4 or len(loop) < 24:
        return vertices[0], segments, vertices, False, 0
    if pruned_indices is None:
        pruned_indices = _prune_glitch_vertices(loop, indices, config, edge_cache)
    if pruned_indices != indices:
        indices = pruned_indices
        vertices = [loop[index] for index in indices]
        segments = [
            _cached_edge_segment(
                loop,
                indices[position],
                indices[(position + 1) % len(indices)],
                config,
                edge_cache,
            )
            for position in range(len(indices))
        ]
    count = len(indices)
    anchors = [
        position
        for position, index in enumerate(indices)
        if _persistent_corner(loop, index)
    ]
    # A completely smooth loop still needs one seam; put it at the strongest
    # multiscale turn so the seam is the least surprising place.
    if not anchors:
        anchors = [
            max(
                range(count),
                key=lambda position: _boundary_turn(loop, indices[position], 16),
            )
        ]
    if len(anchors) == count:
        return vertices[0], segments, vertices, False, 0

    candidate: list[Segment] = []
    candidate_vertices: list[Point] = []
    # Walk runs in the original vertex order, starting at the first anchor,
    # then rotate the finished ring back to the original start vertex.
    ordered_anchors = anchors + [anchors[0] + count]
    for anchor_number in range(len(anchors)):
        first_position = ordered_anchors[anchor_number]
        last_position = ordered_anchors[anchor_number + 1]
        first_index = indices[first_position % count]
        last_index = indices[last_position % count]
        if last_index > first_index:
            chain = loop[first_index : last_index + 1]
        else:
            chain = loop[first_index:] + loop[: last_index + 1]
        arc = sum(math.dist(a, b) for a, b in zip(chain, chain[1:], strict=False))
        original_run = [
            segments[position % count]
            for position in range(first_position, last_position)
        ]
        run_segments = original_run
        if arc >= config.continuity_min_run * scale and len(chain) >= 12:
            fitted = _fit_predictive_span(
                chain, config, scale, move_start=False, move_end=False
            )
            run_start = vertices[first_position % count]
            original_score = _open_run_score(run_start, original_run)
            fitted_score = _open_run_score(run_start, fitted)
            deviation = _chain_deviation(chain, run_start, fitted, cap=3.5 * scale)
            # Per-run acceptance: continuity must improve (or the run must
            # become simpler without getting worse) while staying close to
            # the boundary chain it replaces.
            if deviation <= 3.5 * scale and (
                fitted_score < original_score * 0.95
                or (
                    len(fitted) < len(original_run)
                    and fitted_score <= original_score
                )
            ):
                run_segments = fitted
        candidate.extend(run_segments)
        candidate_vertices.append(vertices[first_position % count])
        # Interior vertices of a refitted run are its segment endpoints.
        current = vertices[first_position % count]
        for segment in run_segments[:-1]:
            current = segment[-1]
            candidate_vertices.append(current)

    # The candidate ring starts at the first anchor; rotate segment order so
    # it starts at the original first vertex when that vertex survived.
    start_vertex = vertices[0]
    candidate_start = candidate_vertices[0] if candidate_vertices else start_vertex
    if candidate_start != start_vertex:
        # Rotation is only a representation change; keeping the anchor as
        # the path start is simpler and geometrically identical.
        start_vertex = candidate_start

    anchor_vertex_set = {vertices[anchor] for anchor in anchors}
    start_vertex, candidate, candidate_vertices, _repairs = _repair_glitch_joins(
        loop, start_vertex, candidate, candidate_vertices,
        anchor_vertex_set, config,
    )
    corner_vertices = {
        position
        for position, vertex in enumerate(candidate_vertices)
        if vertex in anchor_vertex_set
    }
    original_corners = set(anchors)
    original_score = _continuity_score(
        original_vertices[0], original_segments, original_corners
    )
    candidate_score = _continuity_score(
        start_vertex, candidate, corner_vertices
    )
    if config.curve_fairness:
        # Fairness is part of the objective, not a tie-breaker: a candidate
        # that removes heading wiggle wins even when its tangent-jump
        # score merely ties, and it may spend a small explicit IoU budget
        # to stop following pixel staircases.
        original_score += 0.05 * _fairness_score(
            original_vertices[0], original_segments
        )
        candidate_score += 0.05 * _fairness_score(start_vertex, candidate)
    if candidate_score >= original_score:
        if vertices != original_vertices:
            return vertices[0], segments, vertices, True, _repairs
        return original_vertices[0], original_segments, original_vertices, False, 0
    original_iou = _loop_iou(
        loop, _sample_segments(original_vertices[0], original_segments), config.canvas_size
    )
    candidate_iou = _loop_iou(
        loop, _sample_segments(start_vertex, candidate), config.canvas_size
    )
    iou_budget = config.fairness_iou_budget if config.curve_fairness else 0.0025
    if len(candidate) > 0.7 * len(original_segments):
        # The full fairness budget is earned only by a candidate that
        # genuinely simplifies the loop; a marginal refit may not spend it.
        iou_budget = min(iou_budget, 0.002)
    if candidate_iou < original_iou - iou_budget or _loop_topology(
        _sample_segments(start_vertex, candidate), config.canvas_size
    ) != _loop_topology(
        _sample_segments(original_vertices[0], original_segments),
        config.canvas_size,
    ):
        if vertices != original_vertices:
            return vertices[0], segments, vertices, True, _repairs
        return original_vertices[0], original_segments, original_vertices, False, 0
    return start_vertex, candidate, candidate_vertices, True, _repairs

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
            sampled = _cubic_samples(current, c1, c2, end, _CUBIC_BASIS_24)
            points.extend(
                (float(x), float(y)) for x, y in sampled[1:].tolist()
            )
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



def _segment_end(segment: Segment) -> Point:
    return segment[-1]


def _segment_tangents(start: Point, segment: Segment) -> tuple[Point, Point]:
    """Start/end tangent direction vectors of one segment."""
    if segment[0] == "L":
        vector = (segment[1][0] - start[0], segment[1][1] - start[1])
        return vector, vector
    if segment[0] == "Q":
        _, control, end = segment
        return (
            (control[0] - start[0], control[1] - start[1]),
            (end[0] - control[0], end[1] - control[1]),
        )
    _, c1, c2, end = segment
    return (c1[0] - start[0], c1[1] - start[1]), (end[0] - c2[0], end[1] - c2[1])


def _to_cubic(start: Point, segment: Segment) -> Segment:
    if segment[0] == "C":
        return segment
    if segment[0] == "Q":
        _, control, end = segment
        return (
            "C",
            (start[0] + 2 / 3 * (control[0] - start[0]),
             start[1] + 2 / 3 * (control[1] - start[1])),
            (end[0] + 2 / 3 * (control[0] - end[0]),
             end[1] + 2 / 3 * (control[1] - end[1])),
            end,
        )
    end = segment[1]
    return (
        "C",
        (start[0] + (end[0] - start[0]) / 3, start[1] + (end[1] - start[1]) / 3),
        (start[0] + 2 * (end[0] - start[0]) / 3,
         start[1] + 2 * (end[1] - start[1]) / 3),
        end,
    )


def _merge_pair(start: Point, first: Segment, second: Segment) -> Segment:
    """Merge two adjacent segments, preserving the outer tangents."""
    join = _segment_end(first)
    end = _segment_end(second)
    if first[0] == "L" and second[0] == "L":
        return ("L", end)
    if first[0] == "Q" and second[0] == "Q":
        control = (
            2 * join[0] - 0.5 * (start[0] + end[0]),
            2 * join[1] - 0.5 * (start[1] + end[1]),
        )
        return ("Q", control, end)
    first_cubic = _to_cubic(start, first)
    second_cubic = _to_cubic(join, second)
    return ("C", first_cubic[1], second_cubic[2], end)



def _refit_merged(start: Point, merged: Segment, target: list[Point]) -> Segment:
    """Refit merged control distances to the original chain.

    Tangent directions stay fixed (outer tangents, G1 preserved); only the
    control-point distances are solved by least squares against samples of
    the two original segments, which sharply reduces merge deviation.
    """
    if merged[0] == "L" or len(target) < 4:
        return merged
    end = merged[-1]
    lengths = [0.0]
    for i in range(1, len(target)):
        lengths.append(lengths[-1] + math.dist(target[i - 1], target[i]))
    total = lengths[-1] or 1.0
    ts = [value / total for value in lengths]
    if merged[0] == "Q":
        rows, rhs = [], []
        for t, point in zip(ts, target, strict=True):
            mt = 1 - t
            rows.append([2 * mt * t])
            rhs.append(point[0] - mt * mt * start[0] - t * t * end[0])
            rows.append([2 * mt * t])
            rhs.append(point[1] - mt * mt * start[1] - t * t * end[1])
        # Solve x and y separately with the same design column.
        design = np.array(rows[::2])
        cx = float(np.linalg.lstsq(design, np.array(rhs[::2]), rcond=None)[0][0])
        cy = float(np.linalg.lstsq(design, np.array(rhs[1::2]), rcond=None)[0][0])
        return ("Q", (cx, cy), end)
    _, c1, c2, _ = merged
    u = _unit((c1[0] - start[0], c1[1] - start[1]))
    v = _unit((end[0] - c2[0], end[1] - c2[1]))
    if u == (0.0, 0.0) or v == (0.0, 0.0):
        return merged
    rows, rhs = [], []
    for t, point in zip(ts, target, strict=True):
        mt = 1 - t
        base = (
            mt**3 * start[0] + 3 * mt * mt * t * start[0]
            + 3 * mt * t * t * end[0] + t**3 * end[0],
            mt**3 * start[1] + 3 * mt * mt * t * start[1]
            + 3 * mt * t * t * end[1] + t**3 * end[1],
        )
        rows.append([3 * mt * mt * t * u[0], -3 * mt * t * t * v[0]])
        rhs.append(point[0] - base[0])
        rows.append([3 * mt * mt * t * u[1], -3 * mt * t * t * v[1]])
        rhs.append(point[1] - base[1])
    solution = np.linalg.lstsq(np.array(rows), np.array(rhs), rcond=None)[0]
    a = max(0.5, float(solution[0]))
    b = max(0.5, float(solution[1]))
    return (
        "C",
        (start[0] + a * u[0], start[1] + a * u[1]),
        (end[0] - b * v[0], end[1] - b * v[1]),
        end,
    )

def _polyline_deviation(first: list[Point], second: list[Point]) -> float:
    """Symmetric max distance between two sampled polylines."""
    def one_way(source: list[Point], target: list[Point]) -> float:
        worst = 0.0
        for point in source:
            best = min(
                _distance_to_segment(point, target[i], target[i + 1])
                for i in range(len(target) - 1)
            )
            worst = max(worst, best)
        return worst

    return max(one_way(first, second), one_way(second, first))


def _tangent_jump_count(start: Point, segments: list[Segment]) -> int:
    count = 0
    current = start
    tangents = []
    for segment in segments:
        tangents.append(_segment_tangents(current, segment))
        current = _segment_end(segment)
    for index in range(len(segments)):
        end_tangent = tangents[index][1]
        next_tangent = tangents[(index + 1) % len(segments)][0]
        if math.hypot(*end_tangent) == 0 or math.hypot(*next_tangent) == 0:
            continue
        jump = _angle_difference(
            _direction_angle(end_tangent), _direction_angle(next_tangent)
        )
        if jump > 25.0:
            count += 1
    return count


def _mdl_merge_loop(
    dense: list[Point],
    start: Point,
    segments: list[Segment],
    config: MonoVectorizeConfig,
) -> tuple[Point, list[Segment], int]:
    """Perceptual MDL node merging for one closed loop.

    Adjacent segment pairs are merged greedily, smallest shape deviation
    first.  A merge is accepted only when its deviation stays within
    ``mdl_merge_tolerance`` (scaled to the canvas), the join is not a real
    corner, and the MDL balance is positive: saved path bytes plus a
    per-command bonus must outweigh the weighted squared deviation.  The
    merged cubic keeps the outer control points, so end tangents (and
    therefore G1 continuity with neighbours) are preserved.  A final
    render-back gate reverts the whole loop if IoU against the dense
    boundary drops materially or tangent jumps increase, which protects
    topology and thin negative-space gaps.
    """
    if len(segments) < 5 or config.mdl_merge_tolerance <= 0:
        return start, segments, 0
    scale = config.canvas_size / 512.0
    tolerance = config.mdl_merge_tolerance * scale
    original_start, original_segments = start, list(segments)
    starts: list[Point] = []
    current = start
    for segment in segments:
        starts.append(current)
        current = _segment_end(segment)
    items = list(zip(starts, segments, strict=True))  # (start, segment)

    def candidate(index: int) -> tuple[float, Segment] | None:
        count = len(items)
        if count < 5:
            return None
        first_start, first = items[index]
        join, second = items[(index + 1) % count]
        end = _segment_end(second)
        if math.dist(first_start, end) > 180 * scale:
            return None
        _, end_tangent = _segment_tangents(first_start, first)
        next_tangent, _ = _segment_tangents(join, second)
        if math.hypot(*end_tangent) > 0 and math.hypot(*next_tangent) > 0:
            jump = _angle_difference(
                _direction_angle(end_tangent), _direction_angle(next_tangent)
            )
            if jump > 50.0:
                return None  # a real corner, never merge across it
        before = _sample_segments(first_start, [first, second])
        merged = _refit_merged(
            first_start, _merge_pair(first_start, first, second), before
        )
        after = _sample_segments(first_start, [merged])
        deviation = _polyline_deviation(before, after)
        if deviation > tolerance:
            return None
        saved = len(_segments_path_data(first_start, [first, second])) - len(
            _segments_path_data(first_start, [merged])
        )
        # MDL balance in byte-equivalents: bytes + command bonus versus
        # weighted perceptual cost of the deviation.
        gain = saved + 6.0
        cost = config.mdl_merge_weight * 14.0 * (deviation / tolerance) ** 2
        if gain <= cost:
            return None
        return deviation, merged

    cache: list[tuple[float, Segment] | None] = [
        candidate(index) for index in range(len(items))
    ]
    merges = 0
    while len(items) >= 5:
        best_index = -1
        best_deviation = None
        for index, entry in enumerate(cache):
            if entry is not None and (
                best_deviation is None or entry[0] < best_deviation
            ):
                best_index, best_deviation = index, entry[0]
        if best_index < 0:
            break
        merged = cache[best_index][1]
        count = len(items)
        next_index = (best_index + 1) % count
        if next_index == 0:
            # Wrap merge: the merged segment becomes the new first segment.
            items = [(items[best_index][0], merged)] + items[1:best_index]
            cache = [None] + cache[1:best_index]
            changed = [0, len(items) - 1]
        else:
            items[best_index] = (items[best_index][0], merged)
            del items[next_index]
            del cache[next_index]
            changed = [best_index - 1, best_index]
        merges += 1
        for index in changed:
            cache[index % len(items)] = candidate(index % len(items))
    if merges == 0:
        return original_start, original_segments, 0
    new_start = items[0][0]
    new_segments = [segment for _, segment in items]
    # Render-back gates: fidelity, continuity and topology protection.
    before_iou = _loop_iou(
        dense, _sample_segments(original_start, original_segments),
        config.canvas_size,
    )
    after_iou = _loop_iou(
        dense, _sample_segments(new_start, new_segments), config.canvas_size
    )
    if after_iou < before_iou - 0.0015:
        return original_start, original_segments, 0
    if _tangent_jump_count(new_start, new_segments) > _tangent_jump_count(
        original_start, original_segments
    ):
        return original_start, original_segments, 0
    return new_start, new_segments, merges


def _quantize(value: float, step: float) -> float:
    return round(round(value / step) * step, 6)


def _quantize_segments(
    start: Point, segments: list[Segment], step: float
) -> tuple[Point, list[Segment]]:
    def point(p: Point) -> Point:
        return (_quantize(p[0], step), _quantize(p[1], step))

    quantized = []
    for segment in segments:
        quantized.append(tuple([segment[0]] + [point(p) for p in segment[1:]]))
    return point(start), quantized


def _format_compact(value: float, decimals: int) -> str:
    text = f"{value:.{decimals}f}"
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    if text in ("-0", ""):
        text = "0"
    if text.startswith("0."):
        text = text[1:]
    elif text.startswith("-0."):
        text = "-" + text[2:]
    return text


def _join_numbers(numbers: list[str]) -> str:
    # A separator may be omitted only before a minus sign or before a
    # leading-dot fraction that directly follows a number already
    # containing a dot ("1.85.9" parses as 1.85, 0.9).  The decision
    # must look at the previous *number*, not at the joined tail:
    # "-39.9.3-60" + ".9" would otherwise merge into "-60.9" and
    # silently drop a path segment (the fisherman's belly, 2026-12-27).
    result = ""
    previous = ""
    for number in numbers:
        if previous and not number.startswith("-") and not (
            "." in previous and number.startswith(".")
        ):
            result += " "
        result += number
        previous = number
    return result


def _compact_path_data(
    start: Point, segments: list[Segment], step: float
) -> str:
    """Shortest-form SVG path data for already quantized segments.

    Per segment the shortest encoding wins: absolute vs relative, H/V for
    axis-aligned lines, and S/T smooth shorthand when the reflected
    control point matches the real one within tolerance (which also
    encodes G1 continuity).  Separators are omitted where SVG number
    grammar makes them unambiguous.
    """
    decimals = max(0, min(3, math.ceil(-math.log10(step)))) if step < 1 else 0

    def fmt(value: float) -> str:
        return _format_compact(value, decimals)

    def absolute(points: list[Point]) -> str:
        return _join_numbers([fmt(v) for point in points for v in point])

    def relative(points: list[Point], origin: Point) -> str:
        return _join_numbers(
            [fmt(v) for point in points for v in (point[0] - origin[0],
                                                  point[1] - origin[1])]
        )

    path = "M" + absolute([start])
    current = start
    previous: Segment | None = None
    reflect_tolerance = max(step, 0.15)
    for segment in segments:
        end = _segment_end(segment)
        candidates: list[str] = []
        if segment[0] == "L":
            candidates.append("L" + absolute([end]))
            candidates.append("l" + relative([end], current))
            if end[1] == current[1]:
                candidates.append("H" + fmt(end[0]))
                candidates.append("h" + fmt(end[0] - current[0]))
            if end[0] == current[0]:
                candidates.append("V" + fmt(end[1]))
                candidates.append("v" + fmt(end[1] - current[1]))
        elif segment[0] == "Q":
            control = segment[1]
            candidates.append("Q" + absolute([control, end]))
            candidates.append("q" + relative([control, end], current))
            if previous is not None and previous[0] == "Q":
                reflected = (
                    2 * current[0] - previous[1][0],
                    2 * current[1] - previous[1][1],
                )
                if math.dist(reflected, control) <= reflect_tolerance:
                    candidates.append("T" + absolute([end]))
                    candidates.append("t" + relative([end], current))
        else:
            c1, c2 = segment[1], segment[2]
            candidates.append("C" + absolute([c1, c2, end]))
            candidates.append("c" + relative([c1, c2, end], current))
            if previous is not None and previous[0] == "C":
                reflected = (
                    2 * current[0] - previous[2][0],
                    2 * current[1] - previous[2][1],
                )
                if math.dist(reflected, c1) <= reflect_tolerance:
                    candidates.append("S" + absolute([c2, end]))
                    candidates.append("s" + relative([c2, end], current))
        path += min(candidates, key=len)
        previous = segment
        current = end
    return path + "Z"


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



def _coverage_alpha(image: Image.Image) -> np.ndarray:
    """Coverage alpha from grayscale anti-aliasing (percentile levels)."""
    rgba = image.convert("RGBA")
    background = Image.new("RGBA", rgba.size, (255, 255, 255, 255))
    background.alpha_composite(rgba)
    gray = np.asarray(background.convert("L"), dtype=np.float64)
    low, high = np.percentile(gray, [2, 98])
    return np.clip((high - gray) / max(high - low, 1.0), 0.0, 1.0)


def _subpixel_loops(
    loops: list[list[Point]], alpha: np.ndarray
) -> tuple[list[list[Point]], float]:
    """Shift boundary points along the coverage gradient to alpha=0.5.

    The signed shift (0.5-alpha)/|grad| is the first-order SDF estimate,
    capped at 0.5 source pixels and smoothed along the loop so pixel
    noise does not reintroduce staircase jitter.  Topology cannot change.
    """
    grad_y, grad_x = np.gradient(alpha)
    height, width = alpha.shape
    total_shift = 0.0
    count = 0
    result: list[list[Point]] = []
    for loop in loops:
        shifts: list[tuple[float, float, float]] = []
        for x, y in loop:
            ix = min(width - 1, max(0, int(round(x - 0.5))))
            iy = min(height - 1, max(0, int(round(y - 0.5))))
            gx, gy = float(grad_x[iy, ix]), float(grad_y[iy, ix])
            norm = math.hypot(gx, gy)
            if norm < 1e-6:
                shifts.append((0.0, 0.0, 0.0))
                continue
            step = max(-0.5, min(0.5, (0.5 - float(alpha[iy, ix])) / norm))
            shifts.append((step, gx / norm, gy / norm))
        if len(shifts) > 8:
            steps = [item[0] for item in shifts]
            shifts = [
                (
                    sum(steps[(index + offset) % len(steps)] for offset in (-2, -1, 0, 1, 2)) / 5,
                    item[1],
                    item[2],
                )
                for index, item in enumerate(shifts)
            ]
        shifted = []
        for (x, y), (step, dx, dy) in zip(loop, shifts, strict=True):
            shifted.append((x + dx * step, y + dy * step))
            total_shift += abs(step)
            count += 1
        result.append(shifted)
    return result, (total_shift / count if count else 0.0)


def _chamfer_distance(mask: np.ndarray) -> np.ndarray:
    """Two-pass chamfer distance to the nearest False pixel."""
    inf = 1e6
    dist = np.where(mask, inf, 0.0)
    height, width = mask.shape
    for y in range(height):
        row = dist[y]
        above = dist[y - 1] if y else None
        for x in range(width):
            best = row[x]
            if x:
                best = min(best, row[x - 1] + 1.0)
            if above is not None:
                best = min(best, above[x] + 1.0)
                if x:
                    best = min(best, above[x - 1] + 1.4142)
                if x + 1 < width:
                    best = min(best, above[x + 1] + 1.4142)
            row[x] = best
    for y in range(height - 1, -1, -1):
        row = dist[y]
        below = dist[y + 1] if y + 1 < height else None
        for x in range(width - 1, -1, -1):
            best = row[x]
            if x + 1 < width:
                best = min(best, row[x + 1] + 1.0)
            if below is not None:
                best = min(best, below[x] + 1.0)
                if x:
                    best = min(best, below[x - 1] + 1.4142)
                if x + 1 < width:
                    best = min(best, below[x + 1] + 1.4142)
            row[x] = best
    return dist


def _thickness_stats(mask: np.ndarray) -> tuple[float, float]:
    """Median run-length thickness of foreground and gaps (EDT proxy).

    Row/column run lengths inside the content bbox approximate local
    thickness/gap width at a fraction of full EDT cost; used only for
    reporting, never for acceptance decisions.
    """
    ys, xs = np.nonzero(mask)
    if len(xs) == 0:
        return 0.0, 0.0
    crop = mask[ys.min():ys.max() + 1, xs.min():xs.max() + 1]

    def median_run(region: np.ndarray) -> float:
        lengths: list[np.ndarray] = []
        for axis_region in (region, region.T):
            padded = np.pad(axis_region, ((0, 0), (1, 1)))
            transitions = np.diff(padded.astype(np.int8), axis=1)
            starts = np.nonzero(transitions == 1)
            ends = np.nonzero(transitions == -1)
            if len(starts[0]):
                lengths.append(ends[1] - starts[1])
        if not lengths:
            return 0.0
        values = np.concatenate(lengths)
        values = values[values >= 2]
        return float(np.median(values)) if values.size else 0.0

    return median_run(crop), median_run(~crop)


def collection_grammar_prior(
    images: list[Image.Image], exclude: int | None = None
) -> tuple[float, float] | None:
    """Leave-one-out style prior: median foreground ratio + heterogeneity."""
    ratios = []
    for index, image in enumerate(images):
        if index == exclude:
            continue
        ratios.append(float(_image_to_mask(image, None).mean()))
    if len(ratios) < 3:
        return None
    values = np.asarray(ratios)
    median = float(np.median(values))
    iqr = float(np.percentile(values, 75) - np.percentile(values, 25))
    return median, (iqr / median if median > 0 else 1.0)


def _polish_loop(
    dense: list[Point],
    start: Point,
    segments: list[Segment],
    canvas_size: int,
) -> tuple[Point, list[Segment], bool]:
    """Small-size-first SDF polish with rollback.

    Segment endpoints/controls move along the analytic gradient of the
    signed distance field of the reference loop (capped 0.6 px).  The
    result is accepted only when IoU512 does not regress beyond 0.0005
    and IoU32 does not regress at all; otherwise the input is returned.
    """
    reference_image = Image.new("L", (canvas_size, canvas_size), 0)
    ImageDraw.Draw(reference_image).polygon(dense, fill=255)
    # Crop the SDF to the loop bbox: full-canvas chamfer EDT in Python
    # would dominate conversion time for many-loop graphics.
    xs = [point[0] for point in dense]
    ys = [point[1] for point in dense]
    crop_x0 = max(0, int(min(xs)) - 4)
    crop_y0 = max(0, int(min(ys)) - 4)
    crop_x1 = min(canvas_size, int(max(xs)) + 5)
    crop_y1 = min(canvas_size, int(max(ys)) + 5)
    reference = (
        np.asarray(reference_image)[crop_y0:crop_y1, crop_x0:crop_x1] > 0
    )
    sdf = _chamfer_distance(~reference) - _chamfer_distance(reference)
    grad_y, grad_x = np.gradient(sdf)

    def move(point: Point) -> Point:
        ix = min(sdf.shape[1] - 1, max(0, int(round(point[0])) - crop_x0))
        iy = min(sdf.shape[0] - 1, max(0, int(round(point[1])) - crop_y0))
        distance = float(sdf[iy, ix])
        if abs(distance) < 0.25:
            return point
        gx, gy = float(grad_x[iy, ix]), float(grad_y[iy, ix])
        norm = math.hypot(gx, gy)
        if norm < 1e-6:
            return point
        step = max(-0.6, min(0.6, -distance * 0.5))
        return (point[0] + gx / norm * step, point[1] + gy / norm * step)

    new_start = move(start)
    new_segments = [
        tuple([segment[0]] + [move(point) for point in segment[1:]])
        for segment in segments
    ]
    base_iou = _loop_iou(dense, _sample_segments(start, segments), canvas_size)
    new_iou = _loop_iou(
        dense, _sample_segments(new_start, new_segments), canvas_size
    )
    if new_iou < base_iou - 0.0005:
        return start, segments, False
    # Multiscale gate at 32 px.
    def small_iou(points: list[Point]) -> float:
        image = Image.new("L", (canvas_size, canvas_size), 0)
        ImageDraw.Draw(image).polygon(points, fill=255)
        small = np.asarray(
            image.resize((32, 32), Image.BILINEAR), dtype=np.float64
        ) > 127
        ref_small = np.asarray(
            reference_image.resize((32, 32), Image.BILINEAR), dtype=np.float64
        ) > 127
        union = np.logical_or(small, ref_small).sum()
        return float(np.logical_and(small, ref_small).sum() / union) if union else 1.0
    if small_iou(_sample_segments(new_start, new_segments)) < small_iou(
        _sample_segments(start, segments)
    ):
        return start, segments, False
    return new_start, new_segments, True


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

    alpha = _coverage_alpha(image) if config.coverage_sdf else None
    # Coverage only moves the boundary subpixel-wise; the hard mask (and
    # therefore topology/bbox) stays the threshold mask, so the gate can
    # roll back to the exact v2.2.0 path per loop.
    mask = _image_to_mask(image, config.threshold)
    mask, cleanup_metrics = _clean_mask(
        mask,
        config.min_component_area,
        config.min_hole_area,
        protect_details=config.semantic_detail_protection,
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
    if config.optimal_path_penalty < 0:
        raise ValueError("optimal_path_penalty must not be negative")
    if config.optimal_path_max_span < 2:
        raise ValueError("optimal_path_max_span must be at least 2")
    if config.optimal_curve_deviation < 0:
        raise ValueError("optimal_curve_deviation must not be negative")
    if config.continuity_tolerance < 0:
        raise ValueError("continuity_tolerance must not be negative")
    if config.continuity_min_run < 0:
        raise ValueError("continuity_min_run must not be negative")
    if config.compact_precision <= 0:
        raise ValueError("compact_precision must be positive")
    if config.mdl_merge_tolerance < 0:
        raise ValueError("mdl_merge_tolerance must not be negative")
    if config.mdl_merge_weight < 0:
        raise ValueError("mdl_merge_weight must not be negative")
    if config.fairness_iou_budget < 0:
        raise ValueError("fairness_iou_budget must not be negative")
    if config.intent_dp_byte_weight < 0:
        raise ValueError("intent_dp_byte_weight must not be negative")
    if config.fair_curve_tolerance < 0:
        raise ValueError("fair_curve_tolerance must not be negative")
    if config.fair_curve_window <= 0:
        raise ValueError("fair_curve_window must be positive")
    if config.intent_dp_curvature_weight < 0:
        raise ValueError("intent_dp_curvature_weight must not be negative")

    coverage = None
    if config.intent_dp and (config.intent_dp_coverage or config.coverage_sdf):
        # Coverage alpha from grayscale: foreground/background levels from
        # percentiles, resized into canvas coordinates with the same
        # normalization transform as the boundary loops.
        rgba = image.convert("RGBA")
        background = Image.new("RGBA", rgba.size, (255, 255, 255, 255))
        background.alpha_composite(rgba)
        gray = np.asarray(background.convert("L"), dtype=np.float64)
        low, high = np.percentile(gray, [2, 98])
        alpha = np.clip((high - gray) / max(high - low, 1.0), 0.0, 1.0)
        crop = alpha[min_y:max_y, min_x:max_x]
        resized = Image.fromarray((crop * 255).astype(np.uint8)).resize(
            (max(1, round(source_width * scale)), max(1, round(source_height * scale))),
            Image.BILINEAR,
        )
        coverage = np.zeros((config.canvas_size, config.canvas_size), dtype=np.float64)
        top, left = round(offset_y), round(offset_x)
        height, width = resized.size[1], resized.size[0]
        coverage[top : top + height, left : left + width] = (
            np.asarray(resized, dtype=np.float64) / 255.0
        )
    loops = _boundary_loops(mask) if config.optimal_path else _marching_squares(mask)
    base_loops = loops
    coverage_mean_shift = 0.0
    coverage_accepted_loops = 0
    if alpha is not None:
        loops, coverage_mean_shift = _subpixel_loops(loops, alpha)
    grammar_scale = 1.0
    grammar_applied = False
    if config.collection_grammar and config.collection_prior is not None:
        median_ratio, heterogeneity = config.collection_prior
        current_ratio = float(mask.mean())
        if heterogeneity <= 0.65 and median_ratio > 0 and current_ratio > 0:
            grammar_scale = max(
                0.97, min(1.03, math.sqrt(median_ratio / current_ratio))
            )
            grammar_applied = abs(grammar_scale - 1.0) > 0.001
    transformed: list[list[Point]] = []
    path_parts: list[str] = []
    selected_modes: dict[str, int] = {}
    iou_total = 0.0
    segment_count = 0
    continuity_accepted_loops = 0
    continuity_repairs = 0
    fair_accepted_loops = 0
    intent_accepted_loops = 0
    mdl_merges = 0
    polish_accepted_loops = 0
    for loop, base_loop in zip(loops, base_loops, strict=True):
        scaled = [
            ((x - min_x) * scale + offset_x, (y - min_y) * scale + offset_y)
            for x, y in loop
        ]
        if grammar_applied:
            center = config.canvas_size / 2
            scaled = [
                (
                    center + (x - center) * grammar_scale,
                    center + (y - center) * grammar_scale,
                )
                for x, y in scaled
            ]
        if config.optimal_path:
            start, segments, simplified, loop_info = _optimal_loop_path(
                scaled, config, coverage
            )
            if alpha is not None:
                # Coverage gate: subpixel boundary must not explode the
                # segment count or lose render-back IoU versus the hard
                # threshold boundary, otherwise roll back per loop.
                base_scaled = [
                    ((x - min_x) * scale + offset_x, (y - min_y) * scale + offset_y)
                    for x, y in base_loop
                ]
                b_start, b_segments, b_simplified, b_info = _optimal_loop_path(
                    base_scaled, config, coverage
                )
                shifted_iou = _loop_iou(
                    base_scaled,
                    _sample_segments(start, segments),
                    config.canvas_size,
                )
                base_iou = _loop_iou(
                    base_scaled,
                    _sample_segments(b_start, b_segments),
                    config.canvas_size,
                )
                if len(segments) <= len(b_segments) + max(2, len(b_segments) // 20) and shifted_iou >= base_iou - 0.0005:
                    coverage_accepted_loops += 1
                else:
                    start, segments, simplified, loop_info = (
                        b_start, b_segments, b_simplified, b_info
                    )
                    scaled = base_scaled
            continuity_accepted_loops += int(loop_info["continuity_accepted"])
            continuity_repairs += int(loop_info["continuity_repairs"])
            fair_accepted_loops += int(loop_info.get("fair_accepted", False))
            intent_accepted_loops += int(loop_info.get("intent_accepted", False))
            mode = (
                "optimal+intent"
                if loop_info.get("intent_accepted")
                else "optimal+continuity"
                if loop_info["continuity_accepted"]
                else "optimal"
            )
            iou = (
                _loop_iou(scaled, _sample_segments(start, segments), config.canvas_size)
                if config.render_back_selection
                else 1.0
            )
        else:
            simplified = _simplify_closed(scaled, config.simplify_epsilon)
            start, segments, mode, iou = _choose_loop_path(scaled, simplified, config)
        if config.mdl_merge:
            start, segments, loop_merges = _mdl_merge_loop(
                scaled, start, segments, config
            )
            mdl_merges += loop_merges
        if config.small_size_polish:
            start, segments, polished = _polish_loop(
                scaled, start, segments, config.canvas_size
            )
            polish_accepted_loops += int(polished)
        transformed.append(simplified)
        if config.compact_path:
            # Error-aware quantization: coarsest step whose render-back
            # IoU stays within 0.0005 of the unquantized path.
            path_data = None
            for step in (
                config.compact_precision,
                config.compact_precision / 2,
                0.01,
            ):
                q_start, q_segments = _quantize_segments(start, segments, step)
                q_iou = _loop_iou(
                    scaled,
                    _sample_segments(q_start, q_segments),
                    config.canvas_size,
                )
                if q_iou >= iou - 0.0005 or step == 0.01:
                    path_data = _compact_path_data(q_start, q_segments, step)
                    break
            path_parts.append(path_data)
        else:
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
    thickness = (
        _thickness_stats(mask)
        if config.semantic_detail_protection
        else (0.0, 0.0)
    )
    metrics = {
        **cleanup_metrics,
        "source_size": [image.width, image.height],
        "source_bbox": [min_x, min_y, max_x, max_y],
        "content_bbox": content_bbox,
        "path_count": len(transformed),
        "point_count": sum(len(loop) for loop in transformed),
        "segment_count": segment_count,
        "continuity_accepted_loops": continuity_accepted_loops,
        "continuity_repairs": continuity_repairs,
        "fair_accepted_loops": fair_accepted_loops,
        "intent_accepted_loops": intent_accepted_loops,
        "mdl_merges": mdl_merges,
        "coverage_mean_shift_px": round(coverage_mean_shift, 4),
        "coverage_accepted_loops": coverage_accepted_loops,
        "grammar_applied": grammar_applied,
        "grammar_scale": round(grammar_scale, 4),
        "polish_accepted_loops": polish_accepted_loops,
        "median_thickness_px": round(thickness[0], 2),
        "median_gap_px": round(thickness[1], 2),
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
