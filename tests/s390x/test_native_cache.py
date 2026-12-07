"""Test component-scoped identities and fail-closed native cache reuse."""
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
import zipfile

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location('native_cache', ROOT / 'scripts/s390x/native_cache.py')
cache = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cache)


class NativeCacheTests(unittest.TestCase):
    def test_component_identity_ignores_unrelated_source_and_recipe(self):
        sources = {'numpy': {'sha256': 'a'}, 'pandas': {'sha256': 'b'}}
        first = cache.component_identity('numpy', sources, 'numpy recipe', {'abi': 'cp312'}, {})
        sources['pandas']['sha256'] = 'changed'
        self.assertEqual(first, cache.component_identity('numpy', sources, 'numpy recipe', {'abi': 'cp312'}, {}))
        self.assertNotEqual(first, cache.component_identity('numpy', sources, 'new numpy recipe', {'abi': 'cp312'}, {}))
        self.assertNotEqual(first, cache.component_identity('numpy', sources, 'numpy recipe', {'abi': 'cp313'}, {}))

    def test_dependency_identity_invalidates_pandas(self):
        sources = {'numpy': {'sha256': 'a'}, 'pandas': {'sha256': 'b'}}
        self.assertNotEqual(cache.component_identity('pandas', sources, 'r', {}, {'numpy': 'a'}), cache.component_identity('pandas', sources, 'r', {}, {'numpy': 'b'}))

    def stage(self, root):
        stage = root / 'stage'
        stage.mkdir()
        with zipfile.ZipFile(stage / 'numpy-1.26.4-cp312-cp312-linux_s390x.whl', 'w') as archive:
            archive.writestr('numpy-1.26.4.dist-info/METADATA', 'Name: numpy\nVersion: 1.26.4\n')
        (stage / 'licenses.tar.gz').write_bytes(b'license material')
        return stage

    def test_store_load_then_corruption_is_rejected(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            identity = {'component': 'numpy', 'key': 'a' * 64}
            stage = self.stage(root)
            entry = cache.save_component(root / 'cache', identity, stage)
            self.assertEqual(cache.load_component(root / 'cache', identity), entry)
            (entry / 'numpy-1.26.4-cp312-cp312-linux_s390x.whl').write_bytes(b'changed')
            with self.assertRaises(ValueError):
                cache.load_component(root / 'cache', identity)

    def test_tuple_toolchain_identity_survives_json_cache_roundtrip(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            identity = cache.component_identity('numpy', {'numpy': {'sha256': 'a'}}, 'recipe', {'libc': ('glibc', '2.39'), 'tools': ('pip==26.3',)}, {})
            entry = cache.save_component(root / 'cache', identity, self.stage(root))
            self.assertEqual(cache.load_component(root / 'cache', identity), entry)

    def test_missing_cache_does_not_import_external_wheels(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            self.stage(root)
            self.assertIsNone(cache.load_component(root / 'cache', {'component': 'numpy', 'key': 'b' * 64}))

    def test_recipe_function_is_component_scoped(self):
        text = 'build_numpy() {\n echo numpy\n}\n\nbuild_pandas() {\n echo pandas\n}\n'
        self.assertEqual(cache.recipe_function(text, 'numpy'), 'build_numpy() {\n echo numpy\n}')
        self.assertNotIn('pandas', cache.recipe_function(text, 'numpy'))


if __name__ == '__main__':
    unittest.main()
