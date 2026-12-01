"""Deterministic layout search for the shared-renderer development comparison."""

import hashlib
import time

from . import portable_layout_menus as menus


def alternatives(task_key, content, base):
    if content["size"] == "2x2":
        return menus.small_menu(content, base, task_key)
    if content["size"] == "2x4":
        return menus.wide_menu(content, base)
    raise ValueError("Unsupported card size")


def search(task_key, content, catalog_options, fit):
    """Preserve a passing L6 route and try content-derived trees if it fails.

    fit is the same renderer and verification callback used by the other arms.
    The menu contains only candidates constructed from the plan and source.
    """
    base = menus.stage.program_route(content)

    def candidates():
        yield "original", base
        yield from (
            ("program_variant", t) for t in alternatives(task_key, content, base)
        )
        yield from (("shared_catalog", c["tree"]) for c in catalog_options)

    seen = set()
    attempts = []
    for origin, tree in candidates():
        key = menus.canonical(tree)
        if key in seen:
            continue
        seen.add(key)
        started = time.perf_counter()
        note = {"source": origin, "tree_sha256": hashlib.sha256(key).hexdigest()}
        try:
            native = fit(tree)
        except ValueError as exc:
            reason = str(exc)
            status = "unknown" if reason.startswith("geometry_unknown") else "fail"
            note.update(status=status, reason=reason)
        else:
            if native is None:
                raise RuntimeError("A passing evaluator must return a native artifact")
            note["status"] = "pass"
        note["elapsed_ms"] = (time.perf_counter() - started) * 1000
        attempts.append(note)
        if note["status"] == "pass":
            return {
                "tree": tree,
                "native": native,
                "attempts": attempts,
                "unknown": False,
            }
    return {
        "tree": None,
        "native": None,
        "attempts": attempts,
        "unknown": any(a["status"] == "unknown" for a in attempts),
    }
