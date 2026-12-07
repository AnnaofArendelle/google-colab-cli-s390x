#!/usr/bin/env python3
"""Run unchanged upstream tests with one explicit headless keyring test fixture."""
from pathlib import Path
import sys
from unittest.mock import patch

import pytest


class HeadlessKeyringFixture:
    @pytest.fixture(autouse=True)
    def isolate_secretservice_spec_priority(self, request):
        """Avoid real D-Bus discovery while unittest.mock inspects a backend spec.

        The upstream timeout test mocks secretstorage after creating MagicMock.
        Python 3.12 inspects class descriptors during spec construction, so the
        priority descriptor contacts the real desktop service before that mock.
        Only this descriptor in this one test is normalized; timeout, locking,
        deletion behavior and all production code remain unchanged.
        """
        if request.node.nodeid.endswith("::test_clear_oauth_token_timeout_does_not_delete_after_timeout"):
            from keyring.backends import SecretService
            with patch.object(SecretService.Keyring, "priority", 1.0):
                yield
        else:
            yield


def main():
    if len(sys.argv) != 2 or not Path(sys.argv[1]).is_dir():
        raise SystemExit("usage: run_upstream_tests.py path/to/upstream/tests")
    return pytest.main(["-q", "-p", "no:cacheprovider", str(Path(sys.argv[1]).resolve())], plugins=[HeadlessKeyringFixture()])


if __name__ == "__main__":
    raise SystemExit(main())
