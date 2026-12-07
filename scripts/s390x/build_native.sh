#!/usr/bin/env bash
set -euo pipefail
OUTPUT=$(realpath -m "${1:?usage: build_native.sh output-directory}")
RECIPE=$(realpath "$(dirname "$0")")
[[ $(uname -m) == s390x ]] || { printf '%s\n' 'Native build requires s390x' >&2; exit 1; }
python3 -c 'import sys; assert sys.version_info[:2] == (3,12)'
[[ ! -e "$OUTPUT" ]] || { printf '%s\n' 'Use a fresh native wheel output directory' >&2; exit 1; }
WORK=$(mktemp -d -t colab-native-XXXXXXXX)
mkdir -p "$OUTPUT"
python3 -m venv "$WORK/venv"
export PATH="$WORK/venv/bin:/usr/lib/rust-1.85/bin:$PATH"
export CMAKE_BUILD_PARALLEL_LEVEL=1 PYARROW_PARALLEL=1 MAKEFLAGS=-j1 NPY_NUM_BUILD_JOBS=1
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 CARGO_BUILD_JOBS=1
export CFLAGS='-O1 -g0' CXXFLAGS='-O1 -g0'
export CARGO_PROFILE_RELEASE_DEBUG=0 CARGO_PROFILE_RELEASE_OPT_LEVEL=1
python -m pip install 'pip==26.3' 'meson-python==0.22.1' 'meson==1.12.1' 'ninja==1.13.2' \
  'wheel==0.48.0' 'Cython==3.0.12' 'setuptools==84.2.1' 'versioneer==0.30' \
  'maturin==1.16.0' 'cffi==2.0.0' 'setuptools_scm==10.3.4'
python "$RECIPE/fetch_native.py" "$WORK/sources"
python -m pip wheel --no-build-isolation --no-deps "$WORK/sources/numpy" -w "$OUTPUT" \
  -Cbuild-dir="$WORK/numpy-build" -Ccompile-args=-j1 -Csetup-args=-Dblas=none \
  -Csetup-args=-Dlapack=none -Csetup-args=-Dallow-noblas=true -Csetup-args=-Dcpu-dispatch=none \
  -Csetup-args=-Doptimization=1 -Csetup-args=-Ddebug=false
python -m pip install --no-index --find-links "$OUTPUT" 'numpy==1.26.4'
python -m pip wheel --no-build-isolation --no-deps "$WORK/sources/pandas" -w "$OUTPUT" \
  -Cbuild-dir="$WORK/pandas-build" -Ccompile-args=-j1 -Csetup-args=-Doptimization=1 -Csetup-args=-Ddebug=false
rustc --version
cargo --version
python -m pip wheel --no-build-isolation --no-deps "$WORK/sources/cryptography" -w "$OUTPUT"
export ZMQ_PREFIX=bundled
export PYZMQ_LIBZMQ_URL="file://$WORK/sources/zeromq-4.3.5.tar.gz"
export PYZMQ_LIBSODIUM_VERSION="1.0.22"
export PYZMQ_LIBSODIUM_URL="file://$WORK/sources/libsodium-1.0.22.tar.gz"
mkdir -p "$WORK/probes"
cp "$RECIPE/getconf_adapter.py" "$WORK/probes/getconf"
chmod 755 "$WORK/probes/getconf"
PATH="$WORK/probes:$PATH" python -m pip wheel --no-deps "$WORK/sources/pyzmq" -w "$OUTPUT"
python "$RECIPE/collect_native_licenses.py" "$WORK/sources" "$OUTPUT/native-licenses.tar.gz"
export ARROW_HOME="$WORK/arrow-install" CMAKE_PREFIX_PATH="$WORK/arrow-install"
export ARROW_RAPIDJSON_URL="file://$WORK/sources/rapidjson-232389d4.tar.gz"
cmake -S "$WORK/sources/arrow/cpp" -B "$WORK/arrow-cpp" -G Ninja \
  -DCMAKE_INSTALL_PREFIX="$ARROW_HOME" -DCMAKE_INSTALL_LIBDIR=lib \
  -DCMAKE_BUILD_TYPE=Release -DCMAKE_CXX_FLAGS_RELEASE='-O0 -DNDEBUG -g0' \
  -DCMAKE_C_FLAGS_RELEASE='-O0 -DNDEBUG -g0' \
  -DARROW_BUILD_STATIC=OFF -DARROW_BUILD_SHARED=ON -DARROW_IPC=ON \
  -DARROW_COMPUTE=ON -DARROW_CSV=ON -DARROW_JSON=ON -DARROW_FILESYSTEM=ON \
  -DARROW_WITH_RE2=OFF -DARROW_WITH_UTF8PROC=OFF \
  -DARROW_JEMALLOC=OFF -DARROW_MIMALLOC=OFF \
  -DARROW_SIMD_LEVEL=NONE -DARROW_RUNTIME_SIMD_LEVEL=NONE \
  -DARROW_BUILD_TESTS=OFF -DARROW_DEPENDENCY_SOURCE=BUNDLED
cmake --build "$WORK/arrow-cpp" --target install --parallel 1
export PYARROW_BUNDLE_ARROW_CPP=1 PYARROW_BUILD_TYPE=release PYARROW_CMAKE_GENERATOR=Ninja
export PYARROW_CMAKE_OPTIONS="-DCMAKE_CXX_FLAGS_RELEASE='-O0 -DNDEBUG -g0' -DCMAKE_C_FLAGS_RELEASE='-O0 -DNDEBUG -g0'"
export PYARROW_CXXFLAGS='-O0 -g0 --param=ggc-min-expand=5 --param=ggc-min-heapsize=4096 -fno-var-tracking -fno-var-tracking-assignments'
export SETUPTOOLS_SCM_PRETEND_VERSION=20.0.0
(
  cd "$WORK/sources/arrow/python"
  python setup.py build_ext --bundle-arrow-cpp bdist_wheel --dist-dir "$OUTPUT"
)
python - "$RECIPE" "$OUTPUT" <<'PY'
import importlib.util
import json
from pathlib import Path
import platform
import sys
recipe, output = map(Path, sys.argv[1:])
spec = importlib.util.spec_from_file_location('build_bundle', recipe / 'build_bundle.py')
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
_, inventory = module.wheel_lock(output)
(output / 'wheel-inventory.json').write_text(json.dumps(inventory, indent=2) + '\n')
manifest = {'architecture': platform.machine(), 'python': platform.python_version(), 'sources': json.loads((recipe / 'native-sources.json').read_text()), 'numpy_abi': '1.x; pinned to 1.26.4', 'numpy_blas': 'internal fallback; no external BLAS', 'arrow_enabled': ['IPC', 'compute', 'CSV', 'JSON', 'filesystem'], 'arrow_disabled': ['Parquet', 'Dataset', 'Flight', 'S3', 'GCS', 'Azure', 'ORC', 'CUDA', 'RE2', 'utf8proc'], 'arrow_optimization': '-O0, low-memory GCC flags', 'cryptography_linkage': 'Ubuntu 24.04 system OpenSSL; not a manylinux portability claim'}
(output / 'native-manifest.json').write_text(json.dumps(manifest, indent=2) + '\n')
PY
printf 'Native build output: %s\nRetained build work: %s\n' "$OUTPUT" "$WORK"
