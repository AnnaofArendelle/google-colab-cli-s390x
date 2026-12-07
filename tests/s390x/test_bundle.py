"""Tests for the downstream offline build and integrity gates."""
import importlib.util
import json
import subprocess
from pathlib import Path
import tempfile
import unittest
import zipfile

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("build_bundle", ROOT / "scripts/s390x/build_bundle.py")
build = importlib.util.module_from_spec(spec)
spec.loader.exec_module(build)


class BundleTests(unittest.TestCase):
    def wheel(self, folder, name, metadata):
        path = folder / name
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr("test-1.dist-info/METADATA", metadata)
        return path

    def test_hash_lock_covers_all_wheels(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = self.wheel(root, "demo-1-py3-none-any.whl", "Name: demo\nVersion: 1\n")
            lock, inventory = build.wheel_lock(root)
            self.assertIn("demo==1 --hash=sha256:" + build.sha256(path), lock)
            self.assertEqual(inventory[0]["filename"], path.name)

    def test_reject_foreign_architecture(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.wheel(root, "demo-1-cp312-cp312-manylinux_2_17_x86_64.whl", "Name: demo\nVersion: 1\n")
            with self.assertRaises(ValueError):
                build.wheel_lock(root)

    def test_reject_duplicate_distribution(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.wheel(root, "demo-1-py3-none-any.whl", "Name: demo\nVersion: 1\n")
            self.wheel(root, "demo-2-py3-none-any.whl", "Name: demo\nVersion: 2\n")
            with self.assertRaises(ValueError):
                build.wheel_lock(root)

    def test_verify_reuse_detects_tampering(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = self.wheel(root, "demo-1-py3-none-any.whl", "Name: demo\nVersion: 1\n")
            _, inventory = build.wheel_lock(root)
            manifest = root / "wheel-inventory.json"
            manifest.write_text(json.dumps(inventory))
            build.verify_wheels(root, manifest)
            path.write_bytes(b"tampered")
            with self.assertRaises(ValueError):
                build.verify_wheels(root, manifest)

    def test_clean_environment_removes_tokens(self):
        env = build.clean_environment(Path("/tmp/test-home"), {"GH_TOKEN":"secret", "GOOGLE_APPLICATION_CREDENTIALS":"private", "KAGGLE_API_TOKEN":"secret", "PYTHONPATH":"bad", "LD_LIBRARY_PATH":"/tmp/build-libs", "ARROW_HOME":"/tmp/build-arrow", "CMAKE_PREFIX_PATH":"/tmp/build-prefix", "PATH":"/usr/bin", "HTTPS_PROXY":"https://proxy"})
        for name in ("GH_TOKEN", "GOOGLE_APPLICATION_CREDENTIALS", "KAGGLE_API_TOKEN", "PYTHONPATH", "LD_LIBRARY_PATH", "ARROW_HOME", "CMAKE_PREFIX_PATH"):
            self.assertNotIn(name, env)
        self.assertEqual(env["PYTHON_KEYRING_BACKEND"], "keyring.backends.null.Keyring")
        self.assertEqual(env["PATH"], "/usr/bin")

    def test_source_must_match_clean_git_commit(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            def git(*args):
                return subprocess.check_output(["git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid", *args], cwd=root, text=True).strip()
            git("init", "-q")
            (root / "hello.py").write_text("print('test')\n")
            git("add", ".")
            git("commit", "-qm", "source")
            commit = git("rev-parse", "HEAD")
            build.validate_source(root, commit)
            with self.assertRaises(ValueError):
                build.validate_source(root, "a" * 40)
            (root / "hello.py").write_text("modified\n")
            with self.assertRaises(ValueError):
                build.validate_source(root, commit)

    def test_native_source_lock_uses_numbered_sodium_release(self):
        sources = json.loads((ROOT / "scripts/s390x/native-sources.json").read_text())
        sodium = sources["libsodium"]
        self.assertEqual(sodium["version"], "1.0.22")
        self.assertEqual(sodium["filename"], "libsodium-1.0.22.tar.gz")
        self.assertIn("/releases/download/1.0.22-RELEASE/", sodium["url"])
        self.assertEqual(sodium["sha256"], "adbdd8f16149e81ac6078a03aca6fc03b592b89ef7b5ed83841c086191be3349")
        script = (ROOT / "scripts/s390x/build_native.sh").read_text()
        self.assertIn('export PYZMQ_LIBSODIUM_VERSION="1.0.22"', script)
        self.assertIn('$SOURCES/libsodium-1.0.22.tar.gz', script)
        self.assertNotIn('libsodium-1.0.22-stable.tar.gz', script)

    def test_reject_malformed_commit(self):
        for value in ("main", "abc", "../bad", "a" * 39, "g" * 40):
            with self.subTest(value=value), self.assertRaises(ValueError):
                build.validate_commit(value)
        self.assertEqual(build.validate_commit("a" * 40), "a" * 40)


if __name__ == "__main__":
    unittest.main()
