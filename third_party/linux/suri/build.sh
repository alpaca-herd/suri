#!/bin/bash
# Builds the kernel for the machine inside the font: Image.xz and System.map.xz in this folder.
#   build.sh SOURCE OUT
# SOURCE is linux-7.3.9-suri.tar.xz unpacked, or the official release 7.3.9 with suri.patch applied.
# Needs clang, lld, llvm, make, flex, bison, bc, perl and python. The same versions give the same bytes.
set -eu
here=$(cd "$(dirname "$0")" && pwd)
source=$(cd "$1" && pwd)
mkdir -p "$2"
out=$(cd "$2" && pwd)
make() {
    command make -s -C "$source" O="$out" ARCH=arm LLVM=1 KBUILD_BUILD_USER=suri KBUILD_BUILD_HOST=font KBUILD_BUILD_VERSION=1 \
        KBUILD_BUILD_TIMESTAMP="Mon Dec 28 00:00:00 UTC 2026" "$@"
}
make allnoconfig
(cd "$source" && scripts/kconfig/merge_config.sh -m -O "$out" "$out/.config" "$here/config" >/dev/null)
make olddefconfig
make -j"${JOBS:-$(nproc)}" vmlinux
llvm-objcopy -O binary "$out/vmlinux" "$out/Image"
xz -9e -c "$out/Image" > "$here/Image.xz"
xz -9e -c "$out/System.map" > "$here/System.map.xz"
echo "$(sha256sum < "$out/Image" | cut -c1-64)  Image"
