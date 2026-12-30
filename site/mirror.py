"""Stage the exact reviewed release downloads on Pages after the offline build."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

SITE = Path(__file__).resolve().parent


def mirror(source: Path | None) -> None:
    pinned = json.loads((SITE / "downloads.json").read_text(encoding="utf-8"))
    if not (SITE / "dist/index.html").is_file():
        raise SystemExit("Build the site before staging downloads.")
    for tag, hashes in pinned.items():
        if not re.fullmatch(r"v\d+\.\d+\.\d+", tag) or set(hashes) != {
            "rolloutbench.pyz",
            f"rolloutbench-{tag[1:]}-py3-none-any.whl",
        }:
            raise ValueError("Invalid release manifest")
        destination = SITE / "dist/downloads" / tag
        with TemporaryDirectory() as temp:
            assets = source or Path(temp)
            if source and (source / tag).is_dir():
                assets = source / tag
            if source is None:
                subprocess.run(
                    [
                        "gh",
                        "release",
                        "download",
                        tag,
                        "--repo",
                        "poshithNandyala/RolloutBench",
                        "--dir",
                        str(assets),
                        *[arg for name in hashes for arg in ("--pattern", name)],
                    ],
                    check=True,
                    timeout=120,
                )
            for name, digest in hashes.items():
                data = (assets / name).read_bytes()
                if hashlib.sha256(data).hexdigest() != digest:
                    raise ValueError(f"Release checksum mismatch for {tag}/{name}")
                destination.mkdir(parents=True, exist_ok=True)
                (destination / name).write_bytes(data)
                print(f"Verified {tag}/{name}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--from-dir", type=Path, help="Use local copies of the pinned assets")
    mirror(parser.parse_args().from_dir)
