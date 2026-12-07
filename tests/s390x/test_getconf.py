"""Regression tests for the libzmq getconf query under QEMU."""
import importlib.util
from pathlib import Path
import subprocess
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location('getconf_adapter', ROOT / 'scripts/s390x/getconf_adapter.py')
adapter = importlib.util.module_from_spec(spec)
spec.loader.exec_module(adapter)


class GetconfTests(unittest.TestCase):
    def test_cacheline_valid_number_is_preserved(self):
        with patch.object(adapter.subprocess, 'run', return_value=subprocess.CompletedProcess([], 0, '256\n', '')):
            self.assertEqual(adapter.query(['LEVEL1_DCACHE_LINESIZE']), (0, '256\n', ''))

    def test_undefined_or_failed_query_uses_upstream_fallback(self):
        for status, value in ((0, 'undefined\n'), (0, ''), (0, '0\n'), (1, '')):
            with self.subTest(value=value), patch.object(adapter.subprocess, 'run', return_value=subprocess.CompletedProcess([], status, value, '')):
                self.assertEqual(adapter.query(['LEVEL1_DCACHE_LINESIZE']), (0, '64\n', ''))

    def test_unrelated_getconf_queries_are_unchanged(self):
        with patch.object(adapter.subprocess, 'run', return_value=subprocess.CompletedProcess([], 1, 'original', 'original error')):
            self.assertEqual(adapter.query(['UNKNOWN']), (1, 'original', 'original error'))


if __name__ == '__main__':
    unittest.main()
