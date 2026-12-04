#!/usr/bin/env python3
"""Show, resource type by resource type, that nothing from this project is left in AWS."""
import sys
from pathlib import Path

from deploy.clients import Clients
from deploy.config import Project
from deploy.ops import leftovers

ROOT = Path(__file__).resolve().parent


def main() -> None:
    project = Project.from_file(ROOT / ".env")
    found = leftovers(project, Clients.create(project.region))
    for kind, names in found.items():
        print(f"{'LEFT' if names else 'none':5} {kind}" + (f": {', '.join(names)}" if names else ""))
    print("\nNothing from this project is left." if not any(found.values())
          else "\nSome resources are still present (instances can take a minute to finish terminating).")
    sys.exit(1 if any(found.values()) else 0)


if __name__ == "__main__":
    main()
