"""Build a deterministic, dependency-free Python zipapp from the checkout."""

from __future__ import annotations

import argparse
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

ROOT = Path(__file__).resolve().parents[1]
TYPES = {".py", ".typed", ".toml", ".jsonl", ".md", ".woff2", ".txt", ".css", ".html", ".js"}


def build(destination: Path) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    package = ROOT / "rolloutbench"
    sources = [f for f in sorted(package.rglob("*")) if f.is_file() and f.suffix in TYPES]
    with ZipFile(destination, "x") as archive:

        def write(name: str, data: bytes) -> None:
            info = ZipInfo(name)
            info.create_system = 3
            info.external_attr = 0o100644 << 16
            archive.writestr(info, data, compress_type=ZIP_DEFLATED, compresslevel=9)

        write("__main__.py", b"from rolloutbench.cli import main\nraise SystemExit(main())\n")
        write("LICENSE", (ROOT / "LICENSE").read_bytes())
        for source in sources:
            data = source.read_bytes()
            if source.suffix != ".woff2":
                data = data.replace(b"\r\n", b"\n")
            write(source.relative_to(ROOT).as_posix(), data)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, nargs="?", default=Path("dist/rolloutbench.pyz"))
    build(parser.parse_args().output)
