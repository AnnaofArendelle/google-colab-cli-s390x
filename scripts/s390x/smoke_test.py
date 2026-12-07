#!/usr/bin/env python3
"""Offline native-dependency and CLI smoke checks; never allocate a cloud VM."""
from __future__ import annotations

from importlib import metadata
import json
from pathlib import Path
import platform
import subprocess
import sys
import tempfile


def main():
    import numpy as np
    import pandas as pd
    import pyarrow as pa
    import zmq
    import pydantic
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    from jupyter_mimetypes import deserialize_object, serialize_object
    from jupyter_kernel_client import KernelClient
    from colab_cli.auth import PUBLIC_SCOPES
    from importlib import resources

    if platform.machine() != "s390x" or sys.byteorder != "big":
        raise RuntimeError("Native s390x big-endian validation is required")
    checks = []
    values = np.array([1.25, -2.5, 0.0], dtype=np.float64)
    assert values.sum() == -1.25
    table = pa.table({"n": pa.array([1, None, -3], type=pa.int64()), "s": ["Elsa", "安娜", None]})
    sink = pa.BufferOutputStream()
    with pa.ipc.new_stream(sink, table.schema) as writer:
        writer.write_table(table)
    assert pa.ipc.open_stream(sink.getvalue()).read_all().equals(table)
    checks.extend(["numpy_native", "arrow_table", "arrow_ipc_native_roundtrip"])
    frame = pd.DataFrame({"n": [1, 2, 3], "s": ["Elsa", "安娜", ""]})
    for value in (frame, frame["n"]):
        data, info = serialize_object(value)
        restored = deserialize_object(data, info)
        assert restored.equals(value)
    checks.extend(["pandas_dataframe_arrow_roundtrip", "pandas_series_arrow_roundtrip", "jupyter_kernel_client_import"])
    key = AESGCM.generate_key(bit_length=128)
    aes = AESGCM(key)
    ciphertext = aes.encrypt(b"012345678901", b"s390x", b"colab")
    assert aes.decrypt(b"012345678901", ciphertext, b"colab") == b"s390x"
    checks.append("cryptography_aesgcm")
    with zmq.Context() as context:
        with context.socket(zmq.PAIR) as left, context.socket(zmq.PAIR) as right:
            left.bind("inproc://colab-s390x-smoke")
            right.connect("inproc://colab-s390x-smoke")
            right.send(b"s390x")
            assert left.recv() == b"s390x"
    checks.append("pyzmq_inproc")
    pydantic.TypeAdapter(dict[str, int]).validate_python({"s390x": 1})
    checks.append("pydantic_native")
    assert "https://www.googleapis.com/auth/colaboratory" in PUBLIC_SCOPES
    assert resources.files("colab_cli").joinpath("oauth_config.json").is_file()
    checks.append("bundled_oauth_configuration")
    cli = Path(sys.executable).with_name("colab")
    with tempfile.TemporaryDirectory(prefix="colab-startup-smoke-") as temporary:
        for command in (("version",), ("--help",), ("sessions", "--help"), ("exec", "--help"), ("run", "--help"), ("upload", "--help"), ("download", "--help")):
            result = subprocess.run([str(cli), *command], cwd=temporary, check=True, text=True, capture_output=True, timeout=30)
            if not (result.stdout + result.stderr).strip():
                raise RuntimeError("CLI command produced no help/version output")
    checks.append("cli_version_and_command_help")
    packages = sorted(({"name": item.metadata["Name"], "version": item.version} for item in metadata.distributions()), key=lambda item: item["name"].lower())
    print(json.dumps({"cli_version": metadata.version("google-colab-cli"), "architecture": platform.machine(), "byteorder": sys.byteorder, "python": platform.python_version(), "checks": checks, "installed_packages": packages, "live_colab_validation": "not_run_requires_user_auth", "pyarrow_version": pa.__version__, "numpy_version": np.__version__, "pandas_version": pd.__version__}, indent=2))


if __name__ == "__main__":
    main()
