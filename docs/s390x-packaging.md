---
log:
  2026-12-07: Added isolated s390x packaging, native dependency builds, hash-locked offline validation and scheduled upstream snapshot publication. Replaced the mutable libsodium stable archive with a numbered release asset after CI correctly rejected changed bytes.
---

# Linux s390x downstream packaging

This downstream preserves the official Google Colab CLI history. `main` is the initial official upstream snapshot; `s390x` is the default branch and includes downstream build recipes. Successful automated checks merge new official `main` commits into `s390x`, without force-pushing and without adopting upstream workflow changes. A merge conflict stops synchronization and publication for human review.

## Boundaries

The universal Python CLI wheel is built from a separate immutable official checkout, not from the downstream branch. Upstream `v*` tags are not created or changed by this pipeline. Builds are unofficial snapshots tagged with the full source SHA and recipe hash. Their dependencies are fixed where native compatibility requires it; an incompatible upstream dependency change fails resolution instead of silently removing requirements. Packaging does not include Google account credentials, Python itself, a cloud service implementation or GPU model weights.

## Execution stages

1. A manual invocation, recipe push, optional authenticated repository dispatch or six-hour scheduled check resolves the official upstream `main` SHA.
2. A recipe fingerprint and source SHA identify an immutable snapshot. Already completed releases are skipped; failed builds remain retryable.
3. Source code is fetched at the resolved SHA with official version tags for hatch-vcs. An immutable source archive is retained as a release asset.
4. A read-only build job prepares a little-endian Arrow IPC fixture on x86 and enables s390x user-mode QEMU. The s390x container builds native dependencies and the CLI. It receives no GitHub write token or Google credentials.
5. A second, clean virtual environment installs the complete wheelhouse with no network index, using exact versions and SHA-256 hashes. `pip check`, native library operations, CLI command help and upstream unit tests must pass. Tests do not authenticate or allocate cloud resources.
6. An x86-to-s390x-to-x86 Arrow IPC exchange checks integer, floating-point, strings, binary, lists and timestamps. Native Pandas DataFrame and Series serialization is also tested.
7. Write-authorized jobs synchronize source history and publish only verified build outputs, initially as a draft and then as a prerelease.

## Native dependency strategy

Under QEMU, `getconf LEVEL1_DCACHE_LINESIZE` may print `undefined`. The inspected libzmq CMake fallback compares that string numerically and can accidentally emit `#define ZMQ_CACHELINE_SIZE undefined`. Only during the PyZMQ native build, a downstream getconf adapter preserves valid positive numeric results and substitutes libzmq's intended 64-byte fallback for unavailable results. All unrelated queries delegate unchanged to the system getconf. No upstream program source is patched.

The initial target is Ubuntu 24.04, glibc, Linux s390x, CPython 3.12. Missing wheels are built natively or in the same architecture under QEMU. The full runtime dependency closure is present; no requirement is suppressed. Optional Arrow components such as cloud storage and Flight are not required for the CLI's Arrow IPC usage and are not enabled. Exact supported components and build flags are recorded in the native build manifest. Native dependency wheels are cached only under the trusted recipe identity, with checksum and wheel-inventory verification on restore. Cache loss increases build time but does not permit an incomplete release.

The complete runtime closure also explicitly includes IPython: `jupyter-mimetypes` imports its display formatter during public object serialization but does not declare that requirement in the inspected release metadata. This is a downstream installation compatibility addition, not a modification of Google's CLI wheel. NumPy/Pandas build backends are deliberately overridden to the tested Meson tooling, and Pandas is built against the pinned NumPy 1.x ABI instead of its upstream NumPy 2 dual-ABI build environment; the override is recorded, not represented as an unmodified build environment.

## Test limitations

One inspected upstream timeout test creates `MagicMock(spec=SecretService.Keyring)` before mocking SecretStorage. On Python 3.12, mock spec introspection evaluates the class priority descriptor and attempts real D-Bus discovery, failing on a headless host before reaching the timeout assertions. The downstream test runner temporarily normalizes only that descriptor in that single test, then restores it. No test is skipped for this reason, production code and upstream test files remain unchanged, and the adapter is disclosed in validation metadata.

Offline installation and cloud access are distinct guarantees. Public CI has no account credentials and cannot establish authenticated Colab availability, quota or GPU allocation. Every manifest therefore states `live_colab_validation: not_run_requires_user_auth`. A separately authorized live test is needed before claiming end-to-end remote execution. This status must not be changed merely because unit tests or an OAuth prompt succeeds.

## Security and reproducibility

Actions and the container image are pinned. Source/dependency versions, native feature flags, platform, artifact hashes and recipe identity are recorded. The system apt repositories and dependency index may evolve; this is traceable source building, not a claim of bit-for-bit reproducibility. Release bundles contain third-party license material. Account tokens, session state, keyrings and home directories are excluded. The build environment is scrubbed of ambient authentication variables. The source branch and executable workflows have separate trust boundaries.
