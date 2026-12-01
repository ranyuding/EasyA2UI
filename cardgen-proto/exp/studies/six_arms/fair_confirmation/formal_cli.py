"""Dispatch a pinned confirmation queue or score an independently reviewed run."""

import argparse
import json
from pathlib import Path


def _manifest(args, name):
    path = getattr(args, name)
    sha256 = getattr(args, name + "_sha")
    if (path is None) != (sha256 is None):
        raise ValueError(f"Supply both the {name} manifest and its independent digest")
    return (path, sha256) if path is not None else None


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
    args = cli.parse_args()
    if args.command == "execute":
        from ..portable_layout_engine import load_engine
        from .formal_execute import run_registered

        receipt = run_registered(
            load_engine(),
            args.input,
            args.history,
            args.release,
            args.output,
            release_sha256=args.release_sha,
            plan_sha256=args.plan_sha,
            answers_root=args.answers_root,
            dispatch=args.dispatch,
        )
    else:
        from .formal_endpoint import load_registered_adjudication

        receipt = load_registered_adjudication(
            args.run,
            plan_sha256=args.plan_sha,
            run_sha256=args.run_sha,
            evidence_root=args.evidence_root,
            requirements=_manifest(args, "requirements"),
            reviews=_manifest(args, "reviews"),
        )
    print(json.dumps(receipt, sort_keys=True, allow_nan=False))


if __name__ == "__main__":
    main()
