#!/usr/bin/env python3
"""Fetch hash-pinned native build inputs; extract without traversing outside work."""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import tarfile
import urllib.request


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination", type=Path)
    args = parser.parse_args()
    root = args.destination.resolve()
    root.mkdir(parents=True, exist_ok=True)
    sources = json.loads(Path(__file__).with_name("native-sources.json").read_text())
    for name, source in sources.items():
        archive = root / source["filename"]
        if not archive.exists():
            with urllib.request.urlopen(source["url"], timeout=120) as response, archive.open("xb") as stream:
                shutil.copyfileobj(response, stream)
        with archive.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        if digest != source["sha256"]:
            raise ValueError(f"Source archive checksum mismatch: {name}")
        if name != "rapidjson":
            destination = root / name
            if destination.exists():
                raise ValueError("Build source already exists; choose a fresh work directory")
            destination.mkdir()
            with tarfile.open(archive) as stream:
                members = stream.getmembers()
                prefixes = {Path(item.name).parts[0] for item in members}
                if len(prefixes) != 1:
                    raise ValueError("Source archive has multiple roots")
                prefix = next(iter(prefixes))
                if prefix in ("", ".", "..", "/") or Path(prefix).name != prefix:
                    raise ValueError("Invalid source archive root")
                stream.extractall(destination, filter="data")
            extracted = destination / prefix
            if extracted.is_symlink() or extracted.resolve().parent != destination.resolve():
                raise ValueError("Unexpected source extraction directory")
            for path in extracted.iterdir():
                target = destination / path.name
                if target.exists() or target.is_symlink() or target.parent.resolve() != destination.resolve():
                    raise ValueError("Source layout conflicts during root normalization")
                path.rename(target)
            if extracted.resolve() != (destination.resolve() / prefix):
                raise ValueError("Unexpected source directory removal target")
            extracted.rmdir()
        print(f"Verified {name} {source['version']}: {digest}", flush=True)


if __name__ == "__main__":
    main()
