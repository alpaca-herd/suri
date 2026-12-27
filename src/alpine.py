"""Extract reproducible offline inputs. Only the build/test side reads these files."""
import argparse
import gzip
import hashlib
from io import BytesIO
import json
from pathlib import Path
import shutil
import tarfile
import urllib.request

from elftools.elf.elffile import ELFFile

from engine import ROOT, digest, save_json

CACHE = ROOT / ".cache"
FIXTURE = ROOT / "data/alpine-rv64.json"
BASE = "https://dl-cdn.alpinelinux.org/alpine/v3.25/releases/"
PACKAGES = {
    "rootfs": ("alpine-minirootfs-3.25.1-riscv64.tar.gz",
               "a063c755016f21902d3fee36674737e9dffd2008b610eeefe59221512c93cd72"),
    "uboot": ("alpine-uboot-3.25.1-riscv64.tar.gz",
              "a519e21b9722bad6d67490806fd30421228fa4150350b437162778988d77a4a4"),
    "armhf": ("alpine-minirootfs-3.25.1-armhf.tar.gz",
              "f121bcc576fe79dbf215102fbf329b199cc3e82d05e21de1e09618adff80ae30"),
}
MUSL = "4fdd77eccfb6019bf4f36e3efb25e73b165a6648aeef66f2d890959198914123"
IMAGE = "0b01f5da499cbd7991168cd5c49e8cadcac139ab829973d625c8b73a6ac9b355"
SYMBOLS = ("isalpha", "isalnum", "isdigit", "isascii", "isupper", "islower",
           "toupper", "tolower", "strcmp", "memcmp")
SEGMENTS = [(0,6),(0x10f8,0x1168)]  # Exact boundaries, including the indirect call.


def require_digest(actual, expected):
    if actual != expected:
        raise ValueError(f"Unexpected file hash: {actual} != {expected}")


def archive(key):
    CACHE.mkdir(exist_ok=True)
    filename, sha = PACKAGES[key]
    path = CACHE / (key+".tgz")
    if not path.exists():
        temp = path.with_suffix(".part")
        arch = filename.rsplit("-", 1)[1].split(".")[0]
        with urllib.request.urlopen(f"{BASE}{arch}/{filename}", timeout=120) as response, temp.open("wb") as out:
            shutil.copyfileobj(response, out)
        require_digest(digest(temp), sha)
        temp.replace(path)
    require_digest(digest(path), sha)
    return tarfile.open(path, "r:gz")


def extract():
    with archive("rootfs") as root:
        musl = root.extractfile("./lib/ld-musl-riscv64.so.1").read()
        release = root.extractfile("./etc/alpine-release").read().decode().strip()
        packages = root.extractfile("./lib/apk/db/installed").read().decode()
        assert "\nP:musl\nV:1.2.6-r7\n" in packages
    require_digest(hashlib.sha256(musl).hexdigest(), MUSL)
    elf = ELFFile(BytesIO(musl))
    assert elf["e_machine"] == "EM_RISCV" and elf.elfclass == 64 and elf.little_endian
    functions = {}
    for name in SYMBOLS:
        sym, = elf.get_section_by_name(".dynsym").get_symbol_by_name(name)
        start, size = sym["st_value"], sym["st_size"]
        offset, = elf.address_offsets(start, size)
        functions[name] = dict(address=start, bytes=musl[offset:offset+size].hex())
    with archive("uboot") as boot:
        image = gzip.decompress(boot.extractfile("./boot/vmlinuz-lts").read())
        symbols = boot.extractfile("./boot/System.map-7.3.9-0-lts").read().decode()
    require_digest(hashlib.sha256(image).hexdigest(), IMAGE)
    assert image[48:53] == b"RISCV"
    mapping = {row.split()[2]:int(row.split()[0], 16) for row in symbols.splitlines()
               if len(row.split()) == 3}
    offsets = {key:mapping[key]-mapping["_start"] for key in (
        "_start", "_start_kernel", "__bss_start", "__bss_stop", "boot_cpu_hartid",
        "setup_vm", "relocate_enable_mmu", "start_kernel")}
    return dict(alpine=release, arch="riscv64", archives={
        k:dict(url=BASE+name, sha256=sha) for k,(name,sha) in PACKAGES.items()},
        musl=dict(version="1.2.6-r7", path="/lib/ld-musl-riscv64.so.1", sha256=MUSL, functions=functions),
        linux=dict(version="7.3.9-0-lts", path="/boot/vmlinuz-lts", image_sha256=IMAGE,
                   image_size=len(image), offsets=offsets,
                   ranges=[dict(offset=a, bytes=image[a:b].hex()) for a,b in SEGMENTS]))


def fixture():
    return json.loads(FIXTURE.read_text())


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--write", action="store_true", help="Regenerate the compact fixture")
    args = parser.parse_args()
    source = extract()
    if args.write:
        save_json(FIXTURE, source)
    if source != fixture():
        raise SystemExit("Input differs from the pinned fixture")
    print("Alpine source verified:", digest(FIXTURE))
