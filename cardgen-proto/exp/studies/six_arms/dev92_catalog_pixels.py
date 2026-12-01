"""Recheck development selector artifacts with the frozen Edge text-ink probe."""

import importlib.util
import json
from collections import Counter, defaultdict
from hashlib import sha256
from pathlib import Path

from . import web_geometry_browser as web
from .dev92_width_pixels import PIXEL_PINS, WIDE_POSITIVE, clean
from .packing_projection.dev8_capacity_bounds import save_once, verified


def artifact_verdict(nodes, expected):
    """A proven cut on one observed Text suffices; clean requires every Text."""
    observed = [n["node"] for n in nodes]
    if len(set(observed)) != len(observed) or set(observed) - set(expected):
        raise ValueError("Pixel meter returned unexpected Text identities")
    for n in nodes:
        if (
            n["layout_identity"]
            and n["tile_ok"]
            and n["window_covered"]
            and n["nonspace"]
            and n["expanded_visible_ink"]
            and (n["vertical_pixel"] or n["horizontal_pixel"])
        ):
            return "clipped"
    return "clean" if clean(nodes, len(expected)) else "unassessed"


def _load_controls(vault, baseline, prior_nodes):
    key_wide = "2x4:" + WIDE_POSITIVE
    positives = {
        n["key"] for n in prior_nodes if n["vertical_pixel"] or n["horizontal_pixel"]
    }
    base = vault / "layout_4arm_dev92_20261201"
    index = json.loads(
        verified(
            vault / "dev92_offline_web_geometry_20261201/seat_index.private.json",
            baseline["source_index"],
        )
    )
    paths = {
        key_wide: base / "posthoc_v2_capacity_diagnostic" / (WIDE_POSITIVE + ".jsonl")
    }
    negative = next(
        s["key"]
        for s in index
        if s["arm"] == "L6" and (s["key"] or "").startswith("2x4:")
    )
    for seat in index:
        key = seat["key"]
        if key in positives or key == negative:
            paths.setdefault(key, base / seat["source"])
    if (
        len(positives) != 3
        or negative in positives
        or set(paths) != positives | {negative}
    ):
        raise ValueError("Historical four pixel controls are unavailable")
    return (
        {k: verified(p, k.split(":")[1]) for k, p in paths.items()},
        {k: "clipped" if k in positives else "clean" for k in paths},
    )


def audit_new(vault: Path, output: Path, native_cards):
    """Audit {key: 'size:sha256', size, a2ui: bytes} records in a new private directory.

    Returns counts for unique requested artifacts. Per-artifact decisions are in
    verdicts.private.json. A changed control or renderer invalidates the audit.
    """
    vault, output = Path(vault), Path(output)
    requested = {}
    for card in native_cards:
        raw, key, size = card["a2ui"], card["key"], card["size"]
        if not isinstance(raw, bytes) or size not in web.SIZES:
            raise ValueError("Invalid native bytes or size")
        if key != f"{size}:{sha256(raw).hexdigest()}":
            raise ValueError("Native artifact identity differs")
        requested[key] = raw

    sources = {Path(p).name: vault / p for p in PIXEL_PINS}
    pinned = {Path(p).name: verified(vault / p, h) for p, h in PIXEL_PINS.items()}
    baseline = json.loads(pinned["summary.private.json"])
    controls, expected_controls = _load_controls(
        vault, baseline, json.loads(pinned["nodes.private.json"])
    )
    verified(Path(web.__file__), baseline["bridge"])
    verified(
        Path(web.__file__).with_name("web_geometry_edge.py"), baseline["edge_bridge"]
    )
    if baseline["threshold_contrast_255"] != 32:
        raise ValueError("Pixel contrast threshold differs")

    template = web.legacy()
    cards = controls | requested
    prepared = {}
    unsupported = {}
    for key, raw in cards.items():
        card = {"key": key, "size": key.split(":")[0], "a2ui": raw}
        try:
            prepared[key] = web.prepare(card, template)
        except (ValueError, TypeError, KeyError, RecursionError) as exc:
            unsupported[key] = (
                str(exc) if isinstance(exc, web.Unsupported) else type(exc).__name__
            )

    output.mkdir(parents=True, exist_ok=False)
    (output / "stage.js").write_bytes(pinned["stage.js"])
    spec = importlib.util.spec_from_file_location(
        "frozen_dev_selector_pixels", sources["audit.py"]
    )
    meter = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(meter)
    meter.D = output
    meter.source_program = sources["measure.py"]
    nodes, images, runtime = meter.meter(list(prepared), list(prepared.values()))
    if runtime != baseline["runtime"]:
        raise ValueError("Browser runtime differs from the development reference")
    measured = defaultdict(list)
    for n in nodes:
        if n["key"] not in prepared:
            raise ValueError("Pixel meter returned an unexpected card")
        measured[n["key"]].append(n)
    verdicts = {
        key: artifact_verdict(measured[key], row[1]) for key, row in prepared.items()
    }
    verdicts.update(dict.fromkeys(unsupported, "unassessed"))
    if any(verdicts[k] != v for k, v in expected_controls.items()):
        raise ValueError("Development pixel control result changed")
    findings = {k: verdicts[k] for k in requested}
    save_once(output / "verdicts.private.json", findings)
    save_once(
        output / "evidence.private.json",
        {
            "controls": expected_controls,
            "unsupported": unsupported,
            "nodes": nodes,
            "image_hashes": images,
            "runtime": runtime,
        },
    )
    counts = Counter(findings.values())
    summary = {
        "artifacts": len(findings),
        **{k: counts[k] for k in ("clean", "clipped", "unassessed")},
        "controls": len(controls),
        "browser_runtime": runtime["product"],
        "contrast_threshold_255": 32,
        "sources_sha256": PIXEL_PINS,
        "verdicts_sha256": sha256(
            (output / "verdicts.private.json").read_bytes()
        ).hexdigest(),
        "evidence_sha256": sha256(
            (output / "evidence.private.json").read_bytes()
        ).hexdigest(),
        "scope": "First-frame Text self-clipping on the frozen offline browser; counts are per size and native artifact hash.",
    }
    save_once(output / "summary.public.json", summary)
    return summary
