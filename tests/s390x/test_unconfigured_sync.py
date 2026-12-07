"""Exercise source synchronization on an unconfigured CI checkout."""
import importlib.util
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location('sync_ci', ROOT / 'scripts/s390x/ci.py')
ci = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ci)


class UnconfiguredSyncTests(unittest.TestCase):
    def test_merge_without_local_or_global_committer_identity(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            env = {**ci.os.environ, 'GIT_CONFIG_GLOBAL': '/dev/null', 'GIT_CONFIG_NOSYSTEM': '1'}
            def git(*args):
                return subprocess.check_output(['git', '-c', 'user.name=Fixture', '-c', 'user.email=fixture@example.invalid', *args], cwd=root, env=env, text=True).strip()
            git('init', '-q', '-b', 'main')
            (root / 'source.py').write_text('base\n')
            git('add', '.')
            git('commit', '-qm', 'base')
            git('switch', '-qc', 's390x')
            (root / 'downstream.txt').write_text('recipe\n')
            git('add', '.')
            git('commit', '-qm', 'downstream')
            git('switch', '-q', 'main')
            (root / 'source.py').write_text('new official source\n')
            git('add', '.')
            git('commit', '-qm', 'official')
            sha = git('rev-parse', 'HEAD')
            git('switch', '-q', 's390x')
            from unittest.mock import patch
            with patch.dict(ci.os.environ, env):
                merged = ci.merge_upstream(root, sha)
            self.assertEqual(git('rev-parse', 'HEAD'), merged)
            self.assertEqual((root / 'source.py').read_text(), 'new official source\n')
            git('merge-base', '--is-ancestor', sha, merged)


if __name__ == '__main__':
    unittest.main()
