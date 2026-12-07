#!/usr/bin/env python3
"""Normalize only libzmq's cache-line probe when getconf cannot report a number."""
import subprocess
import sys


def query(arguments):
    result = subprocess.run(['/usr/bin/getconf', *arguments], text=True, capture_output=True)
    if arguments == ['LEVEL1_DCACHE_LINESIZE']:
        value = result.stdout.strip()
        if result.returncode == 0 and value.isdecimal() and int(value) > 0:
            return 0, value + '\n', ''
        return 0, '64\n', ''
    return result.returncode, result.stdout, result.stderr


def main():
    code, stdout, stderr = query(sys.argv[1:])
    sys.stdout.write(stdout)
    sys.stderr.write(stderr)
    return code


if __name__ == '__main__':
    raise SystemExit(main())
