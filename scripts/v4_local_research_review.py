"""Prepare and review local mathematical proposals from the command line."""

import argparse
from pathlib import Path
import subprocess

from n_crash.research_review import approve, digest, prepare, read_json, review, verify, write_new


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="action", required=True)
    for key in ("prepare", "review", "approve", "verify"):
        action = actions.add_parser(key)
        action.add_argument("source", type=Path)
        if key != "verify":
            action.add_argument("output", type=Path)
        if key in ("review", "approve"):
            action.add_argument("--digest", required=True)
            action.add_argument("--name", required=True)
        if key == "review":
            action.add_argument("--verdict", choices=("recommend_approval", "changes_required"), required=True)
            action.add_argument("--findings", type=Path, required=True)
    args = parser.parse_args()
    try:
        artifact = read_json(args.source)
        if args.action == "verify":
            verify(artifact)
            print(artifact["status"])
            return
        if args.action == "prepare":
            result = prepare(artifact)
        elif args.action == "review":
            with args.findings.open(encoding="utf-8") as stream:
                findings = stream.read(4001)
            result = review(artifact, args.digest, args.name, args.verdict, findings)
        else:
            result = approve(artifact, args.digest, args.name)
        write_new(args.output, result)
    except (ValueError, KeyError, TypeError, OSError, subprocess.SubprocessError) as error:
        parser.exit(2, f"{error}\n")


if __name__ == "__main__":
    main()
