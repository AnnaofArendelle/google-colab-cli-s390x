"""Tests for narrow IPC exchange extraction and independent native identity."""
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import tarfile
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location('ipc_ci', ROOT / 'scripts/s390x/ci.py')
ci = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ci)


class EfficiencyTests(unittest.TestCase):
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
