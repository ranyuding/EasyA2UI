"""Issue a blind visual packet and bind independently returned votes to exact captures."""

import argparse
import json
import secrets
from io import BytesIO
from pathlib import Path

from PIL import Image

from ..content_choice.transport import wire
from ..t06_preflight import ID, object_fields, separate, sha256, verified_json
from . import formal_endpoint

PACKET_SCHEMA = "six-arm-visual-packet-v1"
BINDINGS_SCHEMA = "six-arm-visual-bindings-v1"
VOTES_SCHEMA = "six-arm-visual-votes-v1"
RUBRIC = (
    "逐张判断卡片的视觉质量。检查文字和按钮是否可辨、是否裁切或重叠，"
    "主次和分组是否清楚。pass 表示视觉合格，fail 表示有明确问题，"
    "unknown 表示现有截图不足以判断。业务事实和动作结果由其他证据评估。"
)


def _path(value):
    path = Path(value).absolute()
    if path.resolve() != path:
        raise ValueError("Use a canonical custody path")
    return path


def _write(path, raw):
    with path.open("xb") as handle:
        handle.write(raw)
    return sha256(raw)


def _screenshot(root, row):
    path = _path(root / row["screenshot_ref"])
    if not path.is_relative_to(root):
        raise ValueError("Capture image is outside its sealed directory")
    raw = path.read_bytes()
    if sha256(raw) != row["screenshot_sha256"]:
        raise ValueError("Capture image changed after verification")
    return raw


def _anonymous_image(raw):
    with Image.open(BytesIO(raw)) as original, BytesIO() as result:
        if original.format != "PNG" or getattr(original, "n_frames", 1) != 1:
            raise ValueError("A review image must contain one PNG frame")
        clean = Image.new("RGB", original.size)
        clean.paste(original.convert("RGB"))
        clean.save(result, format="PNG")
        return result.getvalue()


def _publish(captures, capture_root, packet_root, binding_path, manifest_sha256):
    groups = {}
    for row in captures["rows"]:
        if row["status"] != "verified_capture":
            continue
        key = tuple(
            row[name]
            for name in (
                "case_id",
                "source_sha256",
                "artifact_sha256",
                "screenshot_sha256",
                "tree_sha256",
            )
        )
        groups.setdefault(key, []).append(row)
    items, bindings, images = [], {}, {}
    for matches in groups.values():
        row = matches[0]
        image = _anonymous_image(_screenshot(capture_root, row))
        for other in matches[1:]:
            _screenshot(capture_root, other)
        # The identity source is independent of assignment order and arm labels.
        ticket = secrets.token_hex(12)
        while ticket in images:
            ticket = secrets.token_hex(12)
        images[ticket] = image
        items.append(
            {"id": ticket, "image": ticket + ".png", "image_sha256": sha256(image)}
        )
        bindings[ticket] = {
            "case_id": row["case_id"],
            "source_sha256": row["source_sha256"],
            "artifact_sha256": row["artifact_sha256"],
            "screenshot_sha256": row["screenshot_sha256"],
            "tree_sha256": row["tree_sha256"],
            "targets": [
                {"arm": match["arm"], "checkpoint": match["checkpoint"]}
                for match in matches
            ],
        }
    packet = {
        "schema": PACKET_SCHEMA,
        "rubric": RUBRIC,
        "items": sorted(items, key=lambda item: item["id"]),
    }
    packet_root.mkdir(parents=True, exist_ok=False)
    for ticket, raw in images.items():
        _write(packet_root / (ticket + ".png"), raw)
    packet_raw = wire(packet)
    packet_sha = sha256(packet_raw)
    mapping = {
        "schema": BINDINGS_SCHEMA,
        "purpose": captures["purpose"],
        "plan_sha256": captures["plan_sha256"],
        "run_sha256": captures["run_sha256"],
        "capture_manifest_sha256": manifest_sha256,
        "packet_sha256": packet_sha,
        "bindings": bindings,
    }
    mapping_sha = _write(binding_path, wire(mapping))
    _write(packet_root / "manifest.json", packet_raw)
    return {
        "packet_sha256": packet_sha,
        "binding_sha256": mapping_sha,
        "tickets": len(items),
        "checkpoints_covered": sum(len(item["targets"]) for item in bindings.values()),
    }


def build_packet(
    run_root,
    capture_root,
    packet_root,
    binding_path,
    *,
    plan_sha256,
    run_sha256,
    capture_manifest_sha256,
):
    """Seal an unlabeled visual book and keep its private bindings apart."""
    from .formal_capture import read_captures
    from .formal_execute import read_completed

    run_root, capture_root, packet_root, binding_path = map(
        _path, (run_root, capture_root, packet_root, binding_path)
    )
    separate(run_root, capture_root, packet_root, binding_path)
    separate(packet_root, binding_path, Path(__file__).resolve().parents[5])
    if binding_path.exists():
        raise ValueError("Visual binding already exists")
    execution, rows = read_completed(run_root, plan_sha256, run_sha256=run_sha256)
    captures = read_captures(capture_root, manifest_sha256=capture_manifest_sha256)
    plan = execution["plan"]
    if (captures["plan_sha256"], captures["run_sha256"], captures["purpose"]) != (
        plan_sha256,
        run_sha256,
        plan["purpose"],
    ):
        raise ValueError("Capture manifest belongs to a different sealed run")
    _, _, artifacts = formal_endpoint._assignments(plan, rows)
    seen = set()
    for row in captures["rows"]:
        case = row["case_id"]
        key = case, row["arm"], row["checkpoint"]
        if (
            key in seen
            or key not in artifacts
            or row["artifact_sha256"] != artifacts[key]
            or row["source_sha256"] != plan["roster"][case]["source_sha256"]
            or (row["status"] == "verified_capture" and artifacts[key] is None)
        ):
            raise ValueError("Capture checkpoint differs from the execution archive")
        seen.add(key)
    if seen != artifacts.keys():
        raise ValueError("Capture manifest omitted an assigned checkpoint")
    return _publish(
        captures, capture_root, packet_root, binding_path, capture_manifest_sha256
    )


def _proof(folder, evidence_root, name, value, kind):
    path = folder / name
    return {
        "ref": path.relative_to(evidence_root).as_posix(),
        "sha256": _write(path, wire(value)),
        "kind": kind,
    }


def import_votes(
    packet_root,
    binding_path,
    submission,
    evidence_root,
    *,
    binding_sha256,
    submission_sha256,
    reviewer_id,
    requirements_sha256,
):
    """Turn pinned visual votes into the visual portion of the independent ledger."""
    packet_root, binding_path, submission, evidence_root = map(
        _path, (packet_root, binding_path, submission, evidence_root)
    )
    separate(packet_root, binding_path, submission)
    separate(packet_root, evidence_root, Path(__file__).resolve().parents[5])
    if requirements_sha256 is not None and not formal_endpoint._is_sha(
        requirements_sha256
    ):
        raise ValueError("Invalid required-item ledger digest")
    mapping = verified_json(binding_path, binding_sha256)
    if mapping["schema"] != BINDINGS_SCHEMA:
        raise ValueError("Invalid visual binding manifest")
    packet = verified_json(packet_root / "manifest.json", mapping["packet_sha256"])
    if packet["schema"] != PACKET_SCHEMA:
        raise ValueError("Invalid visual packet")
    items = {item["id"]: item for item in packet["items"]}
    if items.keys() != mapping["bindings"].keys():
        raise ValueError("Visual packet and private map differ")
    submitted = object_fields(
        verified_json(submission, submission_sha256),
        {"schema", "packet_sha256", "reviewer_id", "independent", "votes"},
        "visual votes",
    )
    if (
        not isinstance(reviewer_id, str)
        or not ID.fullmatch(reviewer_id)
        or submitted["schema"] != VOTES_SCHEMA
        or submitted["reviewer_id"] != reviewer_id
        or submitted["independent"] is not True
        or submitted["packet_sha256"] != mapping["packet_sha256"]
        or not isinstance(submitted["votes"], list)
    ):
        raise ValueError("Visual votes lack independent attribution or packet binding")
    declared = {}
    for value in submitted["votes"]:
        vote = object_fields(
            value, {"id", "status", "reason", "allow_exact_reuse"}, "visual vote"
        )
        ticket = vote["id"]
        if (
            not isinstance(ticket, str)
            or ticket not in items
            or ticket in declared
            or vote["status"] not in {"pass", "fail", "unknown"}
            or not isinstance(vote["reason"], str)
            or (vote["status"] != "pass" and not vote["reason"].strip())
            or type(vote["allow_exact_reuse"]) is not bool
        ):
            raise ValueError("Visual submission has an invalid vote")
        targets = mapping["bindings"][ticket]["targets"]
        if len(targets) > 1 and vote["allow_exact_reuse"] is not True:
            raise ValueError(
                "A shared visual judgment needs explicit exact-frame reuse approval"
            )
        item = items[ticket]
        image = _path(packet_root / item["image"])
        if (
            image != packet_root / (ticket + ".png")
            or sha256(image.read_bytes()) != item["image_sha256"]
        ):
            raise ValueError("Reviewed image differs from the frozen packet")
        declared[ticket] = vote

    folder = evidence_root / ("visual-" + submission_sha256)
    folder.mkdir(parents=True, exist_ok=False)
    checks = []
    for ticket, vote in sorted(declared.items()):
        private = mapping["bindings"][ticket]
        subject = {key: private[key] for key in formal_endpoint.SUBJECT_FIELDS}
        evidence = _proof(
            folder,
            evidence_root,
            ticket + ".json",
            {
                "submission_sha256": submission_sha256,
                "packet_sha256": mapping["packet_sha256"],
                "reviewer_id": reviewer_id,
                "blind_image_sha256": items[ticket]["image_sha256"],
                "capture_image_sha256": private["screenshot_sha256"],
                "capture_tree_sha256": private["tree_sha256"],
                "vote": vote,
            },
            "independent_review",
        )
        scope = None
        if len(subject["targets"]) > 1:
            scope = _proof(
                folder,
                evidence_root,
                ticket + "-scope.json",
                {
                    "schema": formal_endpoint.SCOPE_SCHEMA,
                    "plan_sha256": mapping["plan_sha256"],
                    "run_sha256": mapping["run_sha256"],
                    **subject,
                    "evidence_sha256": evidence["sha256"],
                },
                "independent_scope_adjudication",
            )
        checks.append(
            {
                **subject,
                "dimension": "visual",
                "item": None,
                "status": vote["status"],
                "evidence": evidence,
                "scope_evidence": scope,
            }
        )
    return {
        "schema": formal_endpoint.REVIEWS_SCHEMA,
        "plan_sha256": mapping["plan_sha256"],
        "run_sha256": mapping["run_sha256"],
        "requirements_sha256": requirements_sha256,
        "checks": checks,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", type=Path, required=True)
    parser.add_argument("--plan-sha", required=True)
    parser.add_argument("--run-sha", required=True)
    parser.add_argument("--captures", type=Path, required=True)
    parser.add_argument("--captures-sha", required=True)
    parser.add_argument("--packet", type=Path, required=True)
    parser.add_argument("--private-binding", type=Path, required=True)
    args = parser.parse_args()
    receipt = build_packet(
        args.run,
        args.captures,
        args.packet,
        args.private_binding,
        plan_sha256=args.plan_sha,
        run_sha256=args.run_sha,
        capture_manifest_sha256=args.captures_sha,
    )
    print(json.dumps(receipt, sort_keys=True))


if __name__ == "__main__":
    main()
