"""Verify source bytes and run offline tests. Python 3.10+, standard library only."""
import hashlib
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
EXPECTED = set(
    ".gitattributes .gitignore README.md PROMPT.txt ROOM.md WORKSPACE.md "
    "START.txt START-ROOM.ps1 settings.py memory.py deploy.py brief.py bind.py "
    "inbox.py owner.py room.py test_bridge.py test_deploy.py test_status.py verify.py".split()
)


def verify():
    remaining = EXPECTED.copy()
    for line in (ROOT / "SHA256SUMS.txt").read_text(encoding="ascii").splitlines():
        expected, separator, name = line.partition("  ")
        if not separator or name not in remaining:
            raise SystemExit("Unexpected checksum entry")
        source = ROOT / name
        if source.is_symlink() or source.resolve() != source:
            raise SystemExit(f"Unexpected link at {name}")
        if hashlib.sha256(source.read_bytes()).hexdigest() != expected:
            raise SystemExit(f"Checksum mismatch for {name}")
        remaining.remove(name)
    if remaining:
        raise SystemExit(f"Missing checksums for {sorted(remaining)}")
    print("Release manifest verified", flush=True)
    for test in ("test_status.py", "test_bridge.py", "test_deploy.py"):
        subprocess.run([sys.executable, "-I", "-B", str(ROOT / test)], cwd=ROOT,
                       timeout=120, check=True)


if __name__ == "__main__":
    if sys.version_info < (3, 10):
        raise SystemExit("Python 3.10 or newer is required.")
    verify()
