#!/usr/bin/env python3
"""Exercise Arrow IPC across little-endian CI hosts and native s390x."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import platform
import sys


def expected_table():
    import pyarrow as pa
    return pa.table({"integer": pa.array([1, -2, None, 2147483648], type=pa.int64()), "float": pa.array([1.25, -2.5, None, 0.0], type=pa.float64()), "text": ["Elsa", "安娜", None, ""], "boolean": [True, False, None, True], "binary": [b"\x00\xff", b"abc", None, b""], "list": pa.array([[1, 2], [], None, [-3]], type=pa.list_(pa.int32())), "timestamp": pa.array([0, 1000000, None, -1000000], type=pa.timestamp("us", tz="UTC"))})


def write_table(path, table):
    import pyarrow as pa
    with pa.OSFile(str(path), "wb") as stream:
        with pa.ipc.new_stream(stream, table.schema) as writer:
            writer.write_table(table)


def read_table(path):
    import pyarrow as pa
    with pa.memory_map(str(path), "r") as stream:
        with pa.ipc.open_stream(stream) as reader:
            return reader.read_all()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument("--write", type=Path)
    modes.add_argument("--check", type=Path)
    modes.add_argument("--check-response", type=Path)
    parser.add_argument("--report", type=Path)
    args = parser.parse_args()
    if args.report and not args.check_response:
        parser.error("--report is only valid with --check-response")
    if args.write:
        if sys.byteorder != "little":
            parser.error("The external fixture must originate from a little-endian host")
        folder = args.write
        folder.mkdir(parents=True, exist_ok=True)
        write_table(folder / "fixture.arrow", expected_table())
        (folder / "fixture.json").write_text(json.dumps({"byteorder": sys.byteorder, "schema": str(expected_table().schema)}))
        print("Little-endian IPC fixture written")
    elif args.check:
        folder = args.check
        if json.loads((folder / "fixture.json").read_text())["byteorder"] != "little":
            raise ValueError("Fixture is not from a little-endian peer")
        actual = read_table(folder / "fixture.arrow")
        if not actual.equals(expected_table()):
            raise ValueError("Cross-endian IPC input differs from expected values")
        write_table(folder / "response.arrow", actual)
        (folder / "response.json").write_text(json.dumps({"byteorder": sys.byteorder}))
        print(f"IPC input checked; response written on {sys.byteorder}-endian host")
    else:
        folder = args.check_response
        if json.loads((folder / "response.json").read_text())["byteorder"] != "big":
            raise ValueError("Response was not produced by a big-endian s390x host")
        if sys.byteorder != "little":
            parser.error("The independent response check must run on a little-endian host")
        if not read_table(folder / "response.arrow").equals(expected_table()):
            raise ValueError("Cross-endian IPC response differs from expected values")
        if args.report:
            args.report.parent.mkdir(parents=True, exist_ok=True)
            args.report.write_text(json.dumps({"status": "passed", "writer_byteorder": "big", "reader_byteorder": sys.byteorder, "reader_architecture": platform.machine(), "fixture_sha256": hashlib.sha256((folder / "fixture.arrow").read_bytes()).hexdigest(), "response_sha256": hashlib.sha256((folder / "response.arrow").read_bytes()).hexdigest()}, indent=2) + "\n")
        print("Big-endian response successfully read on little-endian host")


if __name__ == "__main__":
    main()
