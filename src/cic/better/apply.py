"""Apply the Windows CIC delta after the common IDEmu board preparation.

No patch executable is required. Accept only known 11.1.2 inputs, including
previous releases. Validate all targets before writing any of them.
"""
from pathlib import Path
import hashlib
import json
import os
import re
import sys
import tempfile

HERE = Path(__file__).resolve().parent
# Normalized SHA-256 from c71aa98d and 88855c15. Each delta goes straight
# to the current release, and the final hash must match versions.json.
UPGRADES = {
    ("target/sh4/op_helper.c", "1018a969f914cc3b2ac83fd9f14e2d13798283837c5b1b40ec484631a3ca9493"):
        "op_helper.c.parking.patch",
    ("target/sh4/op_helper.c", "278dc073c68aaaba006e00516607281bce3e0e0cc532547572ad9863710a6742"):
        "op_helper.c.span.patch",
}
HUNK = re.compile(r"@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")

def digest(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()

def apply_hunks(source, delta, name):
    lines = source.splitlines(keepends=True)
    patch = delta.splitlines(keepends=True)
    if patch[:2] != [f"--- a/{name}\n", f"+++ b/{name}\n"]:
        raise ValueError(f"wrong target for {name}")
    result = []
    index, pos = 2, 0
    while index < len(patch):
        match = HUNK.fullmatch(patch[index].rstrip("\n"))
        if not match:
            raise ValueError(f"bad hunk header in {name}")
        start, count, new_start, new_count = [int(n or 1) for n in match.groups()]
        start -= int(count != 0)
        new_start -= int(new_count != 0)
        if start < pos or start > len(lines):
            raise ValueError(f"out-of-order hunk in {name}")
        result.extend(lines[pos:start])
        if len(result) != new_start:
            raise ValueError(f"new offset mismatch in {name}")
        pos = start
        index += 1
        while index < len(patch) and not patch[index].startswith("@@"):
            op, line = patch[index][0], patch[index][1:]
            if op not in " +-":
                raise ValueError(f"bad operation in {name}")
            if op != "+":
                if pos >= len(lines) or lines[pos] != line:
                    raise ValueError(f"source mismatch in {name}:{pos+1}")
                pos += 1
            if op != "-":
                result.append(line)
            index += 1
        if pos != start + count or len(result) != new_start + new_count:
            raise ValueError(f"bad hunk size in {name}")
    return "".join(result + lines[pos:])

def prepare(root, bundle=HERE):
    root = Path(root).resolve()
    changes = {}
    manifest = json.loads((bundle / "versions.json").read_text(encoding="ascii"))
    for name, (before, after) in manifest.items():
        path = root / name
        if path.resolve() != path or not path.is_relative_to(root):
            raise ValueError(f"invalid source path {name}")
        old = path.read_text(encoding="utf8")
        fingerprint = digest(old)
        if fingerprint == after:
            continue
        delta = path.name + ".patch" if fingerprint == before else UPGRADES.get((name, fingerprint))
        if not delta:
            raise ValueError(f"{name} changed. Use a fresh QEMU 11.1.2 tree and src/cic/build.sh.")
        patch = (bundle / delta).read_text(encoding="utf8")
        text = apply_hunks(old, patch, name)
        if digest(text) != after:
            raise ValueError(f"invalid result for {name}")
        changes[path] = text
    for path, text in changes.items():
        fd, tmp = tempfile.mkstemp(dir=path.parent)
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(text.encode("utf8"))
            os.chmod(tmp, path.stat().st_mode)
            os.replace(tmp, path)
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)
    return len(changes)

if __name__ == "__main__":
    print(f"CIC Better: {prepare(sys.argv[1])} files updated")
