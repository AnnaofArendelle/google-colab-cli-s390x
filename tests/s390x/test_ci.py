"""Offline policy and real Git integration tests for downstream automation."""
import hashlib
import importlib.util
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("s390x_ci", ROOT / "scripts/s390x/ci.py")
ci = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ci)

SHA = "a" * 40
RECIPE = "b" * 64


class PolicyTests(unittest.TestCase):
    def test_identity_includes_full_source_and_recipe(self):
        self.assertEqual(ci.release_tag(SHA, RECIPE), f"s390x-{SHA}-{RECIPE}")
        self.assertNotEqual(ci.release_tag(SHA, RECIPE), ci.release_tag(SHA, "c" * 64))
        for value in ("main", "A" * 40, "a" * 39, "../bad"):
            with self.assertRaises(ValueError):
                ci.release_tag(value, RECIPE)

    def test_recipe_hash_tracks_paths_and_contents(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "scripts/s390x").mkdir(parents=True)
            (root / "scripts/s390x/a.py").write_text("one")
            before = ci.recipe_hash(root)
            (root / "scripts/s390x/a.py").write_text("two")
            self.assertNotEqual(before, ci.recipe_hash(root))
            before = ci.recipe_hash(root)
            (root / "scripts/s390x/a.py").rename(root / "scripts/s390x/b.py")
            self.assertNotEqual(before, ci.recipe_hash(root))
            (root / "scripts/s390x/__pycache__").mkdir()
            (root / "scripts/s390x/__pycache__/a.pyc").write_bytes(b"ignored")
            before = ci.recipe_hash(root)
            (root / "README.md").write_text("ignored")
            self.assertEqual(before, ci.recipe_hash(root))

    def test_release_is_complete_only_when_published_and_has_contract(self):
        names = ci.required_assets(SHA) | {"google_colab_cli-1-py3-none-any.whl"}
        release = {"draft": False, "prerelease": True, "assets": [{"name": n} for n in names]}
        self.assertTrue(ci.release_complete(release, SHA))
        release["prerelease"] = False
        self.assertTrue(ci.release_complete(release, SHA))
        release["draft"] = True
        self.assertFalse(ci.release_complete(release, SHA))
        release["draft"] = False
        release["assets"].pop()
        self.assertFalse(ci.release_complete(release, SHA))
        self.assertFalse(ci.release_complete(None, SHA))

    def test_checksum_verification_fails_closed(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "a.whl").write_bytes(b"wheel")
            digest = hashlib.sha256(b"wheel").hexdigest()
            (root / "SHA256SUMS").write_text(f"{digest}  a.whl\n")
            ci.verify_checksums(root)
            (root / "a.whl").write_bytes(b"tampered")
            with self.assertRaises(ValueError):
                ci.verify_checksums(root)
            (root / "SHA256SUMS").write_text(f"{digest}  ../escape\n")
            with self.assertRaises(ValueError):
                ci.verify_checksums(root)
            (root / "SHA256SUMS").write_text("")
            with self.assertRaises(ValueError):
                ci.verify_checksums(root)

    def test_native_cache_must_be_sealed_and_tampering_stops_reuse(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "native-1-cp312-cp312-linux_s390x.whl").write_bytes(b"native")
            with self.assertRaises(ValueError):
                ci.seal_cache(root)
            (root / "wheel-inventory.json").write_text("{}")
            (root / "native-manifest.json").write_text("{}")
            (root / "native-licenses.tar.gz").write_bytes(b"license archive")
            ci.seal_cache(root)
            ci.verify_cache(root)
            (root / "native-1-cp312-cp312-linux_s390x.whl").write_bytes(b"corrupt")
            with self.assertRaises(ValueError):
                ci.verify_cache(root)
            (root / "evil.py").write_text("not a wheel")
            with self.assertRaises(ValueError):
                ci.seal_cache(root)

    def test_source_archive_rejects_links_and_traversal(self):
        import io
        import tarfile
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name, kind in (("../escape", tarfile.REGTYPE), (f"google-colab-cli-{SHA}/link", tarfile.SYMTYPE)):
                archive = root / "bad.tar.gz"
                with tarfile.open(archive, "w:gz") as stream:
                    entry = tarfile.TarInfo(name)
                    entry.type = kind
                    entry.linkname = "/etc/passwd" if kind == tarfile.SYMTYPE else ""
                    stream.addfile(entry, io.BytesIO(b""))
                with self.assertRaises(ValueError):
                    ci.extract_source(archive, root / "source", SHA)


class SyncTests(unittest.TestCase):
    def git(self, *args, cwd=None):
        return subprocess.check_output(["git", *args], cwd=cwd or self.repo, text=True).strip()

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.repo = Path(self.tmp.name) / "repo"
        self.repo.mkdir()
        self.git("init", "-b", "main")
        self.git("config", "user.name", "Test")
        self.git("config", "user.email", "test@example.invalid")
        (self.repo / "app.py").write_text("base\n")
        self.git("add", ".")
        self.git("commit", "-m", "base")
        self.base = self.git("rev-parse", "HEAD")
        self.git("checkout", "-b", "s390x")
        (self.repo / ".github/workflows").mkdir(parents=True)
        (self.repo / ".github/workflows/s390x-build.yml").write_text("trusted\n")
        self.git("add", ".")
        self.git("commit", "-m", "recipe")
        self.trusted = self.git("rev-parse", "HEAD")

    def upstream(self, path, text):
        self.git("checkout", "main")
        target = self.repo / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text)
        self.git("add", ".")
        self.git("commit", "-m", "upstream")
        sha = self.git("rev-parse", "HEAD")
        self.git("checkout", "s390x")
        return sha

    def test_merge_preserves_history_without_importing_workflows(self):
        sha = self.upstream(".github/workflows/evil.yml", "untrusted\n")
        merged = ci.merge_upstream(self.repo, sha)
        self.assertNotEqual(merged, self.trusted)
        self.assertFalse((self.repo / ".github/workflows/evil.yml").exists())
        self.assertEqual((self.repo / ".github/workflows/s390x-build.yml").read_text(), "trusted\n")
        self.git("merge-base", "--is-ancestor", sha, "HEAD")
        self.assertEqual(ci.merge_upstream(self.repo, sha), merged)

    def test_conflict_aborts_and_leaves_trusted_branch_untouched(self):
        (self.repo / "app.py").write_text("downstream\n")
        self.git("add", ".")
        self.git("commit", "-m", "downstream")
        before = self.git("rev-parse", "HEAD")
        sha = self.upstream("app.py", "upstream\n")
        with self.assertRaises(RuntimeError):
            ci.merge_upstream(self.repo, sha)
        self.assertEqual(before, self.git("rev-parse", "HEAD"))
        self.assertEqual(self.git("status", "--porcelain"), "")

    def test_upstream_cannot_replace_recipe(self):
        sha = self.upstream("scripts/s390x/evil.py", "print('evil')\n")
        with self.assertRaises(ValueError):
            ci.merge_upstream(self.repo, sha)
        self.assertEqual(self.git("rev-parse", "HEAD"), self.trusted)


if __name__ == "__main__":
    unittest.main()
