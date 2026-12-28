"""Pack the part of a Linux source tree that a build really used.

A font with pieces of Linux must come with their source code, see NOTICE.md. The whole tree takes
150 MB, too much for this repository. The compiler has noted every file that it read. Those
files, plus everything that controls the build, are enough to build the same objects again.

  python src/sources.py TREE BUILD OUT.tar.xz [object ...]     without objects: everything in BUILD
"""
import io
import lzma
from pathlib import Path
import re
import sys
import tarfile

# What the build system reads besides the files that the compiler names.
CONTROL = re.compile(r"(^|/)(Kconfig|Makefile|Kbuild)[^/]*$|^(scripts|LICENSES|usr|tools/(include|build|scripts|lib|bpf/resolve_btfids))/"
                     r"|^(COPYING|CREDITS)$|^include/linux/(compiler|kconfig|hidden)[^/]*\.h$|^include/(uapi/)?asm-generic/")
# In these folders, also every file that is neither code nor text: linker scripts, tables, generators.
CORE = "block|certs|crypto|fs|init|io_uring|ipc|kernel|lib|mm|net|security"
PLAIN = {".c", ".h", ".S", ".rs", ".rst", ".txt", ".xml", ".json", ".yml", ".dts", ".dtsi", ".dtso", ".o", ".a", ".cmd"}
WHEN = 1767139200                   # a fixed time, so that the same input gives the same bytes


def used(tree, build, objects=()):
    """Files of the tree that the compiler read for these objects."""
    tree, build = tree.resolve(), build.resolve()
    records = [build / Path(o).parent / f".{Path(o).name}.cmd" for o in objects] or build.rglob(".*.cmd")
    out = set()
    for record in records:
        for word in re.findall(r"[^\s\\()$]+\.(?:c|h|S|s|dts|dtsi|lds|inc|tbl|sh|awk|pl|txt)\b", record.read_text(errors="replace")):
            path = (build / word).resolve()
            if path.is_relative_to(tree) and path.is_file():
                out.add(str(path.relative_to(tree)))
    return out


def pack(tree, build, target, objects, arch):
    tree = Path(tree)
    names = used(tree, Path(build), objects)
    count = len(names)
    core = re.compile(rf"^({CORE}|arch/{arch})/")
    for path in tree.rglob("*"):
        name = str(path.relative_to(tree))
        if path.is_file() and (CONTROL.search(name) and path.suffix not in (".o", ".a", ".cmd") or core.search(name) and path.suffix not in PLAIN):
            names.add(name)
        if re.match(rf"arch/{arch}/(tools|include)/", name) and path.is_file():
            names.add(name)
    raw = io.BytesIO()
    with tarfile.open(fileobj=raw, mode="w", format=tarfile.PAX_FORMAT) as tar:
        for name in sorted(names):
            path = tree / name
            info = tar.gettarinfo(path, f"linux/{name}")
            info.uid = info.gid = 0
            info.uname = info.gname = "root"
            info.mtime = WHEN
            info.mode = 0o755 if info.mode & 0o100 else 0o644
            if info.issym() or info.islnk():
                tar.addfile(info)
            else:
                with path.open("rb") as f:
                    tar.addfile(info, f)
    Path(target).write_bytes(lzma.compress(raw.getvalue(), preset=9 | lzma.PRESET_EXTREME))
    print(f"{count:,} files read by the compiler, {len(names):,} packed, {raw.tell() / 1e6:.1f} MB, compressed {Path(target).stat().st_size / 1e6:.2f} MB")


if __name__ == "__main__":
    tree, build, target, *objects = sys.argv[1:]
    pack(tree, build, target, objects, re.search(r"^CONFIG_(RISCV|ARM)=y", (Path(build) / ".config").read_text(), re.M)[1].lower())
