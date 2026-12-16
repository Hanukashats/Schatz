"""Child only. Restrict the native compiler to its private job, loader and executable."""

import ctypes as c
import os
import platform
import resource
import sys
from pathlib import Path


class Rule(c.Structure):
    _layout_ = "ms"
    _pack_ = 1
    _fields_ = [("access", c.c_uint64), ("parent", c.c_int32)]


def restrict(binary):
    if platform.machine() != "x86_64" or os.getuid() == 0:
        raise OSError("unsupported execution context")
    libc = c.CDLL(None, use_errno=True)
    syscall = libc.syscall
    # Landlock v3 adds truncate. Handle all filesystem rights up through that ABI.
    if syscall(444, None, 0, 1) < 3 or libc.prctl(38, 1, 0, 0, 0):
        raise OSError("sandbox unavailable")
    mask = c.c_uint64((1 << 15) - 1)
    rules = syscall(444, c.byref(mask), 8, 0)
    if rules < 0:
        raise OSError("ruleset unavailable")
    execute, write, read, listing, regular, truncate = 1, 2, 4, 8, 256, 16384
    paths = [
        (binary, read | execute),
        ("/lib/x86_64-linux-gnu", read | listing),
        ("/lib64", read | listing),
        ("/etc/ld.so.cache", read),
        ("/lib64/ld-linux-x86-64.so.2", read | execute),
        (".", read | write | listing | regular | truncate),
    ]
    for path, permissions in paths:
        fd = os.open(path, os.O_PATH | os.O_CLOEXEC)
        rule = Rule(permissions, fd)
        try:
            if syscall(445, rules, 1, c.byref(rule), 0):
                raise OSError("path restriction unavailable")
        finally:
            os.close(fd)
    if syscall(446, rules, 0):
        raise OSError("restriction failed")
    os.close(rules)


def main():
    binary = sys.argv[1]
    if binary not in ("/engines/sculta", "/engines/sculpta") or Path.cwd().parent != Path("/jobs"):
        return 126
    for k, n in [
        (resource.RLIMIT_AS, 490 << 20),
        (resource.RLIMIT_CPU, 16),
        (resource.RLIMIT_FSIZE, 24 << 20),
        (resource.RLIMIT_NOFILE, 48),
        (resource.RLIMIT_CORE, 0),
    ]:
        resource.setrlimit(k, (n, n))
    try:
        restrict(binary)
        os.execve(binary, sys.argv[1:], {"RAYON_NUM_THREADS": "1", "LANG": "C.UTF-8", "HOME": "."})
    except OSError:
        return 126


if __name__ == "__main__":
    sys.exit(main())
