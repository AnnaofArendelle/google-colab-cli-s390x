"""Regression tests for strict offline release gates; no native builds."""
import copy
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import tarfile
import tempfile
import unittest
import zipfile

ROOT = Path(__file__).resolve().parents[2]
CI_PATH = ROOT / 'ci.py' if (ROOT / 'ci.py').exists() else ROOT / 'scripts/s390x/ci.py'
spec = importlib.util.spec_from_file_location('release_ci', CI_PATH)
ci = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ci)
SHA = 'a' * 40
RECIPE = 'b' * 64
CHECKS = ['numpy_native', 'arrow_table', 'arrow_ipc_native_roundtrip', 'pandas_dataframe_arrow_roundtrip', 'pandas_series_arrow_roundtrip', 'jupyter_kernel_client_import', 'cryptography_aesgcm', 'pyzmq_inproc', 'pydantic_native', 'bundled_oauth_configuration', 'cli_version_and_command_help']


def tar_bytes(files):
    output = io.BytesIO()
    with tarfile.open(fileobj=output, mode='w:gz') as archive:
        for name, data in files.items():
            item = tarfile.TarInfo(name)
            item.size = len(data)
            archive.addfile(item, io.BytesIO(data))
    return output.getvalue()


def wheel_bytes():
    output = io.BytesIO()
    with zipfile.ZipFile(output, 'w') as wheel:
        wheel.writestr('google_colab_cli-1.dist-info/METADATA', 'Metadata-Version: 2.1\nName: google-colab-cli\nVersion: 1\n')
        wheel.writestr('google_colab_cli-1.dist-info/WHEEL', 'Wheel-Version: 1.0\nRoot-Is-Purelib: true\nTag: py3-none-any\n')
        wheel.writestr('google_colab_cli-1.dist-info/RECORD', '')
    return output.getvalue()


class ReleaseGateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.report = {'architecture': 's390x', 'byteorder': 'big', 'python': '3.12.3', 'checks': CHECKS[:], 'upstream_unit_tests': '711 passed, 3 skipped in 30s', 'cross_endian_ipc': 's390x_read_and_response_written', 'live_colab_validation': 'not_run_requires_user_auth'}
        self.manifest = {'upstream_commit': SHA, 'recipe_hash': RECIPE, 'architecture': 's390x', 'python': '3.12.3', 'live_colab_validation': 'not_run_requires_user_auth', 'validation': self.report}
        self.wheel = wheel_bytes()
        self.wheel_name = 'google_colab_cli-1-py3-none-any.whl'
        self.inventory = [{'name': 'google-colab-cli', 'version': '1', 'filename': self.wheel_name, 'sha256': hashlib.sha256(self.wheel).hexdigest(), 'bytes': len(self.wheel), 'python_tag': 'py3', 'abi_tag': 'none', 'platform_tag': 'any'}]
        self.lock = f"google-colab-cli==1 --hash=sha256:{self.inventory[0]['sha256']}\n".encode()
        self.seal()

    def seal(self, inner_override=None):
        files = {'manifest.json': json.dumps(self.manifest).encode(), 'validation.json': json.dumps(self.report).encode(), 'wheel-inventory.json': json.dumps(self.inventory).encode(), 'requirements.lock': self.lock}
        for name, data in files.items():
            (self.root / name).write_bytes(data)
        inner = {'google-colab-cli-s390x/' + key: value for key, value in files.items()}
        inner['google-colab-cli-s390x/wheels/' + self.wheel_name] = self.wheel
        if inner_override:
            inner.update(inner_override)
        (self.root / 'google-colab-cli-s390x-cp312-wheelhouse.tar.gz').write_bytes(tar_bytes(inner))
        (self.root / self.wheel_name).write_bytes(self.wheel)
        (self.root / f'google-colab-cli-upstream-{SHA}.tar.gz').write_bytes(tar_bytes({f'google-colab-cli-{SHA}/LICENSE': b'license'}))
        (self.root / 'licenses.tar.gz').write_bytes(tar_bytes({'licenses/LICENSE': b'license'}))
        (self.root / 'BUILD-INFO.md').write_text('Offline tested; live not tested.')
        (self.root / 'cross-endian-validation.json').write_text(json.dumps({'status': 'passed', 'writer_byteorder': 'big', 'reader_byteorder': 'little'}))
        self.rehash()

    def rehash(self):
        (self.root / 'SHA256SUMS').write_text(''.join(f'{ci.file_hash(p)}  {p.name}\n' for p in sorted(self.root.iterdir()) if p.name != 'SHA256SUMS'))

    def test_accept_valid_offline_contract(self):
        self.assertEqual(ci.verify_bundle(self.root, SHA, RECIPE), self.manifest)

    def test_reject_invalid_architecture_python_and_checks(self):
        for key, value in [('architecture', 'x86_64'), ('python', '3.13.0')]:
            with self.subTest(key=key):
                old = self.manifest[key]
                self.manifest[key] = value
                self.seal()
                with self.assertRaises(ValueError):
                    ci.verify_bundle(self.root, SHA, RECIPE)
                self.manifest[key] = old
        for key, value in [('byteorder', 'little'), ('checks', []), ('upstream_unit_tests', '2 passed, 1 failed'), ('upstream_unit_tests', '2 passed, 1 error'), ('upstream_unit_tests', '0 passed'), ('cross_endian_ipc', 'not_run_no_external_fixture')]:
            with self.subTest(key=key, value=value):
                old = self.report[key]
                self.report[key] = value
                self.seal()
                with self.assertRaises(ValueError):
                    ci.verify_bundle(self.root, SHA, RECIPE)
                self.report[key] = old

    def test_reject_missing_or_wrong_cross_endian_certificate(self):
        for certificate in (None, {'status': 'failed', 'writer_byteorder': 'big', 'reader_byteorder': 'little'}, {'status': 'passed', 'writer_byteorder': 'little', 'reader_byteorder': 'little'}):
            self.seal()
            path = self.root / 'cross-endian-validation.json'
            if certificate is None:
                path.unlink()
            else:
                path.write_text(json.dumps(certificate))
            self.rehash()
            with self.assertRaises(ValueError):
                ci.verify_bundle(self.root, SHA, RECIPE)

    def test_reject_bad_tar_wheel_and_inner_metadata(self):
        path = self.root / 'google-colab-cli-s390x-cp312-wheelhouse.tar.gz'
        path.write_bytes(b'not a tar')
        self.rehash()
        with self.assertRaises(ValueError):
            ci.verify_bundle(self.root, SHA, RECIPE)
        self.seal({'google-colab-cli-s390x/requirements.lock': b'wrong lock'})
        with self.assertRaises(ValueError):
            ci.verify_bundle(self.root, SHA, RECIPE)
        self.wheel = b'not a wheel'
        self.inventory[0].update(sha256=hashlib.sha256(self.wheel).hexdigest(), bytes=len(self.wheel))
        self.lock = f"google-colab-cli==1 --hash=sha256:{self.inventory[0]['sha256']}\n".encode()
        self.seal()
        with self.assertRaises(ValueError):
            ci.verify_bundle(self.root, SHA, RECIPE)

    def test_reject_wheel_set_or_hash_mismatch(self):
        self.seal({'google-colab-cli-s390x/wheels/extra-1-py3-none-any.whl': self.wheel})
        with self.assertRaises(ValueError):
            ci.verify_bundle(self.root, SHA, RECIPE)
        self.inventory[0]['sha256'] = 'c' * 64
        self.seal()
        with self.assertRaises(ValueError):
            ci.verify_bundle(self.root, SHA, RECIPE)

    def test_allow_vendored_nested_dist_info(self):
        data = io.BytesIO(wheel_bytes())
        with zipfile.ZipFile(data, 'a') as wheel:
            wheel.writestr('package/_vendor/demo-1.dist-info/METADATA', 'Name: vendored\nVersion: 1\n')
        self.wheel = data.getvalue()
        self.inventory[0].update(bytes=len(self.wheel), sha256=hashlib.sha256(self.wheel).hexdigest())
        self.lock = f"google-colab-cli==1 --hash=sha256:{self.inventory[0]['sha256']}\n".encode()
        self.seal()
        ci.verify_bundle(self.root, SHA, RECIPE)

    def test_reject_foreign_binary_hidden_in_native_tagged_wheel(self):
        data = io.BytesIO()
        with zipfile.ZipFile(data, 'w') as wheel:
            wheel.writestr('native-1.dist-info/METADATA', 'Name: native\nVersion: 1\n')
            wheel.writestr('native-1.dist-info/WHEEL', 'Wheel-Version: 1.0\nTag: cp312-cp312-linux_s390x\n')
            wheel.writestr('native-1.dist-info/RECORD', '')
            wheel.writestr('native.so', b'\x7fELF\x02\x01' + b'\x00' * 12 + b'\x3e\x00')
        payload = data.getvalue()
        item = {'name': 'native', 'version': '1', 'filename': 'native-1-cp312-cp312-linux_s390x.whl', 'python_tag': 'cp312', 'abi_tag': 'cp312', 'platform_tag': 'linux_s390x', 'bytes': len(payload), 'sha256': hashlib.sha256(payload).hexdigest()}
        with self.assertRaises(ValueError):
            ci.validate_wheel(payload, item)

    def test_seal_output_covers_certificate_and_rejects_symlink(self):
        ci.seal_output(self.root)
        ci.verify_checksums(self.root)
        (self.root / 'linked').symlink_to(self.root / 'manifest.json')
        with self.assertRaises(ValueError):
            ci.seal_output(self.root)


if __name__ == '__main__':
    unittest.main()
