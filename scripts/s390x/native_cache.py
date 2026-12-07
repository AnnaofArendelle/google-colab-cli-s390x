#!/usr/bin/env python3
"""Build native components once per relevant source, recipe and toolchain identity."""
from __future__ import annotations
import argparse
import fcntl
import hashlib
import importlib.util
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
import urllib.request
import venv

COMPONENTS = ('numpy', 'pandas', 'cryptography', 'pyzmq', 'pyarrow')
SOURCES = {'numpy': ('numpy',), 'pandas': ('pandas',), 'cryptography': ('cryptography',), 'pyzmq': ('pyzmq', 'libzmq', 'libsodium'), 'pyarrow': ('arrow', 'rapidjson')}
DEPENDENCIES = {'pandas': ('numpy',), 'pyarrow': ('numpy',)}
TOOLS = ('pip==26.3', 'meson-python==0.22.1', 'meson==1.12.1', 'ninja==1.13.2', 'wheel==0.48.0', 'Cython==3.0.12', 'setuptools==84.2.1', 'versioneer==0.30', 'maturin==1.16.0', 'cffi==2.0.0', 'setuptools_scm==10.3.4', 'scikit-build-core==0.12.2')


def digest(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def recipe_function(text, component):
    match = re.search(r'^build_' + re.escape(component) + r'\(\) \{\n.*?^\}', text, re.M | re.S)
    if not match:
        raise ValueError('Missing component function: ' + component)
    return match.group()


def component_identity(component, sources, recipe, toolchain, dependencies):
    identity = {'format': 1, 'component': component, 'sources': {name: sources[name] for name in SOURCES[component]}, 'recipe': recipe, 'toolchain': toolchain, 'dependencies': dependencies}
    identity['key'] = hashlib.sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()
    return json.loads(json.dumps(identity))


def wheel_info(path):
    import zipfile
    if not path.name.endswith('_s390x.whl'):
        raise ValueError('Expected a native s390x wheel: ' + path.name)
    with zipfile.ZipFile(path) as wheel:
        if wheel.testzip() is not None:
            raise ValueError('Corrupted wheel ZIP')
        metadata = [name for name in wheel.namelist() if name.endswith('.dist-info/METADATA') and len(Path(name).parts) == 2]
        if len(metadata) != 1:
            raise ValueError('Invalid wheel metadata')
    return {'filename': path.name, 'sha256': digest(path), 'bytes': path.stat().st_size}


def load_component(cache, identity):
    path = Path(cache) / identity['component'] / identity['key']
    if not path.exists():
        return None
    if path.is_symlink():
        raise ValueError('Cache entry may not be a symlink')
    manifest = json.loads((path / 'component.json').read_text())
    if manifest['identity'] != identity:
        raise ValueError('Cache identity mismatch')
    names = {item['filename'] for item in manifest['files']}
    if {p.name for p in path.iterdir()} != names | {'component.json'}:
        raise ValueError('Cache file set mismatch')
    for item in manifest['files']:
        filename = item['filename']
        file = path / filename
        if Path(filename).name != filename or file.is_symlink() or not file.is_file() or digest(file) != item['sha256']:
            raise ValueError('Cache checksum mismatch: ' + filename)
        if filename.endswith('.whl'):
            wheel_info(file)
    return path


def save_component(cache, identity, stage):
    if load_component(cache, identity):
        return load_component(cache, identity)
    stage = Path(stage)
    wheels = list(stage.glob('*.whl'))
    if len(wheels) != 1 or not (stage / 'licenses.tar.gz').is_file():
        raise ValueError('A completed component requires one wheel and license archive')
    wheel_info(wheels[0])
    parent = Path(cache) / identity['component']
    parent.mkdir(parents=True, exist_ok=True)
    temporary = Path(tempfile.mkdtemp(prefix='.pending-', dir=parent))
    files = []
    for path in (wheels[0], stage / 'licenses.tar.gz'):
        shutil.copy2(path, temporary / path.name)
        files.append({'filename': path.name, 'sha256': digest(path), 'bytes': path.stat().st_size})
    (temporary / 'component.json').write_text(json.dumps({'identity': identity, 'files': files}, indent=2) + '\n')
    destination = parent / identity['key']
    if destination.exists() or temporary.resolve().parent != parent.resolve() or destination.resolve().parent != parent.resolve():
        raise ValueError('Unexpected cache publication path')
    temporary.rename(destination)
    return load_component(cache, identity)


def fetch_sources(directory, sources):
    directory.mkdir(parents=True, exist_ok=True)
    for name, source in sources.items():
        archive = directory / source['filename']
        if not archive.exists():
            pending = archive.with_suffix(archive.suffix + '.part')
            with urllib.request.urlopen(source['url'], timeout=120) as response, pending.open('wb') as stream:
                shutil.copyfileobj(response, stream)
            if digest(pending) != source['sha256']:
                raise ValueError('Downloaded source checksum mismatch: ' + name)
            if pending.resolve().parent != directory.resolve() or archive.resolve().parent != directory.resolve():
                raise ValueError('Unexpected source archive target')
            pending.replace(archive)
        if digest(archive) != source['sha256']:
            raise ValueError('Source checksum mismatch: ' + name)
        target = directory / name
        marker = directory / (name + '.extracted')
        if name == 'rapidjson':
            continue
        if marker.is_file() and marker.read_text() == source['sha256'] and target.is_dir():
            continue
        if target.exists():
            raise ValueError('Incomplete source extraction; inspect before recovery: ' + str(target))
        temporary = Path(tempfile.mkdtemp(prefix='.extract-', dir=directory))
        with tarfile.open(archive) as bundle:
            roots = {Path(item.name).parts[0] for item in bundle.getmembers()}
            if len(roots) != 1:
                raise ValueError('Invalid source archive roots')
            root = next(iter(roots))
            if root in ('', '.', '..', '/') or Path(root).name != root:
                raise ValueError('Unsafe source root')
            bundle.extractall(temporary, filter='data')
        extracted = temporary / root
        if extracted.is_symlink() or extracted.resolve().parent != temporary.resolve() or target.resolve().parent != directory.resolve():
            raise ValueError('Unexpected source extraction destination')
        extracted.rename(target)
        marker.write_text(source['sha256'])


def checked(command, **kwargs):
    print('+', ' '.join(map(str, command)), flush=True)
    return subprocess.run(list(map(str, command)), check=True, **kwargs)


def toolchain(component):
    names = ['gcc', 'g++']
    if component == 'cryptography':
        names += ['rustc', 'cargo', 'openssl']
    if component in ('pyzmq', 'pyarrow'):
        names += ['cmake']
    versions = {}
    for name in names:
        executable = shutil.which(name)
        if not executable:
            raise ValueError('Missing build tool: ' + name)
        flag = 'version' if name == 'openssl' else '--version'
        result = subprocess.run([executable, flag], text=True, capture_output=True, check=True)
        versions[name] = (result.stdout or result.stderr).splitlines()[0]
    flags = {name: os.environ.get(name, '') for name in ('NATIVE_EXTRA_CFLAGS', 'NATIVE_EXTRA_CXXFLAGS')}
    if component == 'cryptography':
        for name in ('OPENSSL_INCLUDE_DIR', 'OPENSSL_LIB_DIR'):
            folder = os.environ.get(name)
            if folder:
                files = sorted(Path(folder).glob('openssl/opensslv.h')) if name.endswith('INCLUDE_DIR') else sorted(Path(folder).glob('libcrypto.so*'))
                flags[name] = [digest(path) for path in files if path.is_file()]
    return {'architecture': platform.machine(), 'python_abi': sys.implementation.cache_tag, 'libc': platform.libc_ver(), 'versions': versions, 'flags': flags, 'tools': TOOLS}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output', type=Path)
    parser.add_argument('--work-dir', type=Path, default=Path('work/native-first-build'))
    parser.add_argument('--cache-dir', type=Path, default=Path('work/native-component-cache'))
    parser.add_argument('--components', default=','.join(COMPONENTS))
    parser.add_argument('--plan', action='store_true')
    args = parser.parse_args()
    if platform.machine() != 's390x' or sys.version_info[:2] != (3, 12):
        parser.error('Require native or emulated s390x CPython 3.12')
    selected = set(args.components.split(','))
    if not selected or not selected <= set(COMPONENTS):
        parser.error('Unknown or empty component selection')
    for name in list(selected):
        selected.update(DEPENDENCIES.get(name, ()))
    recipe = Path(__file__).resolve().parent
    sources = json.loads((recipe / 'native-sources.json').read_text())
    text = (recipe / 'build_native.sh').read_text()
    shared = text[text.index('export CMAKE_BUILD_PARALLEL_LEVEL'):text.index('build_numpy()')]
    identities = {}
    for component in COMPONENTS:
        if component not in selected:
            continue
        content = shared + recipe_function(text, component)
        if component == 'pyzmq':
            content += (recipe / 'getconf_adapter.py').read_text()
        identities[component] = component_identity(component, sources, content, toolchain(component), {name: identities[name]['key'] for name in DEPENDENCIES.get(component, ())})
    if args.plan:
        print(json.dumps(identities, indent=2))
        return
    work, cache, output = args.work_dir.resolve(), args.cache_dir.resolve(), args.output.resolve()
    work.mkdir(parents=True, exist_ok=True)
    with (work / '.build.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        output.mkdir(parents=True, exist_ok=True)
        build_venv = work / 'venv'
        if not (build_venv / 'bin/python').is_file():
            venv.create(build_venv, with_pip=True)
        python = build_venv / 'bin/python'
        tools_key = hashlib.sha256(json.dumps(TOOLS).encode()).hexdigest()
        tools_marker = work / 'tools.json'
        if not tools_marker.is_file() or tools_marker.read_text() != tools_key:
            checked([python, '-m', 'pip', 'install', *TOOLS])
            tools_marker.write_text(tools_key)
        records = []
        for component, identity in identities.items():
            entry = load_component(cache, identity)
            if entry:
                print('CACHE HIT', component, identity['key'], flush=True)
            else:
                component_work = work / component / identity['key']
                component_work.mkdir(parents=True, exist_ok=True)
                fetch_sources(component_work / 'sources', identity['sources'])
                stage = component_work / 'stage'
                stage.mkdir(exist_ok=True)
                env = {**os.environ, 'NATIVE_BUILD_VENV': str(build_venv), 'NATIVE_DEPENDENCY_WHEELS': str(output)}
                print('BUILD', component, identity['key'], 'persistent work:', component_work, flush=True)
                checked(['bash', recipe / 'build_native.sh', '--component', component, component_work, stage], env=env)
                entry = save_component(cache, identity, stage)
                print('SAVED', component, entry, flush=True)
            for wheel in entry.glob('*.whl'):
                target = output / wheel.name
                if target.exists() and digest(target) != digest(wheel):
                    raise ValueError('Output contains a different build; use a separate output directory: ' + wheel.name)
                shutil.copy2(wheel, target)
            records.append({'component': component, 'identity': identity, 'cache': str(entry)})
        with tarfile.open(output / 'native-licenses.tar.gz', 'w:gz') as bundle:
            for record in records:
                entry = Path(record['cache'])
                with tarfile.open(entry / 'licenses.tar.gz') as notices:
                    for member in notices:
                        if not (member.isfile() or member.isdir()):
                            raise ValueError('Invalid cached license member')
                        if member.isfile():
                            file = notices.extractfile(member)
                            member.name = 'native-licenses/' + record['component'] + '/' + member.name
                            bundle.addfile(member, file)
        spec = importlib.util.spec_from_file_location('build_bundle', recipe / 'build_bundle.py')
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        _, inventory = module.wheel_lock(output)
        (output / 'wheel-inventory.json').write_text(json.dumps(inventory, indent=2) + '\n')
        (output / 'native-manifest.json').write_text(json.dumps({'architecture': platform.machine(), 'python': platform.python_version(), 'sources': sources, 'components': records, 'complete': selected == set(COMPONENTS), 'numpy_abi': '1.x; pinned 1.26.4', 'numpy_blas': 'internal fallback', 'arrow_enabled': ['IPC', 'compute', 'CSV', 'JSON', 'filesystem'], 'arrow_disabled': ['Parquet', 'Dataset', 'Flight', 'S3', 'GCS', 'Azure', 'ORC', 'CUDA', 'RE2', 'utf8proc'], 'cryptography_linkage': 'Ubuntu 24.04 system OpenSSL'}, indent=2) + '\n')
        print('Native output:', output, flush=True)


if __name__ == '__main__':
    main()
