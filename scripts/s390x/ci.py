#!/usr/bin/env python3
"""Trusted orchestration; never run fetched automation with publishing credentials."""
import io
from email.parser import Parser
import zipfile
import argparse
import base64
import hashlib
import json
import os
import re
import shutil
import subprocess
import tarfile
import urllib.error
import urllib.request
from pathlib import Path, PurePosixPath

UPSTREAM = "googlecolab/google-colab-cli"
SHA_RE = re.compile(r"[0-9a-f]{40}")
HASH_RE = re.compile(r"[0-9a-f]{64}")
RECIPE_PATHS = ("scripts/s390x", "tests/s390x", ".github/workflows")
NATIVE_RECIPE_FILES = ('build_native.sh', 'native_cache.py', 'native-sources.json', 'getconf_adapter.py', 'fetch_native.py', 'collect_native_licenses.py')


def native_recipe_hash(root):
    root = Path(root) / 'scripts/s390x'
    digest = hashlib.sha256(b'ubuntu24.04-cp312-linux-s390x-native-v1\0')
    for name in NATIVE_RECIPE_FILES:
        path = root / name
        if path.is_symlink() or not path.is_file():
            raise ValueError('Missing regular native recipe input: ' + name)
        data = path.read_bytes()
        digest.update(name.encode() + b'\0' + len(data).to_bytes(8, 'big') + data)
    return digest.hexdigest()


def seal_native(directory, root):
    manifest_path = Path(directory) / 'native-manifest.json'
    manifest = json.loads(manifest_path.read_text())
    manifest['native_recipe_hash'] = native_recipe_hash(root)
    manifest_path.write_text(json.dumps(manifest, indent=2) + '\n')
    seal_cache(directory)


def verify_native(directory, identity):
    checked(identity, HASH_RE, 'native recipe identity')
    directory = Path(directory)
    verify_cache(directory)
    manifest = json.loads((directory / 'native-manifest.json').read_text())
    if manifest.get('native_recipe_hash') != identity or manifest.get('architecture') != 's390x' or manifest.get('complete') is not True or not re.fullmatch(r'3\.12(?:\.\d+)?', str(manifest.get('python', ''))):
        raise ValueError('Native bootstrap recipe/platform/completeness mismatch')
    inventory = json.loads((directory / 'wheel-inventory.json').read_text())
    names = [re.sub(r'[-_.]+', '-', item['name']).lower() for item in inventory]
    if len(names) != 5 or set(names) != {'numpy', 'pandas', 'cryptography', 'pyzmq', 'pyarrow'}:
        raise ValueError('Native bootstrap must contain exactly the five complete native components')
    if {item['filename'] for item in inventory} != {p.name for p in directory.glob('*.whl')}:
        raise ValueError('Native bootstrap wheel inventory mismatch')
    for item in inventory:
        validate_wheel((directory / item['filename']).read_bytes(), item)


def restore_native(directory, identity):
    checked(identity, HASH_RE, 'native recipe identity')
    repository = os.environ['GITHUB_REPOSITORY']
    if repository != 'AnnaofArendelle/google-colab-cli-s390x':
        raise ValueError('Native bootstrap is restricted to this repository')
    tag = 'native-cp312-linux-s390x-' + identity
    release = api(f'repos/{repository}/releases/tags/{tag}', missing_ok=True)
    if release is None or release.get('draft', True):
        print('No published native bootstrap; native build required')
        return False
    assets = [asset for asset in release.get('assets', []) if asset['name'] == 'native-wheels.tar.gz']
    if len(assets) != 1 or not re.fullmatch(r'sha256:[a-f0-9]{64}', assets[0].get('digest', '')):
        raise ValueError('Native bootstrap must have a GitHub-recorded SHA256 digest')
    import tempfile
    with tempfile.TemporaryDirectory(prefix='native-bootstrap-') as temporary:
        archive = Path(temporary) / 'native-wheels.tar.gz'
        subprocess.run(['gh', 'release', 'download', tag, '--repo', repository, '--pattern', archive.name, '--dir', temporary], check=True)
        if file_hash(archive) != assets[0]['digest'].split(':')[1]:
            raise ValueError('Native release asset digest mismatch')
        payload = archive_files(archive)
        if any(not name.startswith('native-wheels/') or len(PurePosixPath(name).parts) != 2 for name in payload):
            raise ValueError('Unexpected native bootstrap archive layout')
        directory = Path(directory)
        directory.mkdir(parents=True, exist_ok=False)
        for name, data in payload.items():
            (directory / PurePosixPath(name).name).write_bytes(data)
        verify_native(directory, identity)
    print('Verified native bootstrap from same-repository release:', tag)
    return True


def checked(value, pattern, description):
    if not pattern.fullmatch(value):
        raise ValueError(f"Invalid {description}: {value!r}")
    return value


def release_tag(sha, recipe):
    return f"s390x-{checked(sha, SHA_RE, 'upstream SHA')}-{checked(recipe, HASH_RE, 'recipe hash')}"


def recipe_hash(root):
    digest = hashlib.sha256()
    root = Path(root)
    paths = []
    for directory in RECIPE_PATHS:
        paths.extend(p for p in (root / directory).rglob("*") if p.is_file() and "__pycache__" not in p.parts and p.suffix != ".pyc")
    for path in sorted(paths):
        if path.is_symlink():
            raise ValueError(f"Recipe may not contain symbolic links: {path}")
        data = path.read_bytes()
        name = path.relative_to(root).as_posix().encode()
        digest.update(len(name).to_bytes(8, "big") + name + len(data).to_bytes(8, "big") + data)
    if not paths:
        raise ValueError("Empty recipe")
    return digest.hexdigest()


def extract_ipc_exchange(archive, destination, expected):
    checked(expected, HASH_RE, 'IPC archive checksum')
    if file_hash(archive) != expected:
        raise ValueError('IPC exchange checksum mismatch')
    payload = archive_files(archive)
    required = {'fixture.arrow', 'fixture.json', 'response.arrow', 'response.json'}
    if set(payload) != required or sum(map(len, payload.values())) > 16 * 1024 * 1024:
        raise ValueError('IPC exchange must contain only the four small test payloads')
    destination = Path(destination)
    destination.mkdir(parents=True, exist_ok=False)
    for name, data in payload.items():
        (destination / name).write_bytes(data)


def required_assets(sha):
    checked(sha, SHA_RE, "upstream SHA")
    return {"manifest.json", "SHA256SUMS", "BUILD-INFO.md", "requirements.lock", "licenses.tar.gz", f"google-colab-cli-upstream-{sha}.tar.gz", "google-colab-cli-s390x-cp312-wheelhouse.tar.gz"}


def release_complete(release, sha):
    if not release or release.get("draft", True) or not release.get("prerelease", False):
        return False
    names = {asset["name"] for asset in release.get("assets", [])}
    return required_assets(sha) <= names and any(re.fullmatch(r"google_colab_cli-.+-py3-none-any\.whl", n) for n in names)


def api(path, missing_ok=False):
    headers = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}
    if os.environ.get("GH_TOKEN"):
        headers["Authorization"] = f"Bearer {os.environ['GH_TOKEN']}"
    request = urllib.request.Request(f"https://api.github.com/{path}", headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            return json.load(response)
    except urllib.error.HTTPError as error:
        if missing_ok and error.code == 404:
            return None
        raise


def resolve(root):
    sha = checked(api(f"repos/{UPSTREAM}/commits/main")["sha"], SHA_RE, "upstream SHA")
    recipe = recipe_hash(root)
    tag = release_tag(sha, recipe)
    release = api(f"repos/{os.environ['GITHUB_REPOSITORY']}/releases/tags/{tag}", missing_ok=True)
    outputs = {"sha": sha, "recipe": recipe, "native_recipe": native_recipe_hash(root), "tag": tag, "build": str(not release_complete(release, sha)).lower()}
    with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as stream:
        for key, value in outputs.items():
            stream.write(f"{key}={value}\n")
    print(json.dumps(outputs, indent=2))


def extract_source(archive, source, sha):
    checked(sha, SHA_RE, "upstream SHA")
    source = Path(source)
    if source.exists():
        raise ValueError("Source destination already exists")
    root = f"google-colab-cli-{sha}"
    with tarfile.open(archive) as stream:
        members = stream.getmembers()
        if not members:
            raise ValueError("Empty source archive")
        for member in members:
            path = PurePosixPath(member.name)
            if path.is_absolute() or ".." in path.parts or not path.parts or path.parts[0] != root:
                raise ValueError("Unsafe archive path")
            if not member.isfile() and not member.isdir():
                raise ValueError("Source archive contains non-regular entry")
        source.mkdir(parents=True)
        for member in members:
            relative = PurePosixPath(member.name).relative_to(root)
            if not relative.parts:
                continue
            target = source.joinpath(*relative.parts)
            if member.isdir():
                target.mkdir(parents=True, exist_ok=True)
            else:
                target.parent.mkdir(parents=True, exist_ok=True)
                if target.exists():
                    raise ValueError("Duplicate archive entry")
                with stream.extractfile(member) as src, target.open("xb") as dst:
                    shutil.copyfileobj(src, dst)
                target.chmod(member.mode & 0o777)


def fetch_source(sha, source, output):
    checked(sha, SHA_RE, "upstream SHA")
    output.mkdir(parents=True, exist_ok=True)
    archive = output / f"google-colab-cli-upstream-{sha}.tar.gz"
    with urllib.request.urlopen(f"https://codeload.github.com/{UPSTREAM}/tar.gz/{sha}", timeout=120) as response, archive.open("xb") as stream:
        shutil.copyfileobj(response, stream)
    if source.exists():
        raise ValueError("Source destination already exists")
    source.mkdir(parents=True)
    git(source, "init", "--quiet")
    git(source, "remote", "add", "origin", f"https://github.com/{UPSTREAM}.git")
    git(source, "fetch", "--filter=blob:none", "--no-tags", "origin", sha)
    git(source, "fetch", "origin", "refs/tags/*:refs/tags/*")
    git(source, "checkout", "--detach", sha)
    if git(source, "rev-parse", "HEAD").stdout.strip() != sha:
        raise ValueError("Source checkout differs from resolved official SHA")
    print(f"Fetched official {sha} with its own tags and history for hatch-vcs")


def file_hash(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def verify_cache(directory):
    names = verify_checksums(directory)
    if "wheel-inventory.json" not in names or not any(n.endswith(".whl") for n in names):
        raise ValueError("Native cache requires wheels and their inventory")
    if any(not name.endswith(".whl") and name not in {"wheel-inventory.json", "native-manifest.json", "native-licenses.tar.gz"} for name in names):
        raise ValueError("Native cache may contain only verified wheels and inventory")


def seal_cache(directory):
    directory = Path(directory)
    paths = sorted(p for p in directory.iterdir() if p.name != "SHA256SUMS")
    names = {p.name for p in paths}
    if "wheel-inventory.json" not in names or not any(n.endswith(".whl") for n in names):
        raise ValueError("Native cache requires wheels and their inventory")
    if any(p.is_symlink() or not p.is_file() or (p.suffix != ".whl" and p.name not in {"wheel-inventory.json", "native-manifest.json", "native-licenses.tar.gz"}) for p in paths):
        raise ValueError("Native cache may contain only regular wheel and inventory files")
    (directory / "SHA256SUMS").write_text("".join(f"{file_hash(p)}  {p.name}\n" for p in paths))
    verify_cache(directory)


def verify_checksums(directory, expected=None):
    directory = Path(directory)
    sums = directory / "SHA256SUMS"
    if sums.is_symlink() or not sums.is_file():
        raise ValueError("Checksum index must be a regular file")
    if expected is not None:
        checked(expected, HASH_RE, "checksum index SHA256")
        if file_hash(sums) != expected:
            raise ValueError("Checksum index does not match trusted digest")
    seen = set()
    for line in sums.read_text().splitlines():
        match = re.fullmatch(r"([0-9a-f]{64})  ([^\r\n]+)", line)
        if not match:
            raise ValueError("Malformed checksum entry")
        digest, name = match.groups()
        if name in seen or PurePosixPath(name).name != name or "\\" in name or name in (".", "..", "SHA256SUMS"):
            raise ValueError("Unsafe or duplicate checksum path")
        path = directory / name
        if path.is_symlink() or not path.is_file() or file_hash(path) != digest:
            raise ValueError(f"Checksum mismatch: {name}")
        seen.add(name)
    actual = {p.name for p in directory.iterdir()}
    if not seen or actual != seen | {"SHA256SUMS"}:
        raise ValueError("Checksum index must cover every asset exactly once")
    return seen


REQUIRED_CHECKS = frozenset(('numpy_native', 'arrow_table', 'arrow_ipc_native_roundtrip', 'pandas_dataframe_arrow_roundtrip', 'pandas_series_arrow_roundtrip', 'jupyter_kernel_client_import', 'cryptography_aesgcm', 'pyzmq_inproc', 'pydantic_native', 'bundled_oauth_configuration', 'cli_version_and_command_help'))


def seal_output(directory):
    directory = Path(directory)
    paths = sorted(directory.iterdir())
    if any(p.is_symlink() or not p.is_file() for p in paths):
        raise ValueError('Release output may contain only regular files')
    assets = [p for p in paths if p.name != 'SHA256SUMS']
    if not assets:
        raise ValueError('Cannot seal empty output')
    (directory / 'SHA256SUMS').write_text(''.join(f'{file_hash(p)}  {p.name}\n' for p in assets))
    verify_checksums(directory)


def require_validation(manifest):
    report = manifest.get('validation')
    if not isinstance(report, dict):
        raise ValueError('Missing offline validation report')
    for record in (manifest, report):
        if record.get('architecture') != 's390x' or not re.fullmatch(r'3\.12(?:\.\d+)?', str(record.get('python', ''))):
            raise ValueError('Release requires s390x CPython 3.12 validation')
        if record.get('live_colab_validation') != 'not_run_requires_user_auth':
            raise ValueError('Must disclose unperformed live Colab validation')
    if report.get('byteorder') != 'big' or not REQUIRED_CHECKS <= set(report.get('checks', [])):
        raise ValueError('Incomplete native big-endian validation')
    summary = report.get('upstream_unit_tests', '')
    if not isinstance(summary, str) or not re.search(r'\b[1-9]\d* passed\b', summary) or re.search(r'\b(?:failed|errors?|failure)\b', summary, re.I):
        raise ValueError('Upstream tests did not report a clean pass')
    if report.get('cross_endian_ipc') != 's390x_read_and_response_written':
        raise ValueError('Missing cross-endian IPC validation')
    return report


def archive_files(path):
    try:
        with tarfile.open(path, 'r:gz') as archive:
            result = {}
            for member in archive:
                name = PurePosixPath(member.name)
                if name.is_absolute() or '..' in name.parts or not name.parts or member.issym() or member.islnk():
                    raise ValueError('Unsafe release archive member')
                if member.isdir():
                    continue
                if not member.isfile() or member.name in result:
                    raise ValueError('Nonregular or duplicate release archive member')
                result[member.name] = archive.extractfile(member).read()
            if not result:
                raise ValueError('Empty release archive')
            return result
    except (tarfile.TarError, EOFError, OSError) as error:
        raise ValueError('Invalid release archive') from error


def validate_wheel(data, item):
    name = item.get('filename', '')
    if PurePosixPath(name).name != name or not name.endswith('.whl'):
        raise ValueError('Invalid wheel filename')
    tags = name[:-4].rsplit('-', 3)
    if len(tags) != 4:
        raise ValueError('Invalid wheel tags')
    _, python, abi, arch = tags
    if arch != 'any' and not all(tag.endswith('_s390x') for tag in arch.split('.')):
        raise ValueError('Foreign wheel architecture')
    if any(item.get(key) != value for key, value in [('python_tag', python), ('abi_tag', abi), ('platform_tag', arch)]):
        raise ValueError('Wheel tags differ from inventory')
    if len(data) != item.get('bytes') or hashlib.sha256(data).hexdigest() != item.get('sha256'):
        raise ValueError('Wheel payload differs from inventory')
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as wheel:
            members = wheel.namelist()
            if len(members) != len(set(members)) or wheel.testzip() is not None:
                raise ValueError('Invalid wheel ZIP entries')
            if any(PurePosixPath(n).is_absolute() or '..' in PurePosixPath(n).parts for n in members):
                raise ValueError('Unsafe wheel ZIP path')
            metadata_names = [n for n in members if n.endswith('.dist-info/METADATA') and len(PurePosixPath(n).parts) == 2]
            if len(metadata_names) != 1:
                raise ValueError('Invalid wheel metadata layout')
            prefix = metadata_names[0].removesuffix('METADATA')
            metadata = Parser().parsestr(wheel.read(metadata_names[0]).decode())
            if metadata['Name'] != item.get('name') or metadata['Version'] != item.get('version'):
                raise ValueError('Wheel metadata differs from inventory')
            wheel_metadata = Parser().parsestr(wheel.read(prefix + 'WHEEL').decode())
            wheel.read(prefix + 'RECORD')
            expected_tags = {f'{p}-{a}-{platform}' for p in python.split('.') for a in abi.split('.') for platform in arch.split('.')}
            if wheel_metadata.get('Wheel-Version') != '1.0' or set(wheel_metadata.get_all('Tag', [])) != expected_tags:
                raise ValueError('Wheel format tags differ from filename')
            for filename in members:
                if filename.endswith('.so') or '.so.' in PurePosixPath(filename).name:
                    binary = wheel.read(filename)
                    if not binary.startswith(b'\x7fELF') or len(binary) < 20 or binary[4] != 2 or binary[5] != 2 or int.from_bytes(binary[18:20], 'big') != 22 or arch == 'any':
                        raise ValueError('Native wheel must contain s390x big-endian ELF64 libraries')
    except (zipfile.BadZipFile, KeyError, UnicodeError) as error:
        raise ValueError('Invalid wheel archive') from error


def verify_bundle(directory, sha, recipe):
    release_tag(sha, recipe)
    directory = Path(directory)
    names = verify_checksums(directory)
    if not release_complete({'draft': False, 'prerelease': True, 'assets': [{'name': n} for n in names | {'SHA256SUMS'}]}, sha):
        raise ValueError('Incomplete bundle')
    manifest = json.loads((directory / 'manifest.json').read_text())
    if manifest.get('upstream_commit') != sha or manifest.get('recipe_hash') != recipe:
        raise ValueError('Bundle provenance differs from requested source/recipe')
    report = require_validation(manifest)
    certificate = json.loads((directory / 'cross-endian-validation.json').read_text()) if 'cross-endian-validation.json' in names else {}
    if certificate.get('status') != 'passed' or certificate.get('writer_byteorder') != 'big' or certificate.get('reader_byteorder') != 'little':
        raise ValueError('Missing successful independent little-endian response check')
    files = archive_files(directory / 'google-colab-cli-s390x-cp312-wheelhouse.tar.gz')
    prefix = 'google-colab-cli-s390x/'
    for name in ('manifest.json', 'requirements.lock', 'validation.json', 'wheel-inventory.json'):
        if files.get(prefix + name) != (directory / name).read_bytes():
            raise ValueError('Inner and outer release metadata differ: ' + name)
    if json.loads((directory / 'validation.json').read_text()) != report:
        raise ValueError('Validation report differs from manifest')
    inventory = json.loads((directory / 'wheel-inventory.json').read_text())
    if not isinstance(inventory, list) or not inventory:
        raise ValueError('Empty wheel inventory')
    expected = {item['filename'] for item in inventory}
    wheel_files = {name.removeprefix(prefix + 'wheels/'): data for name, data in files.items() if name.startswith(prefix + 'wheels/')}
    if len(expected) != len(inventory) or expected != set(wheel_files):
        raise ValueError('Wheelhouse inventory differs from archive')
    canonical_names = set()
    for item in inventory:
        validate_wheel(wheel_files[item['filename']], item)
        canonical = re.sub(r'[-_.]+', '-', item['name']).lower()
        if canonical in canonical_names:
            raise ValueError('Duplicate wheel distribution')
        canonical_names.add(canonical)
    lock = ''.join(f"{item['name']}=={item['version']} --hash=sha256:{item['sha256']}\n" for item in inventory).encode()
    if lock != (directory / 'requirements.lock').read_bytes():
        raise ValueError('Hash lock differs from wheel inventory')
    if 'wheels' in manifest and manifest['wheels'] != inventory:
        raise ValueError('Manifest wheel inventory differs')
    for path in directory.glob('*.whl'):
        if path.name not in wheel_files or path.read_bytes() != wheel_files[path.name]:
            raise ValueError('Standalone wheel differs from tested wheelhouse')
    source_files = archive_files(directory / f'google-colab-cli-upstream-{sha}.tar.gz')
    if any(not name.startswith(f'google-colab-cli-{sha}/') for name in source_files):
        raise ValueError('Source archive root differs from upstream commit')
    archive_files(directory / 'licenses.tar.gz')
    return manifest


def git(root, *args, check=True):
    return subprocess.run(["git", "-c", "core.hooksPath=/dev/null", *args], cwd=root, text=True, check=check, stdout=subprocess.PIPE, stderr=subprocess.PIPE)


def merge_upstream(root, sha):
    checked(sha, SHA_RE, "upstream SHA")
    if git(root, "status", "--porcelain").stdout:
        raise ValueError("Synchronization requires a clean worktree")
    before = git(root, "rev-parse", "HEAD").stdout.strip()
    if git(root, "merge-base", "--is-ancestor", sha, before, check=False).returncode == 0:
        return before
    base = git(root, "merge-base", before, sha).stdout.strip()
    changed = git(root, "diff", "--name-only", base, sha, "--", "scripts/s390x", "tests/s390x").stdout
    if changed:
        raise ValueError("Upstream changed reserved downstream recipe paths")
    result = git(root, "-c", "user.name=s390x upstream sync", "-c", "user.email=41898282+github-actions[bot]@users.noreply.github.com", "merge", "--no-ff", "--no-commit", sha, check=False)
    if result.returncode:
        git(root, "merge", "--abort", check=False)
        raise RuntimeError("Upstream merge conflicted; no push performed: " + result.stderr)
    try:
        git(root, "rm", "-r", "-f", "--ignore-unmatch", "--", ".github/workflows")
        if git(root, "ls-tree", before, ".github/workflows").stdout:
            git(root, "restore", "--source", before, "--staged", "--worktree", "--", ".github/workflows")
        git(root, "-c", "user.name=s390x upstream sync", "-c", "user.email=41898282+github-actions[bot]@users.noreply.github.com", "commit", "--no-gpg-sign", "-m", f"Merge official upstream {sha}; retain trusted downstream workflows")
    except Exception:
        git(root, "merge", "--abort", check=False)
        raise
    if git(root, "diff", "--name-only", before, "HEAD", "--", ".github/workflows").stdout:
        raise RuntimeError("Workflow preservation invariant failed; refusing push")
    return git(root, "rev-parse", "HEAD").stdout.strip()


def sync(root, sha):
    branch = os.environ.get("SYNC_BRANCH", "s390x")
    if branch != "s390x":
        raise ValueError("Only the s390x branch may be synchronized")
    git(root, "fetch", "--no-tags", "origin", f"refs/heads/{branch}")
    branch_tip = git(root, "rev-parse", "FETCH_HEAD").stdout.strip()
    if branch_tip != git(root, "rev-parse", "HEAD").stdout.strip():
        raise RuntimeError("Branch advanced after recipe checkout; retry on its new tip")
    git(root, "fetch", "--no-tags", f"https://github.com/{UPSTREAM}.git", sha)
    merged = merge_upstream(root, sha)
    token = os.environ["GH_TOKEN"]
    auth = base64.b64encode(f"x-access-token:{token}".encode()).decode()
    result = git(root, "-c", f"http.https://github.com/.extraheader=AUTHORIZATION: basic {auth}", "push", "origin", f"{merged}:refs/heads/{branch}", check=False)
    if result.returncode:
        raise RuntimeError("Non-force synchronization push rejected; branch left intact")
    print(f"Synchronized {branch} to merge {merged}")


def lookup_release(repository, tag):
    """Find published releases by tag and untagged drafts through the authenticated list."""
    from urllib.parse import quote
    release = api(f"repos/{repository}/releases/tags/{quote(tag, safe='')}", missing_ok=True)
    if release is not None:
        return release
    page = 1
    while True:
        releases = api(f"repos/{repository}/releases?per_page=100&page={page}")
        if not isinstance(releases, list):
            raise ValueError('Release list API returned an unexpected payload')
        matches = [item for item in releases if item.get('tag_name') == tag]
        if len(matches) > 1:
            raise ValueError('Multiple release records use the same tag')
        if matches:
            return matches[0]
        if len(releases) < 100:
            return None
        page += 1


def publish(directory, sha, recipe):
    verify_bundle(directory, sha, recipe)
    tag = release_tag(sha, recipe)
    repository = os.environ["GITHUB_REPOSITORY"]
    release = lookup_release(repository, tag)
    if release and not release.get("draft", True):
        if release_complete(release, sha):
            print("Snapshot already published; refusing to mutate immutable release")
            return
        raise ValueError("Existing published release is incomplete; investigate rather than overwrite")
    env = {**os.environ, "GH_REPO": repository}
    def gh(*args):
        subprocess.run(["gh", "release", *args], check=True, env=env)
    if release is None:
        gh("create", tag, "--draft", "--prerelease", "--target", os.environ["GITHUB_SHA"], "--title", f"Colab CLI s390x snapshot {sha[:12]}", "--notes-file", str(directory / "BUILD-INFO.md"))
    gh("upload", tag, *[str(p) for p in sorted(directory.iterdir())], "--clobber")
    release = lookup_release(repository, tag)
    if release is None:
        raise ValueError('Draft release disappeared before asset verification')
    if {a["name"] for a in release["assets"]} != {p.name for p in directory.iterdir()}:
        raise ValueError("Draft asset set differs from verified bundle; refusing publication")
    gh("edit", tag, "--draft=false", "--prerelease")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("resolve", "fetch", "verify", "sync", "publish", "verify-cache", "seal-cache", "seal-output", "extract-ipc", "native-recipe", "seal-native", "verify-native", "restore-native"))
    parser.add_argument("--root", type=Path, default=Path.cwd())
    parser.add_argument("--commit")
    parser.add_argument("--recipe")
    parser.add_argument("--source", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--expected-sha256")
    args = parser.parse_args()
    if args.command == "resolve":
        resolve(args.root)
    elif args.command == "fetch":
        fetch_source(args.commit, args.source, args.output)
    elif args.command == "verify":
        verify_bundle(args.output, args.commit, args.recipe)
    elif args.command == "sync":
        sync(args.root, args.commit)
    elif args.command == "verify-cache":
        verify_cache(args.output)
    elif args.command == "seal-cache":
        seal_cache(args.output)
    elif args.command == "seal-output":
        seal_output(args.output)
    elif args.command == "native-recipe":
        print(native_recipe_hash(args.root))
    elif args.command == "seal-native":
        seal_native(args.output, args.root)
    elif args.command == "verify-native":
        verify_native(args.output, args.recipe)
    elif args.command == "restore-native":
        ready = restore_native(args.output, args.recipe)
        if os.environ.get('GITHUB_OUTPUT'):
            with open(os.environ['GITHUB_OUTPUT'], 'a') as stream:
                stream.write(f'ready={str(ready).lower()}\n')
    elif args.command == "extract-ipc":
        extract_ipc_exchange(args.source, args.output, args.expected_sha256)
    else:
        publish(args.output, args.commit, args.recipe)


if __name__ == "__main__":
    main()
