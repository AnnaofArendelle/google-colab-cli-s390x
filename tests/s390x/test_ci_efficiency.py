"""Tests for narrow IPC exchange extraction and independent native identity."""
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import tarfile
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location('ipc_ci', ROOT / 'scripts/s390x/ci.py')
ci = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ci)


class EfficiencyTests(unittest.TestCase):
    def test_release_lookup_finds_untagged_draft_on_later_page(self):
        draft = {'id':123, 'tag_name':'snapshot', 'draft':True}
        with patch.object(ci, 'api', side_effect=[None, [{'tag_name':'other'}] * 100, [draft]]) as api:
            self.assertEqual(ci.lookup_release('owner/repo', 'snapshot'), draft)
            self.assertEqual(api.call_args_list[-1].args[0], 'repos/owner/repo/releases?per_page=100&page=2')

    def test_release_lookup_returns_absent_only_after_empty_list(self):
        with patch.object(ci, 'api', side_effect=[None, []]):
            self.assertIsNone(ci.lookup_release('owner/repo', 'missing'))

    def test_release_lookup_preserves_network_and_permission_errors(self):
        for responses in ([RuntimeError('502')], [None, RuntimeError('403')]):
            with self.subTest(responses=responses), patch.object(ci, 'api', side_effect=responses):
                with self.assertRaises(RuntimeError):
                    ci.lookup_release('owner/repo', 'snapshot')

    def test_publisher_reuses_draft_without_recreating_release(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / 'BUILD-INFO.md').write_text('notes')
            draft = {'id':123, 'tag_name':'snapshot', 'draft':True, 'assets':[{'name':'BUILD-INFO.md'}]}
            with patch.object(ci, 'verify_bundle'), patch.object(ci, 'lookup_release', return_value=draft) as lookup, patch.object(ci.subprocess, 'run') as run, patch.dict(ci.os.environ, {'GITHUB_REPOSITORY':'owner/repo', 'GITHUB_SHA':'a'*40}):
                ci.publish(root, 'a'*40, 'b'*64)
                self.assertEqual(lookup.call_count, 2)
                self.assertNotIn('create', [call.args[0][2] for call in run.call_args_list])
                self.assertEqual(run.call_args_list[-1].args[0][-3:], ['--draft=false', '--prerelease=false', '--latest'])

    def test_native_identity_ignores_cli_docs_and_test_edits(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for name in ci.NATIVE_RECIPE_FILES:
                path = root / 'scripts/s390x' / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(name)
            before = ci.native_recipe_hash(root)
            (root / 'scripts/s390x/build_bundle.py').write_text('CLI-only edit')
            (root / 'README.md').write_text('docs')
            self.assertEqual(before, ci.native_recipe_hash(root))
            (root / 'scripts/s390x/build_native.sh').write_text('native edit')
            self.assertNotEqual(before, ci.native_recipe_hash(root))

    def test_seal_native_records_independent_identity(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            recipe = root / 'recipe'
            for name in ci.NATIVE_RECIPE_FILES:
                path = recipe / 'scripts/s390x' / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(name)
            output = root / 'native'
            output.mkdir()
            (output / 'native-1-cp312-cp312-linux_s390x.whl').write_bytes(b'native')
            (output / 'wheel-inventory.json').write_text('[]')
            (output / 'native-manifest.json').write_text('{"architecture":"s390x"}')
            ci.seal_native(output, recipe)
            manifest = json.loads((output / 'native-manifest.json').read_text())
            self.assertEqual(manifest['native_recipe_hash'], ci.native_recipe_hash(recipe))
            ci.verify_cache(output)

    def test_verify_native_rejects_partial_bootstrap(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            identity = 'a' * 64
            (root / 'native-manifest.json').write_text(json.dumps({'architecture':'s390x', 'native_recipe_hash':identity, 'complete':False}))
            (root / 'wheel-inventory.json').write_text('[]')
            with patch.object(ci, 'verify_cache'):
                with self.assertRaises(ValueError):
                    ci.verify_native(root, identity)
            (root / 'native-manifest.json').write_text(json.dumps({'architecture':'s390x', 'native_recipe_hash':identity, 'complete':True}))
            with patch.object(ci, 'verify_cache'):
                with self.assertRaises(ValueError):
                    ci.verify_native(root, identity)

    def test_restore_missing_bootstrap_does_not_build_or_create_files(self):
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / 'cache'
            with patch.dict(ci.os.environ, {'GITHUB_REPOSITORY':'AnnaofArendelle/google-colab-cli-s390x'}), patch.object(ci, 'api', return_value=None):
                self.assertFalse(ci.restore_native(target, 'a' * 64))
                self.assertFalse(target.exists())

    def test_ipc_exchange_requires_exact_payload_and_hash(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            archive = root / 'response.tar.gz'
            with tarfile.open(archive, 'w:gz') as bundle:
                for name in ('fixture.arrow', 'fixture.json', 'response.arrow', 'response.json'):
                    value = b'fixture'
                    item = tarfile.TarInfo(name)
                    item.size = len(value)
                    bundle.addfile(item, io.BytesIO(value))
            ci.extract_ipc_exchange(archive, root / 'exchange', ci.file_hash(archive))
            self.assertEqual(len(list((root / 'exchange').iterdir())), 4)
            with self.assertRaises(ValueError):
                ci.extract_ipc_exchange(archive, root / 'other', '0' * 64)

    def test_ipc_exchange_rejects_extra_payload(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            archive = root / 'response.tar.gz'
            with tarfile.open(archive, 'w:gz') as bundle:
                item = tarfile.TarInfo('../escape')
                bundle.addfile(item, io.BytesIO())
            with self.assertRaises(ValueError):
                ci.extract_ipc_exchange(archive, root / 'exchange', ci.file_hash(archive))


if __name__ == '__main__':
    unittest.main()
