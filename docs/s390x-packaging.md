---
log:
  adc_login_2026-12-07: Document a short AI installation prompt and isolated ADC file login without keyring or gcloud; verify persistent credentials using separate live sessions/usage queries without allocating runtimes.
  release_policy_2026-12-07: Publish verified complete CLI bundles as regular Latest releases; keep native cache assets as prereleases. Accept completed releases regardless of prerelease flag to avoid rebuilding promoted artifacts.
  2026-12-07: Added isolated s390x packaging, native dependency builds, hash-locked offline validation and scheduled upstream snapshot publication. Replaced the mutable libsodium stable archive with a numbered release asset after CI correctly rejected changed bytes. Replaced ineffective QEMU cache boundaries with native-first resumable builds, completed the full native recipe and independent x86 IPC exchange, and published a verified dependency bootstrap for CI reuse.
---

# Linux s390x downstream packaging

This downstream preserves the official Google Colab CLI history. `main` is the initial official upstream snapshot; `s390x` is the default branch and includes downstream build recipes. Successful automated checks merge new official `main` commits into `s390x`, without force-pushing and without adopting upstream workflow changes. A merge conflict stops synchronization and publication for human review.

## Boundaries

The universal Python CLI wheel is built from a separate immutable official checkout, not from the downstream branch. Upstream `v*` tags are not created or changed by this pipeline. Builds are unofficial snapshots tagged with the full source SHA and recipe hash. Their dependencies are fixed where native compatibility requires it; an incompatible upstream dependency change fails resolution instead of silently removing requirements. Packaging does not include Google account credentials, Python itself, a cloud service implementation or GPU model weights.

## Local authentication

The README provides a short AI installation prompt and a headless login recipe using the installed package's bundled OAuth configuration and remote PKCE flow. The helper saves authorized-user ADC credentials atomically under the user's private configuration directory (directory 700, file 600). A user-level launcher selects that isolated file through `GOOGLE_APPLICATION_CREDENTIALS` and passes `--auth=adc`; no keyring, gcloud, SSH or PAM configuration is needed. User browser consent remains required. This uses an internal upstream flow helper whose compatibility must be checked when upstream changes.

ADC is permission-protected plaintext, not encrypted storage. Preserve existing credentials and command launchers; do not publish credentials or record authorization codes. This isolated file is separate from global ADC and is not removed by this version's OAuth logout command. Revoke through Google account settings and remove the isolated file when signing out. On the native s390x host, separate CLI processes successfully queried live sessions and compute-unit usage using the persisted credentials without another login. Cloud runtime allocation and remote execution remain untested; no credentials enter release artifacts or public CI.

## Execution stages

1. A manual invocation, recipe push, optional authenticated repository dispatch or six-hour scheduled check resolves the official upstream `main` SHA.
2. A recipe fingerprint and source SHA identify an immutable snapshot. Already completed releases are skipped; failed builds remain retryable.
3. Source code is fetched at the resolved SHA with official version tags for hatch-vcs. An immutable source archive is retained as a release asset.
4. A read-only build job prepares a little-endian Arrow IPC fixture on x86 and enables s390x user-mode QEMU. Compatible native dependencies are restored by a separate native recipe identity, including an explicitly published native-host bootstrap when available. The s390x container builds any missing native dependencies and always rebuilds and tests the CLI offline environment. It receives no GitHub write token or Google credentials.
5. A second, clean virtual environment installs the complete wheelhouse with no network index, using exact versions and SHA-256 hashes. `pip check`, native library operations, CLI command help and upstream unit tests must pass. Tests do not authenticate or allocate cloud resources.
6. An x86-to-s390x-to-x86 Arrow IPC exchange checks integer, floating-point, strings, binary, lists and timestamps. Native Pandas DataFrame and Series serialization is also tested.
7. Write-authorized jobs synchronize source history and publish only verified build outputs, initially as a draft and then as a regular downstream release marked Latest. Native dependency cache releases remain prereleases and cannot become the user-facing Latest installation bundle.

## Native dependency strategy

Under QEMU, `getconf LEVEL1_DCACHE_LINESIZE` may print `undefined`. The inspected libzmq CMake fallback compares that string numerically and can accidentally emit `#define ZMQ_CACHELINE_SIZE undefined`. Only during the PyZMQ native build, a downstream getconf adapter preserves valid positive numeric results and substitutes libzmq's intended 64-byte fallback for unavailable results. All unrelated queries delegate unchanged to the system getconf. No upstream program source is patched.

The development host is native s390x and runs the unified native recipe before an emulated CI build is attempted. `build_native.sh OUTPUT --work-dir WORK --cache-dir CACHE` retains component work directories and compiler intermediates. Each successful component is atomically saved with checksums, licenses and an identity covering its relevant locked sources, build function, shared build environment, toolchain and native dependencies. Pandas and PyArrow identities include the NumPy identity. Corrupt or mismatched entries fail closed; no unrecorded legacy wheel is silently imported. A JSON identity round-trip regression was reproduced during the first full native run and fixed without changing the completed NumPy cache key. A real restart reused that NumPy wheel and continued to Pandas.

The initial target is Ubuntu 24.04, glibc, Linux s390x, CPython 3.12. Missing wheels are built natively or in the same architecture under QEMU. The full runtime dependency closure is present; no requirement is suppressed. Optional Arrow components such as cloud storage and Flight are not required for the CLI's Arrow IPC usage and are not enabled. Exact supported components and build flags are recorded in the native build manifest. Test, documentation and unrelated upstream Python changes do not enter component identities. The shared build-tool pin set remains conservative: changing one build-tool pin can invalidate multiple components. Cache loss increases build time but does not permit an incomplete release.

The complete runtime closure also explicitly includes IPython: `jupyter-mimetypes` imports its display formatter during public object serialization but does not declare that requirement in the inspected release metadata. This is a downstream installation compatibility addition, not a modification of Google's CLI wheel. NumPy/Pandas build backends are deliberately overridden to the tested Meson tooling, and Pandas is built against the pinned NumPy 1.x ABI instead of its upstream NumPy 2 dual-ABI build environment; the override is recorded, not represented as an unmodified build environment.

## Native cache publication and recovery

Native aggregate identity covers only the native source lock, builder/cache code, source downloader, getconf adapter and native license collector. It is separate from the full release recipe fingerprint. CI restores successful component caches by the CPython 3.12 / Ubuntu 24.04 / s390x family, then lets the native builder verify each exact component identity. Successful components are saved even when a later native component fails. The complete native aggregate is verified and saved before CLI packaging/tests start. Container exit traps return partial outputs to the runner owner.

After a native-host build and its runtime checks pass, maintainers can prepare the bootstrap with:

```sh
bash scripts/s390x/build_native.sh work/native-wheels \
  --work-dir work/native-first-build --cache-dir work/native-component-cache
NATIVE_RECIPE=$(python3 scripts/s390x/ci.py native-recipe --root .)
python3 scripts/s390x/ci.py seal-native --output work/native-wheels --root .
python3 scripts/s390x/ci.py verify-native --output work/native-wheels --recipe "$NATIVE_RECIPE"
tar -czf work/native-wheels.tar.gz -C work native-wheels
```

The same-repository prerelease tag is `native-cp312-linux-s390x-NATIVE_RECIPE`, with `NATIVE_RECIPE` replaced by the printed full hash; its asset is `native-wheels.tar.gz`. It is a dependency build cache, not the complete CLI distribution. CI checks the GitHub-recorded asset digest, archive layout, internal checksums, completeness, CPython/platform metadata and each wheel's inventory/ELF architecture before using it. An absent bootstrap permits a native build; an existing invalid bootstrap fails instead of being silently trusted. A bootstrap or native aggregate cache hit avoids installing compilers in the CLI validation container.

The separate manually invoked `s390x-ipc.yml` workflow generates an independent x86 fixture and validates a native host's response without emulated compilation. Response input must be a checksum-identified same-repository release asset containing exactly the four small IPC payloads. This auxiliary workflow helps native-first validation; the normal snapshot workflow also performs its own complete cross-endian exchange before publication.

## Native-first validation status

The native s390x host completed the entire unified recipe for all five native components, then built official commit `3754c41f37bfdafd82023ae6855420853a27306c` using those new wheels. Clean hash-locked offline installation, `pip check`, native library/serialization checks and CLI startup passed, with 726 upstream tests passed and 27 skipped. All 76 native ELF libraries resolved without build-tree/sysroot dependencies. A real x86 fixture from Actions run `47777939443` was read and rewritten by the newly built native PyArrow; independent x86 run `47783101018` accepted that response. The complete native bundle passed the strict release gates with that certificate. Its manifest records `execution: native-s390x-complete-recipe` and builder commit `c6540d974e533e07e86e39a161ca230d09a50c97`.

Native dependency bootstrap `native-cp312-linux-s390x-12ebdea914c21ef74e94540cd290d53221822521be8d7ca323edb236a5bb6ce6` was published only after the complete offline tests passed. All uploaded asset hashes matched local files. Downloading through the same `restore-native` path used by CI passed identity, checksum, wheel inventory and ELF checks. This dependency prerelease is separate from complete CLI snapshots.

## Test limitations

One inspected upstream timeout test creates `MagicMock(spec=SecretService.Keyring)` before mocking SecretStorage. On Python 3.12, mock spec introspection evaluates the class priority descriptor and attempts real D-Bus discovery, failing on a headless host before reaching the timeout assertions. The downstream test runner temporarily normalizes only that descriptor in that single test, then restores it. No test is skipped for this reason, production code and upstream test files remain unchanged, and the adapter is disclosed in validation metadata.

Offline installation and cloud access are distinct guarantees. Public CI has no account credentials and cannot establish authenticated Colab availability, quota or GPU allocation. Every manifest therefore states `live_colab_validation: not_run_requires_user_auth`. A separately authorized live test is needed before claiming end-to-end remote execution. This status must not be changed merely because unit tests or an OAuth prompt succeeds.

## Publishing environment checks

Real bootstrap publication exposed GitHub's draft behavior: a draft whose tag has not been created may have an `untagged-*` web URL and be absent from the release-by-tag API. The publisher must also search the authenticated paginated release list by exact `tag_name`, both before draft creation and when checking uploaded assets, so retries reuse the existing draft. Network and permission failures remain errors. A disposable clone of the real source history also checks synchronization without any preconfigured Git identity; the merge and commit both supply the downstream sync identity explicitly.

## Security and reproducibility

Actions and the container image are pinned. Source/dependency versions, native feature flags, platform, artifact hashes and recipe identity are recorded. The system apt repositories and dependency index may evolve; this is traceable source building, not a claim of bit-for-bit reproducibility. Release bundles contain third-party license material. Account tokens, session state, keyrings and home directories are excluded. The build environment is scrubbed of ambient authentication variables. The source branch and executable workflows have separate trust boundaries.
