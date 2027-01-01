#!/usr/bin/env python3
"""Fails (exit 1) if a release package contains firmware-derived data.

Usage: python3 tools/release/check_release_zip.py PACKAGE [PACKAGE...]
PACKAGE is a .zip, a .tar.gz/.tgz/.tar, or a directory (e.g. dist/IDEmu-windows-x64 before it is compressed).

Release assets may hold code and GPL binaries only. Everything built from the user's own PSdZData/SWFL files
(see .gitignore: environments/, cic/, mgu7/, mgu22/, packages) must never ship.
Only whole path components are matched, so idemu/mgu7.py (code) is fine and a directory called mgu7/ is not.
"""
import os
import sys
import tarfile
import zipfile

# directory names that only exist as firmware-derived data; matched as a whole path component at any depth
FORBIDDEN_DIRS = {'mgu7', 'mgu22', 'cic', 'environments', 'packages', 'psdzdata', 'swfl', 'cache', 'mapcache'}
# firmware / disk-image / snapshot extensions
FORBIDDEN_EXT = ('.swfl', '.img', '.qcow2', '.qcow', '.vmdk', '.vdi', '.ifs', '.sqfs', '.squashfs', '.ubi', '.ubifs', '.vmstate', '.snapshot')
FORBIDDEN_NAMES = {'shim.img', 'snapshot', 'settings.json'}
# src/cic, src/mgu22... hold our own code: allowed there, and only for source files (or the directory entry itself)
SOURCE_ROOTS = ('src', 'tools')
SOURCE_EXT = ('.c', '.h', '.py', '.sh', '.md', '.map', '.inc')
# not blocking by default (the repo ignores it as a "decompiled shader dump"): reported as a warning, fatal with --strict
SUSPECT_PARTS = (('bin', 'glsl'), ('bin', 'shader_index.txt'))


def members(path):
    if os.path.isdir(path):
        for root, dirs, files in os.walk(path):
            for n in [d + '/' for d in dirs] + files:
                yield os.path.relpath(os.path.join(root, n), path).replace(os.sep, '/') + ('/' if n.endswith('/') else '')
    elif zipfile.is_zipfile(path):
        with zipfile.ZipFile(path) as z:
            yield from z.namelist()
    elif tarfile.is_tarfile(path):
        with tarfile.open(path) as t:
            for m in t.getmembers():
                yield m.name + ('/' if m.isdir() else '')
    else:
        raise SystemExit('%s: not a zip, tar or directory' % path)


def parts_of(name):
    ps = [p for p in name.replace('\\', '/').split('/') if p and p != '.']
    return ps


def classify(name):
    """Return ('bad'|'warn', why) or None."""
    ps = [p.lower() for p in parts_of(name)]
    if not ps:
        return None
    for i, p in enumerate(ps):
        if p in FORBIDDEN_DIRS and not own_source(ps, i, name.endswith('/')):       # as a directory component (or a bare entry of that name) anywhere in the path
            return 'bad', 'path component %r' % p
    base = ps[-1]
    if base in FORBIDDEN_NAMES:
        return 'bad', 'file %r' % base
    if base.endswith(FORBIDDEN_EXT):
        return 'bad', 'extension %s' % os.path.splitext(base)[1]
    for sus in SUSPECT_PARTS:
        for i in range(len(ps) - len(sus) + 1):
            if tuple(ps[i:i + len(sus)]) == sus:
                return 'warn', 'decompiled shader dump (%s)' % '/'.join(sus)
    return None


def own_source(ps, i, is_dir):
    """True for <package>/src/<name>/... or src/<name>/... when the entry is a directory or a source file."""
    return 1 <= i <= 2 and ps[i - 1] in SOURCE_ROOTS and (is_dir or ps[-1].endswith(SOURCE_EXT))


def check(path):
    bad, warn = [], []
    for n in members(path):
        r = classify(n)
        if r:
            (bad if r[0] == 'bad' else warn).append((n, r[1]))
    return bad, warn


def main(argv):
    strict = '--strict' in argv
    paths = [a for a in argv if not a.startswith('--')]
    if not paths:
        print(__doc__); return 2
    rc = 0
    for p in paths:
        bad, warn = check(p)
        for n, why in warn:
            print('WARN  %s: %s [%s]' % (p, n, why))
        for n, why in bad:
            print('FAIL  %s: %s [%s]' % (p, n, why))
        if bad or (strict and warn):
            rc = 1
            print('%s: FIRMWARE-DERIVED DATA FOUND (%d)' % (p, len(bad) + (len(warn) if strict else 0)))
        else:
            print('%s: ok' % p)
    return rc


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
