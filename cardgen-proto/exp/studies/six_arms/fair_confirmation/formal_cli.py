"""Dispatch a pinned confirmation queue or score an independently reviewed run."""

import argparse
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory


def _manifest(args, name):
    path = getattr(args, name)
    sha256 = getattr(args, name + "_sha")
    if (path is None) != (sha256 is None):
        raise ValueError(f"Supply both the {name} manifest and its independent digest")
    return (path, sha256) if path is not None else None


def _publish_checks(destination, raw):
    """Publish a closed file without replacing a previous independent ledger."""
    with TemporaryDirectory(dir=destination.parent) as temp:
        staged = Path(temp) / "checks"
        staged.write_bytes(raw)
        try:
            os.link(staged, destination)
        except FileExistsError:
            if (
                destination.resolve() != destination
                or not destination.is_file()
                or destination.read_bytes() != raw
            ):
                raise ValueError("Existing independent checks ledger differs") from None


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    commands = cli.add_subparsers(dest="command", required=True)

    execute = commands.add_parser("execute", help="Advance the official queue only")
    execute.add_argument("--input", type=Path, required=True)
    execute.add_argument("--history", type=Path, required=True)
    execute.add_argument("--release", type=Path, required=True)
    execute.add_argument("--release-sha", required=True)
    execute.add_argument("--plan-sha", required=True)
    execute.add_argument("--output", type=Path, required=True)
    execute.add_argument("--answers-root", type=Path, required=True)
    execute.add_argument("--dispatch", action="store_true", required=True)

    host = commands.add_parser(
        "host-fingerprint", help="Read the selected device's installed host build"
    )
    for name in ("serial", "bundle", "window-name"):
        host.add_argument("--" + name, required=True)
    host.add_argument("--hdc", default="hdc")

    for command in ("capture-plan", "capture-execute"):
        camera = commands.add_parser(
            command, help="Register or execute sealed native capture"
        )
        for name in ("input", "history", "release", "run", "output"):
            camera.add_argument("--" + name, type=Path, required=True)
        for name in ("release-sha", "plan-sha", "run-sha"):
            camera.add_argument("--" + name, required=True)
        if command == "capture-plan":
            camera.add_argument("--host", type=Path, required=True)
            camera.add_argument("--host-sha", required=True)
        else:
            camera.add_argument("--assignment-sha", required=True)
            camera.add_argument("--serial", required=True)
            camera.add_argument("--dispatch", action="store_true", required=True)

    votes = commands.add_parser(
        "visual-votes", help="Bind a blind vote export to the private key"
    )
    for name in ("packet", "binding", "votes", "evidence-root", "checks-output"):
        votes.add_argument("--" + name, type=Path, required=True)
    for name in ("binding-sha", "votes-sha", "reviewer"):
        votes.add_argument("--" + name, required=True)
    votes.add_argument("--requirements-sha")

    native = commands.add_parser(
        "native-checks", help="Project verified first-frame evidence"
    )
    for name in ("captures", "evidence-root", "checks-output"):
        native.add_argument("--" + name, type=Path, required=True)
    native.add_argument("--captures-sha", required=True)
    native.add_argument("--requirements-sha")

    score = commands.add_parser(
        "score", help="Recompute the independently pinned endpoint"
    )
    score.add_argument("--run", type=Path, required=True)
    score.add_argument("--plan-sha", required=True)
    score.add_argument("--run-sha", required=True)
    score.add_argument("--evidence-root", type=Path, required=True)
    score.add_argument("--requirements", type=Path)
    score.add_argument("--requirements-sha")
    score.add_argument("--reviews", type=Path)
    score.add_argument("--reviews-sha")
    score.add_argument(
        "--review-ledger",
        nargs=2,
        action="append",
        default=[],
        metavar=("PATH", "SHA256"),
    )
    score.add_argument("--captures", type=Path)
    score.add_argument("--captures-sha")
    args = cli.parse_args()
    if args.command == "execute":
        from ..portable_layout_engine import load_engine
        from .formal_execute import run_registered

        receipt = run_registered(
            load_engine(native_alignment=True),
            args.input,
            args.history,
            args.release,
            args.output,
            release_sha256=args.release_sha,
            plan_sha256=args.plan_sha,
            answers_root=args.answers_root,
            dispatch=args.dispatch,
        )
    elif args.command == "host-fingerprint":
        from .formal_capture import fingerprint_host

        receipt = fingerprint_host(args.serial, args.hdc, args.bundle, args.window_name)
    elif args.command in {"capture-plan", "capture-execute"}:
        from ..portable_layout_engine import load_engine
        from ..t06_preflight import verified_json
        from .formal_capture import capture_registered, prepare_capture

        engine = load_engine(native_alignment=True)
        inputs = {
            "input_root": args.input,
            "history_file": args.history,
            "release_file": args.release,
            "release_sha256": args.release_sha,
            "plan_sha256": args.plan_sha,
            "run_sha256": args.run_sha,
        }
        if args.command == "capture-plan":
            receipt = prepare_capture(
                engine,
                args.run,
                args.output,
                host=verified_json(args.host, args.host_sha),
                **inputs,
            )
        else:
            receipt = capture_registered(
                engine,
                args.run,
                args.output,
                assignment_sha256=args.assignment_sha,
                dispatch=args.dispatch,
                serial=args.serial,
                **inputs,
            )
    elif args.command in {"visual-votes", "native-checks"}:
        from ..content_choice.transport import wire
        from ..t06_preflight import SHA, sha256, verified_json

        root = args.evidence_root.resolve(strict=True)
        destination = args.checks_output.absolute()
        if (
            destination == root
            or not destination.is_relative_to(root)
            or destination != destination.resolve()
        ):
            raise ValueError(
                "Keep the checks ledger under the independent evidence directory"
            )
        first = destination.relative_to(root).parts[0].lower()
        if first.startswith("visual-") and SHA.fullmatch(first[7:]):
            raise ValueError("Keep the checks ledger outside sealed visual submissions")
        if args.requirements_sha is not None and not SHA.fullmatch(
            args.requirements_sha
        ):
            raise ValueError("Supply the canonical required-item ledger digest")
        if args.command == "visual-votes":
            from .formal_visual import import_votes

            ledger = import_votes(
                args.packet,
                args.binding,
                args.votes,
                root,
                binding_sha256=args.binding_sha,
                submission_sha256=args.votes_sha,
                reviewer_id=args.reviewer,
                requirements_sha256=args.requirements_sha,
            )
        else:
            from .formal_capture import native_frame_checks
            from .formal_endpoint import REVIEWS_SCHEMA

            manifest = verified_json(args.captures / "captures.json", args.captures_sha)
            ledger = {
                "schema": REVIEWS_SCHEMA,
                "plan_sha256": manifest["plan_sha256"],
                "run_sha256": manifest["run_sha256"],
                "requirements_sha256": args.requirements_sha,
                "checks": native_frame_checks(
                    args.captures, root, manifest_sha256=args.captures_sha
                ),
            }
        raw = wire(ledger)
        _publish_checks(destination, raw)
        receipt = {"checks": len(ledger["checks"]), "ledger_sha256": sha256(raw)}
        if args.command == "visual-votes":
            submitted = len(verified_json(args.votes, args.votes_sha)["votes"])
            receipt["submitted_votes"] = submitted
            receipt["pending_exact_reuse_votes"] = submitted - receipt["checks"]
    else:
        from .formal_endpoint import load_registered_adjudication

        receipt = load_registered_adjudication(
            args.run,
            plan_sha256=args.plan_sha,
            run_sha256=args.run_sha,
            evidence_root=args.evidence_root,
            requirements=_manifest(args, "requirements"),
            reviews=_manifest(args, "reviews"),
            additional_reviews=args.review_ledger,
            captures=_manifest(args, "captures"),
        )
    print(json.dumps(receipt, sort_keys=True, allow_nan=False))


if __name__ == "__main__":
    main()
