#!/usr/bin/env python3
"""Store the Gemini key in SSM Parameter Store. The key is typed at a hidden prompt."""
import logging
from pathlib import Path

import boto3

from deploy.config import Project
from deploy.ops import ask_and_store_key

ROOT = Path(__file__).resolve().parent

if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    project = Project.from_file(ROOT / ".env")
    ask_and_store_key(project, boto3.client("ssm", region_name=project.region))
