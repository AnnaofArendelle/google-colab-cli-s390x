#!/usr/bin/env python3
"""Retain license notices for native sources and Rust crates, not home credentials."""
import argparse
import os
from pathlib import Path
import tarfile


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("sources", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    sources = args.sources.resolve()
    cargo = Path(os.environ.get("CARGO_HOME", str(Path.home() / ".cargo"))) / "registry/src"
    with tarfile.open(args.output, "w:gz") as archive:
        count = 0
        for label, root in (("sources", sources), ("rust-crates", cargo)):
            if not root.is_dir():
                continue
            for path in sorted(root.rglob("*")):
                if path.is_symlink() or not path.is_file() or path.stat().st_size > 2 * 1024 * 1024:
                    continue
                if any(word in path.name.lower() for word in ("license", "copying", "notice")):
                    archive.add(path, arcname=str(Path("native-licenses") / label / path.relative_to(root)), recursive=False)
                    count += 1
        if not count:
            raise ValueError("No native license notices found")
    print(f"Retained {count} native source and Rust crate license notices")


if __name__ == "__main__":
    main()
