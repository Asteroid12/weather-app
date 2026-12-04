"""Zip one tier's code deterministically, so the same code always gives the same file name."""
from __future__ import annotations

import hashlib
import io
import zipfile
from pathlib import Path

from .config import TIER_MODULES

FIXED_TIME = (2020, 1, 1, 0, 0, 0)   # no timestamps in the zip, so the hash depends only on content


def tier_files(root: Path, tier: str) -> list[Path]:
    module_file = TIER_MODULES[tier].split(".")[-1] + ".py"
    files = sorted((root / "wx").glob("*.py"))
    files += [root / "tiers" / "__init__.py", root / "tiers" / module_file]
    return files


def build_bundle(root: str | Path, tier: str) -> tuple[bytes, str]:
    """Returns (zip bytes, S3 key like 'data/app-1a2b3c4d5e6f.zip')."""
    root = Path(root)
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for path in tier_files(root, tier):
            info = zipfile.ZipInfo(str(path.relative_to(root)), FIXED_TIME)
            info.compress_type = zipfile.ZIP_DEFLATED
            archive.writestr(info, path.read_bytes())
    data = buffer.getvalue()
    return data, f"{tier}/app-{hashlib.sha256(data).hexdigest()[:12]}.zip"
