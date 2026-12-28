"""Fetch the source code that must accompany the fonts with pieces of Linux, for a release. See NOTICE.md."""
from hashlib import file_digest
import urllib.request

from alpine import require_digest
from engine import ROOT

FILES = {"linux-7.3.9.tar.xz": ("https://cdn.kernel.org/pub/linux/kernel/v7.x/linux-7.3.9.tar.xz",
                                "0b4e36affa68dcfe85fee4575e1760060fbf5d47b1794d63f9509c1a5dcc34ae")}


def main():
    folder = ROOT / "dist/sources"
    folder.mkdir(parents=True, exist_ok=True)
    for name, (url, sha256) in FILES.items():
        path = folder / name
        if not path.exists():
            part = path.with_suffix(".part")
            with urllib.request.urlopen(url, timeout=120) as response, part.open("wb") as out:
                while block := response.read(1 << 20):
                    out.write(block)
            part.replace(path)
        with path.open("rb") as f:
            require_digest(file_digest(f, "sha256").hexdigest(), sha256)
        print(path.relative_to(ROOT), f"{path.stat().st_size:,} bytes, digest is right")


if __name__ == "__main__":
    main()
