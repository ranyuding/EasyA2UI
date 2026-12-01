"""Objective first-frame DOM measurements in canvas-local CSS units."""

from itertools import combinations, pairwise
from math import isfinite
from statistics import median

# Direction is stated only where the geometric event itself has a definite sign.
LOWER = {
    "leaves_outside_canvas",
    "zero_area_leaves",
    "clipped_text_leaves",
    "overlapping_button_pairs",
    "buttons_below_declared_size",
    "reading_order_inversions",
}
METRICS = (
    "text_leaves",
    "button_leaves",
    "leaves_outside_canvas",
    "zero_area_leaves",
    "clipped_text_leaves",
    "extra_text_lines",
    "overlapping_button_pairs",
    "buttons_below_declared_size",
    "minimum_button_width",
    "minimum_button_height",
    "occupied_height_fraction",
    "largest_internal_empty_band",
    "reading_order_inversions",
)


def numbers(values, length):
    return (
        isinstance(values, (list, tuple))
        and len(values) == length
        and all(type(v) in (int, float) and isfinite(v) for v in values)
    )


def rectangle(leaf):
    box = leaf.get("box")
    if box is None:
        return None
    if not numbers(box, 4) or min(box[2:]) < 0:
        raise ValueError("Invalid DOM leaf box")
    x, y, w, h = box
    return x, y, x + w, y + h


def visible_rect(box, width, height):
    x, y, right, bottom = box
    x, y = max(0, x), max(0, y)
    right, bottom = min(width, right), min(height, bottom)
    return (x, y, right, bottom) if x < right and y < bottom else None


def vertical_bands(visible):
    bands = []
    for start, end in sorted((r[1], r[3]) for r in visible):
        if bands and start <= bands[-1][1]:
            bands[-1][1] = max(bands[-1][1], end)
        else:
            bands.append([start, end])
    occupied = sum(end - start for start, end in bands)
    gap = max((b[0] - a[1] for a, b in pairwise(bands)), default=0)
    return occupied, gap


def reading_order(leaves, boxes, expected):
    """Require exact distinct references and an unambiguous geometric order for each pair."""
    if expected is None:
        return None
    if (
        not isinstance(expected, (list, tuple))
        or not all(isinstance(ref, str) and ref for ref in expected)
        or len(set(expected)) != len(expected)
    ):
        raise ValueError("Expected reading order requires distinct nonempty references")
    if len(expected) < 2:
        return None
    by_ref = {}
    for leaf, box in zip(leaves, boxes):
        ref = leaf.get("ref")
        if ref in expected:
            if ref in by_ref or box is None:
                return None
            by_ref[ref] = box
    if len(by_ref) != len(expected):
        return None
    inversions = 0
    for first, second in combinations(expected, 2):
        a, b = by_ref[first], by_ref[second]
        if a[3] <= b[1]:
            continue
        if b[3] <= a[1]:
            inversions += 1
        elif a[1] == b[1] and a[2] <= b[0]:
            continue
        elif a[1] == b[1] and b[2] <= a[0]:
            inversions += 1
        else:
            return None
    return inversions


def measure(frame, *, expected_order=None, min_touch=None):
    """Measure visible leaves. Optional text_clipped must come from a separate measurement.

    lines counts rendered text lines, never newline characters in the input string.
    Button rectangles describe visible controls, not OS hit slop. Occupancy and wraps
    describe layout; neither has a universal quality direction.
    """
    result = dict.fromkeys(METRICS)
    if frame is None:
        return result
    if not numbers(frame["canvas"], 2) or min(frame["canvas"]) <= 0:
        raise ValueError("Invalid frame canvas")
    if min_touch is not None and (not numbers(min_touch, 2) or min(min_touch) <= 0):
        raise ValueError("Invalid declared minimum button dimensions")
    width, height = frame["canvas"]
    leaves = frame["leaves"]
    if not isinstance(leaves, list) or any(
        l["role"] not in ("Text", "Button") for l in leaves
    ):
        raise ValueError("Expected measured Text and Button leaves")
    boxes = [rectangle(leaf) for leaf in leaves]
    texts = [leaf for leaf in leaves if leaf["role"] == "Text"]
    buttons = [box for leaf, box in zip(leaves, boxes) if leaf["role"] == "Button"]
    result.update(text_leaves=len(texts), button_leaves=len(buttons))
    if not leaves:
        return result
    if texts and all(type(leaf.get("text_clipped")) is bool for leaf in texts):
        result["clipped_text_leaves"] = sum(leaf["text_clipped"] for leaf in texts)
    if texts and all(type(t.get("lines")) is int and t["lines"] > 0 for t in texts):
        result["extra_text_lines"] = sum(t["lines"] - 1 for t in texts)
    visible = [visible_rect(b, width, height) if b is not None else None for b in boxes]
    result["reading_order_inversions"] = reading_order(leaves, visible, expected_order)
    if None not in boxes:
        result["zero_area_leaves"] = sum(
            x == right or y == bottom for x, y, right, bottom in boxes
        )
        result["leaves_outside_canvas"] = sum(
            x < 0 or y < 0 or right > width or bottom > height
            for x, y, right, bottom in boxes
        )
        occupied, gap = vertical_bands([b for b in visible if b is not None])
        result["occupied_height_fraction"] = occupied / height
        result["largest_internal_empty_band"] = gap
    if len(buttons) < 2:
        result["overlapping_button_pairs"] = 0
    if buttons and None not in buttons:
        targets = [visible_rect(b, width, height) for b in buttons]
        dimensions = [(b[2] - b[0], b[3] - b[1]) if b else (0, 0) for b in targets]
        result["minimum_button_width"] = min(w for w, _ in dimensions)
        result["minimum_button_height"] = min(h for _, h in dimensions)
        if min_touch is not None:
            result["buttons_below_declared_size"] = sum(
                w < min_touch[0] or h < min_touch[1] for w, h in dimensions
            )
        result["overlapping_button_pairs"] = sum(
            max(a[0], b[0]) < min(a[2], b[2]) and max(a[1], b[1]) < min(a[3], b[3])
            for a, b in combinations((b for b in targets if b is not None), 2)
        )
    return result


def summarize_pairs(pairs, *, min_touch=None):
    """Each task contributes once. Differences are right minus left on matched measurements."""
    seen, measurements = set(), []
    for pair in pairs:
        task = pair["task_id"]
        if not task or task in seen:
            raise ValueError("A paired task must appear exactly once")
        seen.add(task)
        left, right = pair["left"], pair["right"]
        if any(f is not None and f.get("task_id", task) != task for f in (left, right)):
            raise ValueError("A frame belongs to a different paired task")
        if (
            left is not None
            and right is not None
            and tuple(left["canvas"]) != tuple(right["canvas"])
        ):
            raise ValueError("Compared frames have different canvas sizes")
        if left is not None and right is not None:
            for field in ("input_sha256", "plan_sha256", "content_sha256"):
                if (field in left or field in right) and left.get(field) != right.get(
                    field
                ):
                    raise ValueError("Compared frames have different frozen sources")
        measurements.append(
            tuple(
                measure(
                    frame,
                    min_touch=min_touch,
                    expected_order=pair.get("expected_order"),
                )
                for frame in (left, right)
            )
        )
    metrics = {}
    for key in METRICS:
        observed = [(a[key], b[key]) for a, b in measurements]
        complete = [(a, b) for a, b in observed if a is not None and b is not None]
        differences = [b - a for a, b in complete]
        metrics[key] = {
            "paired": len(complete),
            "paired_left_positive": sum(a > 0 for a, _ in complete),
            "paired_right_positive": sum(b > 0 for _, b in complete),
            "paired_left_median": median(a for a, _ in complete) if complete else None,
            "paired_right_median": median(b for _, b in complete) if complete else None,
            "left_only_measured": sum(a is not None and b is None for a, b in observed),
            "right_only_measured": sum(
                a is None and b is not None for a, b in observed
            ),
            "both_unmeasured": sum(a is None and b is None for a, b in observed),
            "paired_median_right_minus_left": median(differences)
            if differences
            else None,
            "right_lower": sum(d < 0 for d in differences),
            "equal": sum(d == 0 for d in differences),
            "right_higher": sum(d > 0 for d in differences),
            "lower_is_favorable": True if key in LOWER else None,
        }
    return {"assigned_pairs": len(seen), "metrics": metrics}
