"""Seal and recheck an isolated T06 intake locally, without executing the study."""

import argparse
import hashlib
import json
import re
import unicodedata
from datetime import datetime, timedelta
from pathlib import Path

from dataset.audit_common import bindings, pointer, unique_object

COUNT = 20
ARMS = ["L5", "L5b", "L5c", "L6"]
DESIGN = {
    "arms": ARMS,
    "runs_per_case": 1,
    "primary": "paired_l6_minus_l5_technical_passes",
    "allow_content_drop": False,
}
CONTROL_ROLES = {
    "shared_plan",
    "arms",
    "candidate_catalog",
    "geometry",
    "fonts",
    "renderer",
    "scoring",
}
CASE_FILES = {"request.json", "snapshot.json", "actions.json"}
CASE_KEYS = {
    "case_id",
    "family_id",
    "parent_family_id",
    "variant",
    "request_sha256",
    "snapshot_sha256",
    "actions_sha256",
}
ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,79}")
SHA = re.compile(r"[0-9a-f]{64}")
ANSWER_KEYS = {
    "answer",
    "answers",
    "gold",
    "golden",
    "golden_result",
    "reference_artifacts",
    "evaluation",
    "layout_inputs",
}
EXPORT_KEYS = {"golden_result", "reference_artifacts", "layout_inputs"}


class EvidenceIssue(ValueError):
    """A stable diagnostic code that contains no case data."""

    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def sha256(raw):
    return hashlib.sha256(raw).hexdigest()


def canonical(value):
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")


def query_fingerprint(query):
    if not isinstance(query, str) or not query.strip():
        raise ValueError("Missing original query")
    normalized = "".join(unicodedata.normalize("NFKC", query).casefold().split())
    return sha256(normalized.encode("utf-8"))


def object_fields(value, expected, label):
    if not isinstance(value, dict) or set(value) != expected:
        raise ValueError(f"Unexpected fields in {label}")
    return value


def verified_json(path, expected):
    if not isinstance(expected, str) or not SHA.fullmatch(expected):
        raise ValueError(f"Invalid registered digest for {path.name}")
    try:
        raw = path.read_bytes()
    except OSError as exc:
        raise ValueError(f"Cannot read registered file {path.name}") from exc
    if sha256(raw) != expected:
        raise ValueError(f"Registered digest mismatch for {path.name}")
    return json.loads(raw, object_pairs_hook=unique_object)


def separate(*paths):
    for index, path in enumerate(paths):
        for other in paths[index + 1 :]:
            if path.is_relative_to(other) or other.is_relative_to(path):
                raise ValueError(
                    "Intake, answers, controls and history must be separate"
                )


def inventory(folder, expected):
    if not folder.is_dir() or {item.name for item in folder.iterdir()} != expected:
        raise ValueError(f"Unregistered or missing entries under {folder.name}")
    if any(item.resolve() != item for item in folder.iterdir()):
        raise ValueError(f"Linked entry under {folder.name}")


def validate_timestamp(value):
    if not isinstance(value, str):
        raise TypeError("Timestamp must be ISO 8601 UTC text")
    d = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if d.utcoffset() != timedelta(0):
        raise ValueError("Timestamp must be ISO 8601 UTC")


def validate_approval(value):
    row = object_fields(value, {"approved_by", "approved_at_utc"}, "custodian approval")
    if not isinstance(row["approved_by"], str) or not row["approved_by"].strip():
        raise ValueError("Missing custodian approval")
    validate_timestamp(row["approved_at_utc"])


def validate_controls(entries, root):
    if not isinstance(entries, list):
        raise TypeError("Control manifest must be a list")
    seen = set()
    for item in entries:
        row = object_fields(item, {"role", "path", "sha256"}, "control manifest")
        role = row["role"]
        if role not in CONTROL_ROLES:
            raise ValueError("Unknown control role")
        relative = Path(row["path"])
        path = root / relative
        if (
            relative.is_absolute()
            or path.resolve() != path
            or not path.is_relative_to(root)
        ):
            raise ValueError("Control file is outside its declared root")
        if not path.is_file() or sha256(path.read_bytes()) != row["sha256"]:
            raise ValueError("Registered study control changed")
        seen.add(role)
    if seen != CONTROL_ROLES:
        raise ValueError("Missing required study controls")


def declared_paths(content):
    declared = set()
    for binding in content.get("candidateDataBindings", []):
        root = binding["writeResultTo"].rstrip("/")
        fields = binding["candidateOutputFields"]
        if not root.startswith("/") or not isinstance(fields, list):
            raise ValueError("Invalid data binding declaration")
        for field in fields:
            if not isinstance(field, str) or not field.strip("/"):
                raise ValueError("Invalid candidate field path")
            path = (
                field
                if field.startswith(root + "/")
                else root + "/" + field.lstrip("/")
            )
            declared.add(path)
    return declared


def sample_value(tree, path):
    value = pointer(tree, path)
    if value is None or (isinstance(value, str) and not value.strip()):
        raise ValueError("Missing concrete sample value")
    return value


def _reject_embedded_exports(value):
    pending = [value]
    while pending:
        item = pending.pop()
        if isinstance(item, dict):
            if EXPORT_KEYS & item.keys():
                raise EvidenceIssue(
                    "export_metadata_in_input",
                    "Embedded research export metadata in model input",
                )
            pending.extend(item.values())
        elif isinstance(item, list):
            pending.extend(item)


def request_fingerprint(request, content):
    utterance = request.get("utterance", {})
    if not isinstance(utterance, dict):
        raise TypeError("Invalid original utterance metadata")
    originals = [
        value
        for value in (
            utterance.get("original"),
            request.get("originalQuery"),
            content.get("originalQuery"),
        )
        if value is not None
    ]
    fingerprints = {query_fingerprint(value) for value in originals}
    if len(fingerprints) > 1:
        raise ValueError("Conflicting original request text")
    if fingerprints:
        return fingerprints.pop()
    return query_fingerprint(content.get("userQuery"))


def checked_samples(request, snapshot, actions, row, evidence_kind):
    if not isinstance(request, dict) or ANSWER_KEYS & request.keys():
        raise EvidenceIssue(
            "request_payload_invalid", "Unexpected answer metadata in request"
        )
    content = request.get("content", request)
    if not isinstance(content, dict) or ANSWER_KEYS & content.keys():
        raise EvidenceIssue(
            "request_payload_invalid", "Unexpected answer metadata in request content"
        )
    _reject_embedded_exports(request)
    size = content.get("size")
    if size not in {"2x2", "2x4"}:
        raise ValueError("Unsupported card size")
    fingerprint = request_fingerprint(request, content)
    snapshot = object_fields(
        snapshot,
        {
            "request_sha256",
            "source_kind",
            "captured_at_utc",
            "capture_ref",
            "sample_data",
        },
        "snapshot",
    )
    if (
        snapshot["request_sha256"] != row["request_sha256"]
        or snapshot["source_kind"] != evidence_kind
    ):
        raise EvidenceIssue(
            "snapshot_provenance_mismatch",
            "Snapshot provenance does not match the registered request",
        )
    validate_timestamp(snapshot["captured_at_utc"])
    if (
        not isinstance(snapshot["capture_ref"], str)
        or not snapshot["capture_ref"].strip()
    ):
        raise ValueError("Missing snapshot provenance")
    tree = snapshot["sample_data"]
    if not isinstance(tree, dict):
        raise TypeError("Snapshot must contain a data object")
    _reject_embedded_exports(tree)
    display = declared_paths(content)
    for path in display:
        try:
            sample_value(tree, path)
        except (KeyError, IndexError, TypeError, ValueError) as exc:
            raise EvidenceIssue(
                "display_value_missing", "Missing concrete sample value"
            ) from exc
    actions = object_fields(
        actions,
        {"request_sha256", "snapshot_sha256", "parameters"},
        "action parameters",
    )
    if (
        actions["request_sha256"] != row["request_sha256"]
        or actions["snapshot_sha256"] != row["snapshot_sha256"]
    ):
        raise EvidenceIssue(
            "action_provenance_mismatch",
            "Action parameters are unrelated to this request or snapshot",
        )
    paths = set()
    for event in content.get("candidateEventCandidates", []):
        handler = event.get("action")
        if (
            not isinstance(handler, dict)
            or not handler.get("call")
            or not isinstance(handler.get("args"), dict)
        ):
            raise EvidenceIssue(
                "action_handler_invalid", "Incomplete registered action handler"
            )
        paths.update(path for _, path in bindings(handler["args"]))
    bank = actions["parameters"]
    if not isinstance(bank, dict) or paths != bank.keys():
        raise EvidenceIssue(
            "action_parameter_paths_mismatch",
            "Action parameter paths do not match the request",
        )
    for path in paths:
        try:
            value = sample_value(tree, path)
        except (KeyError, IndexError, TypeError, ValueError) as exc:
            raise EvidenceIssue(
                "action_parameter_value_missing", "Missing concrete sample value"
            ) from exc
        if canonical(value) != canonical(bank[path]):
            raise EvidenceIssue(
                "action_parameter_value_mismatch",
                "Action parameter value does not match snapshot",
            )
    return {
        "query_fingerprint": fingerprint,
        "size": size,
        "display_paths": len(display),
        "bound_action_parameters": len(paths),
    }


def family_check(row, parent_groups, historical_families, family_parents):
    family, parent = row["family_id"], row["parent_family_id"]
    if (
        not isinstance(family, str)
        or not ID.fullmatch(family)
        or family in historical_families
    ):
        raise ValueError("Invalid or reused family identifier")
    variant = row["variant"]
    if variant == "same_domain":
        if parent is not None:
            raise ValueError("An independent case cannot declare a historical parent")
    elif variant in {"reworded", "changed_entities_or_values"}:
        if parent not in historical_families:
            raise ValueError("Variant has no registered historical family")
        if parent_groups.setdefault(parent, family) != family:
            raise ValueError("Variants of one historical family were split")
    else:
        raise ValueError("Unknown relation to historical cases")
    if family_parents.setdefault(family, parent) != parent:
        raise ValueError("One new family has conflicting historical parents")


def build_registration(
    input_root,
    answers_root,
    controls_root,
    history_file,
    *,
    intake_sha256,
    history_sha256,
):
    input_root, answers_root, controls_root, history_file = (
        Path(path).resolve()
        for path in (input_root, answers_root, controls_root, history_file)
    )
    separate(input_root, answers_root, controls_root, history_file)
    if not answers_root.is_dir() or not controls_root.is_dir():
        raise ValueError("Missing separate answers or controls directory")
    inventory(input_root, {"intake.json", "cases"})
    intake = verified_json(input_root / "intake.json", intake_sha256)
    object_fields(
        intake,
        {"schema", "evidence_kind", "custodian", "design", "controls", "cases"},
        "intake",
    )
    evidence_kind = intake["evidence_kind"]
    if intake["schema"] != "t06-intake-v1" or evidence_kind not in {
        "actual_capture",
        "synthetic",
    }:
        raise ValueError("Unexpected intake mode or schema")
    if canonical(intake["design"]) != canonical(DESIGN):
        raise ValueError("Unregistered T06 design")
    validate_approval(intake["custodian"])
    validate_controls(intake["controls"], controls_root)
    history = verified_json(history_file, history_sha256)
    object_fields(
        history,
        {"schema", "query_fingerprints", "family_ids"},
        "history identity index",
    )
    if history["schema"] != "t06-history-v1":
        raise ValueError("Unrecognized historical identity index")
    historical_queries = set(history["query_fingerprints"])
    historical_families = set(history["family_ids"])
    if evidence_kind == "actual_capture" and (
        not historical_queries or not historical_families
    ):
        raise ValueError("Real intake requires historical request and family coverage")
    if any(not isinstance(x, str) or not SHA.fullmatch(x) for x in historical_queries):
        raise ValueError("Invalid historical query fingerprint")
    if any(not isinstance(x, str) or not ID.fullmatch(x) for x in historical_families):
        raise ValueError("Invalid historical family identifier")
    cases = intake["cases"]
    if not isinstance(cases, list) or len(cases) != COUNT:
        raise ValueError("T06 requires exactly 20 cases")
    seen, queries, family_parents, parent_groups = set(), set(), {}, {}
    for value in cases:
        row = object_fields(value, CASE_KEYS, "registered case")
        case = row["case_id"]
        if not isinstance(case, str) or not ID.fullmatch(case) or case in seen:
            raise ValueError("Invalid or duplicate case identifier")
        family_check(row, parent_groups, historical_families, family_parents)
        seen.add(case)
    case_root = input_root / "cases"
    inventory(case_root, seen)
    registrations = []
    for row in cases:
        directory = case_root / row["case_id"]
        inventory(directory, CASE_FILES)
        request = verified_json(directory / "request.json", row["request_sha256"])
        snapshot = verified_json(directory / "snapshot.json", row["snapshot_sha256"])
        actions = verified_json(directory / "actions.json", row["actions_sha256"])
        observed = checked_samples(request, snapshot, actions, row, evidence_kind)
        fp = observed["query_fingerprint"]
        if fp in queries or fp in historical_queries:
            raise ValueError("Duplicate or previously observed original query")
        queries.add(fp)
        registrations.append({**row, **observed})
    return {
        "schema": "t06-registration-v1",
        "intake_sha256": intake_sha256,
        "history_sha256": history_sha256,
        "preflight_sha256": sha256(Path(__file__).read_bytes()),
        "evidence_kind": evidence_kind,
        "assigned": COUNT,
        "families": len(family_parents),
        "eligible_for_real_run": evidence_kind == "actual_capture",
        "design": DESIGN,
        "controls": intake["controls"],
        "cases": registrations,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("seal", "check"))
    for name in (
        "input-root",
        "answers-root",
        "controls-root",
        "history-file",
        "registration",
    ):
        parser.add_argument("--" + name, type=Path, required=True)
    for name in ("intake-sha256", "history-sha256"):
        parser.add_argument("--" + name, required=True)
    parser.add_argument("--registration-sha256")
    args = parser.parse_args()
    registration = args.registration.resolve()
    separate(
        registration,
        args.input_root.resolve(),
        args.answers_root.resolve(),
        args.controls_root.resolve(),
        args.history_file.resolve(),
    )
    result = build_registration(
        args.input_root,
        args.answers_root,
        args.controls_root,
        args.history_file,
        intake_sha256=args.intake_sha256,
        history_sha256=args.history_sha256,
    )
    payload = canonical(result) + b"\n"
    if args.command == "seal":
        with registration.open("xb") as file:
            file.write(payload)
    elif (
        args.registration_sha256 != sha256(payload)
        or registration.read_bytes() != payload
    ):
        raise ValueError("Current inputs differ from the approved registration")
    print(
        json.dumps(
            {
                "registration_sha256": sha256(payload),
                "assigned": result["assigned"],
                "families": result["families"],
                "eligible_for_real_run": result["eligible_for_real_run"],
                "provider_intents": 0,
            }
        )
    )


if __name__ == "__main__":
    main()
