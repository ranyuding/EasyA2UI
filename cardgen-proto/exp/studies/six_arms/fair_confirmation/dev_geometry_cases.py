"""Seal a development-only, fixed-structure geometry tuning sample."""

import hashlib
import json
import re
from collections import Counter
from pathlib import Path

DEV92 = "layout_4arm_dev92_20261201"
SELECTION_SALT = "six-arm-geometry-tuning-dev92-20261201-v1"
# Sorted task IDs of the layout-ready seats with an archived model tree.
ELIGIBILITY_SHA256 = "0371395ed650a9ec1d68a4a2e62d6c3b01af5c5dacc09564ee1848a402b98cef"
ARCHIVE = {
    "manifest": (
        "inputs/manifest.private.json",
        "141276011f096fbf7ce6cd5a220603fda2ddfb18dc5b9464eab89c93f1fd05df",
    ),
    "registration": (
        "runner/registration.private.json",
        "98ce2dd415487d851c59a2b6362b24fc17b02ef857c1e456fac32c83a1a7914b",
    ),
    "completion": (
        "runner/output/completed.private.json",
        "fca4df03be4b10b47cb8e619057f5825ca1001df8c92a5fffe16aaf24676104d",
    ),
}
CALIBRATION_PER_SIZE = 3
VALIDATION_PER_SIZE = 4
SIZES = ("2x2", "2x4")
HISTORICAL_STRUCTURE_CALLS = {
    "dev8_common_geometry_20261130": "cases",
    "layout_4arm_dev10_20261130": "outputs",
}


def _sha256(payload):
    return hashlib.sha256(payload).hexdigest()


def _salted_digest(*values):
    return _sha256(json.dumps((SELECTION_SALT, *values)).encode("utf-8"))


def _verified(path, expected_hash):
    data = path.read_bytes()
    if _sha256(data) != expected_hash:
        raise ValueError(f"Archived development bytes differ for {path.name}")
    return data


def _file(root, *parts):
    file = root.joinpath(*parts)
    if file.resolve() != file or not file.is_relative_to(root):
        raise ValueError("Development archive path escapes its registered location")
    return file


def _select(eligible):
    """Split opaque identities before opening any selected values or trees."""
    family_counts = {
        size: len({row["family_id"] for row in eligible if row["size"] == size})
        for size in SIZES
    }
    used_families = set()
    selected = []
    quota = CALIBRATION_PER_SIZE + VALIDATION_PER_SIZE
    # Give the scarce size first pick of any families shared across card sizes.
    for size in sorted(SIZES, key=lambda size: (family_counts[size], size)):
        ranked = sorted(
            (row for row in eligible if row["size"] == size),
            key=lambda row: (
                _salted_digest("family-rank", size, row["family_id"]),
                _salted_digest("case-rank", row["task_id"]),
            ),
        )
        count = 0
        for row in ranked:
            family = row["family_id"]
            if family in used_families:
                continue
            used_families.add(family)
            split = "calibration" if count < CALIBRATION_PER_SIZE else "validation"
            selected.append((split, row))
            count += 1
            if count == quota:
                break
        if count != quota:
            raise ValueError("Development archive cannot meet the unique-family quota")
    return tuple(
        sorted(
            selected,
            key=lambda pair: (
                pair[0],
                pair[1]["size"],
                _salted_digest("case-order", pair[1]["task_id"]),
            ),
        )
    )


def _structure_receipt(vault, task_id, call):
    payload = call["payload_sha256"]
    if call["phase"] != "structure" or not re.fullmatch(r"[a-f0-9]{64}", payload):
        raise ValueError("Seat lacks a registered structure request")
    receipt = Path(call["receipt_file"])
    location = receipt.relative_to(vault)
    if call["origin"] == "historical":
        folder = HISTORICAL_STRUCTURE_CALLS.get(location.parts[0])
        if folder is None:
            raise ValueError(
                "Historical receipt does not belong to a registered development run"
            )
        expected = Path(location.parts[0], folder, task_id, "L5")
    elif call["origin"] in ("new", "batch_reuse"):
        expected = Path(DEV92, "runner", "output", "requests", payload)
    else:
        raise ValueError("Unregistered development call origin")
    if location != expected / "calls" / "structure" / "call.json":
        raise ValueError(
            "Structure request came from outside the registered development calls"
        )
    return _file(vault, *location.parts)


def _load_case(engine, vault, split, row, structure_path):
    folder = structure_path.parent
    l5 = row["arms"]["L5"]
    if json.loads(_file(folder, "result.json").read_bytes()) != l5:
        raise ValueError("Archived L5 seat differs from the pinned completion")
    shared = folder.parent / "shared"
    content = json.loads(
        _verified(_file(shared, "content.json"), row["content_sha256"])
    )
    source = json.loads(
        _verified(_file(shared, "selected_source.json"), row["selected_source_sha256"])
    )
    if source["size"] != row["size"] or content["size"] != row["size"]:
        raise ValueError("Selected inputs differ from their registered card size")

    (call,) = l5["phase_calls"]
    path = _structure_receipt(vault, row["task_id"], call)
    receipt = json.loads(_verified(path, call["receipt_sha256"]))
    if receipt["stage"] != "structure" or receipt["request_id"] != call["request_id"]:
        raise ValueError("Structure-call receipt differs from the completed seat")
    _verified(_file(path.parent, "messages.json"), call["messages_sha256"])
    raw = _verified(_file(path.parent, "response.txt"), call["raw_sha256"])
    tree_data = structure_path.read_bytes()
    structure = json.loads(tree_data)
    if (
        engine.model.parse_output(
            "structure", raw.decode("utf-8"), source, content=content
        )
        != structure
    ):
        raise ValueError("Archived structure differs from the original parsed response")

    return {
        "case_id": _salted_digest("case-id", row["task_id"])[:24],
        "split": split,
        "size": row["size"],
        "content": content,
        "structure": structure,
        "source": source,
        "source_pins": {
            "input_sha256": row["input_sha256"],
            "content_sha256": row["content_sha256"],
            "selected_source_sha256": row["selected_source_sha256"],
            "structure_sha256": _sha256(tree_data),
            "structure_receipt_sha256": call["receipt_sha256"],
            "structure_messages_sha256": call["messages_sha256"],
            "structure_response_sha256": call["raw_sha256"],
        },
    }


def load_cases(engine, vault_root):
    """Return anonymized registration metadata and private fixed-input cases."""
    vault = Path(vault_root).resolve()
    base = _file(vault, DEV92)
    docs = {
        name: json.loads(_verified(_file(base, relative), digest))
        for name, (relative, digest) in ARCHIVE.items()
    }
    manifest, registration, completion = (
        docs["manifest"],
        docs["registration"],
        docs["completion"],
    )
    tasks = manifest["cases"]
    completed = completion["cases"]
    ordered = registration["ordered_tasks"]
    if (
        registration["inputs_sha256"] != ARCHIVE["manifest"][1]
        or completion["registration_sha256"] != ARCHIVE["registration"][1]
        or len(set(ordered)) != len(ordered)
        or len(tasks) != 92
        or [task["task_id"] for task in tasks] != ordered
        or [row["task_id"] for row in completed] != ordered
    ):
        raise ValueError("Development input, registration and completion do not match")

    coverage = {size: Counter() for size in SIZES}
    eligible = []
    structures = {}
    for task, row in zip(tasks, completed, strict=True):
        if (
            task["family_id"] != row["family_id"]
            or task["size"] != row["size"]
            or task["raw_sha256"] != row["input_sha256"]
        ):
            raise ValueError(
                "A completed development seat differs from the input roster"
            )
        size = row["size"]
        coverage[size]["roster"] += 1
        if not row["plan"]["layout_ready"]:
            continue
        coverage[size]["layout_ready"] += 1
        task_id = row["task_id"]
        path = _file(base, "runner", "output", "cases", task_id, "L5", "structure.json")
        if path.is_file():
            eligible.append(row)
            structures[task_id] = path
            coverage[size]["structure_present"] += 1

    eligibility = _sha256(
        json.dumps(sorted(structures), separators=(",", ":")).encode("utf-8")
    )
    if eligibility != ELIGIBILITY_SHA256:
        raise ValueError(
            "Development eligibility frame differs from the archived inventory"
        )
    chosen = _select(eligible)
    cases = tuple(
        _load_case(engine, vault, split, row, structures[row["task_id"]])
        for split, row in chosen
    )
    if len({case["case_id"] for case in cases}) != len(cases):
        raise ValueError("Opaque case IDs are not unique")
    return {
        "schema": "six-arm-dev92-geometry-tuning-sample-v1",
        "archive": {name: digest for name, (_, digest) in ARCHIVE.items()},
        "eligibility_sha256": eligibility,
        "selection_salt": SELECTION_SALT,
        "conditional_on": "layout_ready_and_archived_model_structure",
        "coverage": {size: dict(coverage[size]) for size in SIZES},
        "eligible_families": len({row["family_id"] for row in eligible}),
        "cases": [
            {
                "case_id": case["case_id"],
                "split": case["split"],
                "size": case["size"],
                "family_id": _salted_digest("family-id", row["family_id"])[:24],
                "source_pins": case["source_pins"],
            }
            for (_, row), case in zip(chosen, cases, strict=True)
        ],
    }, cases
