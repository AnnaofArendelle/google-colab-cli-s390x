#!/usr/bin/env python3
"""Build a complete, hash-locked, offline-tested Colab CLI s390x distribution."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
from email.parser import Parser
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import venv
import urllib.request
import zipfile

ROOT = Path(__file__).resolve().parents[2]


def run(*command, **kwargs):
    print("+", " ".join(map(str, command)), file=sys.stderr, flush=True)
    try:
        return subprocess.run(list(map(str, command)), check=True, **kwargs)
    except subprocess.CalledProcessError as error:
        if isinstance(error.stdout, str):
            print(error.stdout, file=sys.stderr, flush=True)
        if isinstance(error.stderr, str):
            print(error.stderr, file=sys.stderr, flush=True)
        raise


def sha256(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def validate_commit(value):
    if not re.fullmatch(r"[a-f0-9]{40}", value):
        raise ValueError("An immutable full lowercase upstream commit SHA is required")
    return value


def validate_source(source, commit):
    validate_commit(commit)
    source = Path(source).resolve()
    head = run("git", "-c", "core.hooksPath=/dev/null", "rev-parse", "HEAD", cwd=source, capture_output=True, text=True).stdout.strip()
    if head != commit:
        raise ValueError("Build source HEAD differs from the declared upstream commit")
    status = run("git", "-c", "core.hooksPath=/dev/null", "status", "--porcelain", "--untracked-files=normal", cwd=source, capture_output=True, text=True).stdout
    if status:
        raise ValueError("Build source must be a clean immutable official checkout")


def validate_source_archive(archive, source, commit):
    tree = subprocess.check_output(["git", "ls-tree", "-r", "-z", commit], cwd=source)
    expected = {}
    for entry in tree.split(b"\0"):
        if entry:
            record, name = entry.split(b"\t", 1)
            mode, kind, digest = record.decode().split()
            if kind != "blob":
                raise ValueError("Submodules require an explicit source packaging policy")
            expected[name.decode()] = (mode, digest)
    actual = set()
    root = f"google-colab-cli-{commit}/"
    with tarfile.open(archive) as stream:
        for member in stream:
            if member.isdir():
                continue
            if not member.name.startswith(root):
                raise ValueError("Unexpected official source archive root")
            relative = member.name[len(root):]
            if relative not in expected or relative in actual:
                raise ValueError("Source archive file set differs from official Git tree")
            mode, digest = expected[relative]
            if mode == "120000" and member.issym():
                data = member.linkname.encode()
            elif mode != "120000" and member.isfile():
                data = stream.extractfile(member).read()
            else:
                raise ValueError("Source archive file kind differs from Git tree")
            if hashlib.sha1(f"blob {len(data)}\0".encode() + data).hexdigest() != digest:
                raise ValueError("Source archive content differs from official Git blob")
            actual.add(relative)
    if actual != set(expected):
        raise ValueError("Official source archive is incomplete")


def clean_environment(home, original=None):
    allowed = {"PATH", "LANG", "LC_ALL", "TZ", "SSL_CERT_FILE", "SSL_CERT_DIR", "HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY", "http_proxy", "https_proxy", "no_proxy", "PIP_INDEX_URL", "PIP_EXTRA_INDEX_URL", "PIP_CERT", "PIP_TRUSTED_HOST"}
    env = {key: value for key, value in (os.environ if original is None else original).items() if key in allowed}
    env.update(HOME=str(home), PYTHONNOUSERSITE="1", PYTHON_KEYRING_BACKEND="keyring.backends.null.Keyring", PIP_DISABLE_PIP_VERSION_CHECK="1", PIP_CONFIG_FILE=os.devnull, OMP_NUM_THREADS="1", OPENBLAS_NUM_THREADS="1", SOURCE_DATE_EPOCH="0")
    return env


def wheel_lock(folder):
    inventory = []
    seen = set()
    for path in sorted(Path(folder).glob("*.whl")):
        tags = path.stem.rsplit("-", 3)
        if len(tags) != 4:
            raise ValueError("Malformed wheel filename: " + path.name)
        _, python, abi, arch = tags
        if arch != "any" and not all(tag.endswith("_s390x") for tag in arch.split(".")):
            raise ValueError("Foreign architecture wheel: " + path.name)
        with zipfile.ZipFile(path) as archive:
            candidates = [name for name in archive.namelist() if len(Path(name).parts) == 2 and name.endswith(".dist-info/METADATA")]
            if len(candidates) != 1:
                raise ValueError("Wheel must have exactly one distribution metadata file")
            metadata = Parser().parsestr(archive.read(candidates[0]).decode("utf-8"))
        name, version = metadata["Name"], metadata["Version"]
        if not name or not version or not re.fullmatch(r"[A-Za-z0-9_.-]+", name) or not re.fullmatch(r"[A-Za-z0-9_.+!-]+", version):
            raise ValueError("Invalid package metadata")
        canonical = re.sub(r"[-_.]+", "-", name).lower()
        if canonical in seen:
            raise ValueError("Duplicate distribution: " + name)
        seen.add(canonical)
        inventory.append({"name": name, "version": version, "filename": path.name, "sha256": sha256(path), "bytes": path.stat().st_size, "python_tag": python, "abi_tag": abi, "platform_tag": arch})
    if not inventory:
        raise ValueError("No wheels found")
    lock = "".join(f"{item['name']}=={item['version']} --hash=sha256:{item['sha256']}\n" for item in inventory)
    return lock, inventory


def verify_wheels(folder, manifest):
    expected = json.loads(Path(manifest).read_text())
    folder = Path(folder)
    expected_names = {item["filename"] for item in expected}
    if expected_names != {path.name for path in folder.glob("*.whl")}:
        raise ValueError("Wheel set differs from its inventory")
    for item in expected:
        if Path(item["filename"]).name != item["filename"] or sha256(folder / item["filename"]) != item["sha256"]:
            raise ValueError("Cached wheel checksum mismatch")
    _, actual = wheel_lock(folder)
    if expected != actual:
        raise ValueError("Wheel inventory mismatch; refuse modified cached dependencies")


def collect_licenses(wheels, destination):
    destination.mkdir(parents=True)
    for wheel in sorted(wheels.glob("*.whl")):
        target = destination / wheel.stem
        target.mkdir()
        with zipfile.ZipFile(wheel) as archive:
            for name in archive.namelist():
                path = Path(name)
                if path.is_absolute() or ".." in path.parts or name.endswith("/"):
                    continue
                if any(word in path.name.lower() for word in ("license", "copying", "notice")) or path.name == "METADATA":
                    output = target / path
                    output.parent.mkdir(parents=True, exist_ok=True)
                    output.write_bytes(archive.read(name))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--commit", required=True)
    parser.add_argument("--native-wheels", type=Path)
    parser.add_argument("--fixture", type=Path)
    args = parser.parse_args()
    validate_commit(args.commit)
    if platform.machine() != "s390x" or sys.version_info[:2] != (3, 12):
        parser.error("Build and offline validation require Linux s390x CPython 3.12")
    source, output = args.source.resolve(), args.output.resolve()
    validate_source(source, args.commit)
    output.mkdir(parents=True, exist_ok=True)
    source_archive = output / f"google-colab-cli-upstream-{args.commit}.tar.gz"
    if not source_archive.exists():
        url = f"https://codeload.github.com/googlecolab/google-colab-cli/tar.gz/{args.commit}"
        with urllib.request.urlopen(url, timeout=120) as response, source_archive.open("xb") as stream:
            shutil.copyfileobj(response, stream)
    validate_source_archive(source_archive, source, args.commit)
    if any(output.glob("*.whl")) or (output / "manifest.json").exists():
        parser.error("Output already contains a build; use a fresh output directory")
    with tempfile.TemporaryDirectory(prefix="colab-s390x-bundle-") as temporary:
        work = Path(temporary)
        home = work / "home"
        home.mkdir()
        env = clean_environment(home)
        builder = work / "builder"
        venv.create(builder, with_pip=True)
        python = builder / "bin/python"
        run(python, "-m", "pip", "install", "build", "hatchling", "hatch-vcs", env=env)
        buildenv = dict(env)
        run(python, "-m", "build", "--wheel", "--no-isolation", "--outdir", output, source, env=buildenv)
        cli_wheels = list(output.glob("google_colab_cli-*.whl"))
        if len(cli_wheels) != 1:
            raise RuntimeError("Expected exactly one upstream CLI wheel")
        bundle = work / "google-colab-cli-s390x"
        wheels = bundle / "wheels"
        wheels.mkdir(parents=True)
        native = args.native_wheels.resolve() if args.native_wheels else None
        if native:
            verify_wheels(native, native / "wheel-inventory.json")
        download = [python, "-m", "pip", "download", "--only-binary=:all:", "--dest", wheels, "--constraint", ROOT / "scripts/s390x/constraints.txt"]
        if native:
            download += ["--find-links", native]
        reuse = os.environ.get("REUSE_WHEELHOUSE_DIR")
        if reuse:
            reuse_path = Path(reuse).resolve()
            verify_wheels(reuse_path / "wheels", reuse_path / "wheel-inventory.json")
            download += ["--find-links", reuse_path / "wheels"]
        download += [cli_wheels[0], "numpy", "pandas", "ipython"]
        run(*download, env=env)
        lock, inventory = wheel_lock(wheels)
        (bundle / "requirements.lock").write_text(lock)
        (bundle / "wheel-inventory.json").write_text(json.dumps(inventory, indent=2) + "\n")
        runtime = work / "offline-runtime"
        venv.create(runtime, with_pip=True)
        runtime_python = runtime / "bin/python"
        run(runtime_python, "-m", "pip", "install", "--no-index", "--find-links", wheels, "--require-hashes", "-r", bundle / "requirements.lock", env=env)
        run(runtime_python, "-m", "pip", "check", env=env)
        report_run = run(runtime_python, ROOT / "scripts/s390x/smoke_test.py", env=env, cwd=work, capture_output=True, text=True)
        print(report_run.stderr, file=sys.stderr)
        report = json.loads(report_run.stdout)
        run(runtime_python, "-m", "pip", "install", "pytest>=9.0.2", "pytest-mock>=3.15.1", env=env)
        tests = run(runtime_python, ROOT / "scripts/s390x/run_upstream_tests.py", source / "tests", env=env, cwd=source, capture_output=True, text=True)
        (output / "upstream-tests.txt").write_text(tests.stdout + tests.stderr)
        report["upstream_unit_tests"] = tests.stdout.strip().splitlines()[-1]
        report["upstream_test_environment_adapter"] = "Headless fixture normalizes SecretService priority only while the upstream timeout test constructs a MagicMock spec; upstream sources remain unchanged."
        if args.fixture:
            run(runtime_python, ROOT / "scripts/s390x/ipc_fixture.py", "--check", args.fixture.resolve(), env=env)
            report["cross_endian_ipc"] = "s390x_read_and_response_written"
        else:
            report["cross_endian_ipc"] = "not_run_no_external_fixture"
        (bundle / "validation.json").write_text(json.dumps(report, indent=2) + "\n")
        license_dir = bundle / "licenses"
        collect_licenses(wheels, license_dir)
        if native and (native / "native-licenses.tar.gz").is_file():
            with tarfile.open(native / "native-licenses.tar.gz") as notices:
                for member in notices.getmembers():
                    if member.name.split("/", 1)[0] != "native-licenses" or not (member.isfile() or member.isdir()):
                        raise ValueError("Invalid native license archive")
                notices.extractall(license_dir, filter="data")
        shutil.copy2(source / "LICENSE", bundle / "LICENSE")
        (bundle / "INSTALL.md").write_text("# Offline Colab CLI installation\n\nTarget: Ubuntu 24.04 Linux s390x, CPython 3.12, glibc. Python itself is not included.\n\n```sh\npython3.12 -m venv .venv\n.venv/bin/python -m pip install --no-index --find-links wheels --require-hashes -r requirements.lock\n.venv/bin/python -m pip check\n.venv/bin/colab version\n```\n\nAuthenticate interactively with your own Google account; credentials are never included. No live Colab runtime was allocated or tested by this build. See validation.json and manifest.json.\n")
        manifest = {"source_archive_sha256": sha256(source_archive), "source_archive_matches_git_tree": True, "upstream_repository": "https://github.com/googlecolab/google-colab-cli", "upstream_commit": args.commit, "upstream_version": report["cli_version"], "recipe_hash": os.environ.get("RECIPE_HASH", "local-unpublished"), "builder_repository_commit": os.environ.get("BUILD_REPOSITORY_SHA"), "workflow_run": os.environ.get("BUILD_RUN_URL"), "architecture": platform.machine(), "python": platform.python_version(), "platform": platform.platform(), "libc": platform.libc_ver(), "execution": os.environ.get("BUILD_EXECUTION", "native"), "built_at": datetime.now(timezone.utc).isoformat(), "source_modified": False, "live_colab_validation": "not_run_requires_user_auth", "validation": report, "wheels": inventory}
        native_manifest = native / "native-manifest.json" if native else None
        if native_manifest and native_manifest.is_file():
            manifest["native_build"] = json.loads(native_manifest.read_text())
        (bundle / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
        (output / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
        shutil.copy2(bundle / "requirements.lock", output / "requirements.lock")
        for path in (bundle / "INSTALL.md", bundle / "validation.json", bundle / "wheel-inventory.json"):
            shutil.copy2(path, output / path.name)
        with tarfile.open(output / "licenses.tar.gz", "w:gz") as archive:
            archive.add(license_dir, arcname="licenses")
        with tarfile.open(output / "google-colab-cli-s390x-cp312-wheelhouse.tar.gz", "w:gz") as archive:
            archive.add(bundle, arcname=bundle.name)
        notes = f"# Colab CLI {report['cli_version']} · Linux s390x\n\nUnofficial upstream snapshot `{args.commit}`.\n\nComplete CPython 3.12 wheelhouse, clean hash-locked offline installation, dependency checks, native library operations and CLI startup tested.\n\nLive Google account access and cloud execution: **not tested; user authorization required**.\n\nRecipe: `{manifest['recipe_hash']}`. See manifest.json, validation.json, INSTALL.md and SHA256SUMS.\n"
        (output / "BUILD-INFO.md").write_text(notes)
        sums = "".join(f"{sha256(path)}  {path.name}\n" for path in sorted(output.iterdir()) if path.is_file() and path.name != "SHA256SUMS")
        (output / "SHA256SUMS").write_text(sums)
        print(json.dumps({"status": "offline_build_validated", "manifest": str(output / "manifest.json")}))


if __name__ == "__main__":
    main()
