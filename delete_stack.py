#!/usr/bin/env python3
"""Remove everything create_stack.py made, then check that nothing is left. Safe to run again."""
import argparse
import logging
import sys
import time
from pathlib import Path

from deploy.clients import Clients
from deploy.config import Project
from deploy.ops import leftovers, record_end
from deploy.resources import delete_stack

ROOT = Path(__file__).resolve().parent


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env", default=str(ROOT / ".env"))
    parser.add_argument("--forget-sender", action="store_true", help="also remove the verified SES sender")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s", datefmt="%H:%M:%S")
    project = Project.from_file(args.env)
    c = Clients.create(project.region)
    started = time.monotonic()
    delete_stack(project, c, forget_sender=args.forget_sender)
    record_end(ROOT / "sessions.log")
    (ROOT / "final_outputs.json").unlink(missing_ok=True)
    print(f"\nDelete finished in {time.monotonic() - started:.0f}s.")
    left = {k: v for k, v in leftovers(project, c).items() if v}
    print("Nothing is left." if not left else f"Still present: {left}")
    sys.exit(1 if left else 0)


if __name__ == "__main__":
    main()
