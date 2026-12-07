#!/usr/bin/env bash
set -euo pipefail
RECIPE=$(realpath "$(dirname "$0")")
if [[ ${1:-} != --component ]]; then
  exec python3 "$RECIPE/native_cache.py" "$@"
fi
COMPONENT=${2:?component required}
WORK=${3:?persistent work directory required}
OUTPUT=${4:?component stage directory required}
export PATH="$NATIVE_BUILD_VENV/bin:$PATH"
export CMAKE_BUILD_PARALLEL_LEVEL=1 PYARROW_PARALLEL=1 MAKEFLAGS=-j1 NPY_NUM_BUILD_JOBS=1
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 CARGO_BUILD_JOBS=1
export CFLAGS="-O1 -g0 ${NATIVE_EXTRA_CFLAGS:-}"
export CXXFLAGS="-O1 -g0 ${NATIVE_EXTRA_CXXFLAGS:-}"
export CARGO_PROFILE_RELEASE_DEBUG=0 CARGO_PROFILE_RELEASE_OPT_LEVEL=1
export CARGO_HOME="$WORK/cargo-home"
mkdir -p "$CARGO_HOME" "$OUTPUT"
SOURCES="$WORK/sources"

build_numpy() {
  python -m pip wheel --no-build-isolation --no-deps "$SOURCES/numpy" -w "$OUTPUT" \
    -Cbuild-dir="$WORK/numpy-build" -Ccompile-args=-j1 -Csetup-args=-Dblas=none \
    -Csetup-args=-Dlapack=none -Csetup-args=-Dallow-noblas=true -Csetup-args=-Dcpu-dispatch=none \
    -Csetup-args=-Doptimization=1 -Csetup-args=-Ddebug=false
}

build_pandas() {
  python -m pip install --no-index --find-links "$NATIVE_DEPENDENCY_WHEELS" 'numpy==1.26.4'
  python -m pip wheel --no-build-isolation --no-deps "$SOURCES/pandas" -w "$OUTPUT" \
    -Cbuild-dir="$WORK/pandas-build" -Ccompile-args=-j1 -Csetup-args=-Doptimization=1 -Csetup-args=-Ddebug=false
}

build_cryptography() {
  rustc --version
  cargo --version
  python -m pip wheel --no-build-isolation --no-deps "$SOURCES/cryptography" -w "$OUTPUT"
}

build_pyzmq() {
  export ZMQ_PREFIX=bundled
  export PYZMQ_LIBZMQ_URL="file://$SOURCES/zeromq-4.3.5.tar.gz"
  export PYZMQ_LIBSODIUM_VERSION="1.0.22"
  export PYZMQ_LIBSODIUM_URL="file://$SOURCES/libsodium-1.0.22.tar.gz"
  mkdir -p "$WORK/probes"
  cp "$RECIPE/getconf_adapter.py" "$WORK/probes/getconf"
  chmod 755 "$WORK/probes/getconf"
  PATH="$WORK/probes:$PATH" python -m pip wheel --no-build-isolation --no-deps \
    -Cbuild-dir="$WORK/pyzmq-build" "$SOURCES/pyzmq" -w "$OUTPUT"
}

build_pyarrow() {
  python -m pip install --no-index --find-links "$NATIVE_DEPENDENCY_WHEELS" 'numpy==1.26.4'
  export ARROW_HOME="$WORK/arrow-install" CMAKE_PREFIX_PATH="$WORK/arrow-install"
  export ARROW_RAPIDJSON_URL="file://$SOURCES/rapidjson-232389d4.tar.gz"
  cmake -S "$SOURCES/arrow/cpp" -B "$WORK/arrow-cpp" -G Ninja \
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
    cd "$SOURCES/arrow/python"
    python setup.py build_ext --bundle-arrow-cpp bdist_wheel --dist-dir "$OUTPUT"
  )
}

case "$COMPONENT" in
  numpy|pandas|cryptography|pyzmq|pyarrow) "build_$COMPONENT" ;;
  *) printf 'Unknown component: %s\n' "$COMPONENT" >&2; exit 2 ;;
esac
python "$RECIPE/collect_native_licenses.py" "$SOURCES" "$OUTPUT/licenses.tar.gz"
