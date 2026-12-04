#!/usr/bin/env python3
"""Build the whole stack from .env, wait until it is healthy, and print the URL and a QR code."""
import argparse
import json
import logging
import time
from pathlib import Path

from deploy.clients import Clients
from deploy.config import Project
from deploy.ops import ask_and_store_key, record_start, wait_healthy
from deploy.resources import create_stack, gemini_key_is_set

ROOT = Path(__file__).resolve().parent


def show_qr(url: str) -> None:
    try:
        import qrcode
    except ImportError:
        print("(pip install qrcode to show a QR code)")
        return
    qr = qrcode.QRCode(border=1)
    qr.add_data(url)
    qr.make(fit=True)
    qr.print_ascii(invert=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env", default=str(ROOT / ".env"))
    parser.add_argument("--ask-key", action="store_true", help="prompt for the Gemini key if it is not stored")
    parser.add_argument("--no-wait", action="store_true", help="do not wait for healthy targets")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s", datefmt="%H:%M:%S")

    project = Project.from_file(args.env)
    c = Clients.create(project.region)
    started = time.monotonic()
    record_start(ROOT / "sessions.log", instances_per_tier=project.int("INSTANCES_PER_TIER"))
    out = create_stack(project, c, ROOT)
    if args.ask_key and not out["gemini_key_set"]:
        ask_and_store_key(project, c.ssm)
        out["gemini_key_set"] = gemini_key_is_set(c, project)
    built = time.monotonic() - started
    (ROOT / "final_outputs.json").write_text(json.dumps(out, indent=2) + "\n")

    boot = None
    if not args.no_wait:
        logging.info("== Waiting for healthy targets (instances install Python and start) ==")
        boot = wait_healthy(c, out["target_groups"], project.int("INSTANCES_PER_TIER"))

    print()
    print(f"Resources created in {built:.0f}s" + (f", healthy {boot:.0f}s later" if boot is not None else ""))
    if boot is None and not args.no_wait:
        print("Targets are NOT healthy yet. Check the boot log before sharing the link.")
    print(f"Advisor page:  {out['advisor_url']}")
    if out["sender_status"] != "verified":
        print("SES sender is NOT verified: click the link in the SES_SENDER inbox.")
    if not out["gemini_key_set"]:
        print("Gemini key is still the placeholder: run  python store_gemini_key.py")
    show_qr(out["advisor_url"])


if __name__ == "__main__":
    main()
