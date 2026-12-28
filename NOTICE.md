# Origins and licenses

Everything here is © 2026 白鞋油 (professor-lee) under the [MIT License](LICENSE), except the parts below.
`REUSE.toml` says the same in a form that tools can read.

The translators in `src/` contain no code of others. Their output does: a font that runs a program carries
that program, rule by rule, and is a derived work of it.

## Which license applies

1. The MIT License, wherever we are free to choose.
2. Where a part must be under a GPL because of its origin: version 3 of the GPL or AGPL if that origin permits it, for
   example by saying "or any later version".
3. Version 2 only where the origin permits no other. That is the case for both programs below. The `LICENSE` file of BusyBox says that
   version 2 is the only one that it, or a modified version of it, may be distributed under. The `COPYING` file of Linux says
   "version 2 only". Version 3 cannot be combined with either.

At present nothing falls under the second rule. `tests/bootcount.c` is a plugin for QEMU, whose plugin interface is
under version 2 or later, but QEMU as a whole is under version 2. The MIT License fits both, version 3 would not.

## BusyBox: GPL-2.0-only

`fonts/Alpine.ttf`, `fonts/Linux.ttf`, `web/alpine-shell.html` and `web/linux.html` contain BusyBox 1.38.0-r9 of Alpine Linux 3.25.1
for armhf. As a whole they are under the [GNU General Public License, version 2 only](LICENSES/GPL-2.0-only.txt), without any warranty.

The corresponding source code is in this repository:

- `third_party/busybox/busybox-1.38.0.tar.bz2`, as published at <https://busybox.net/downloads/>
- `third_party/busybox/aports/`, Alpine's build recipe, configuration and patches, from
  [commit 670c4c33](https://gitlab.alpinelinux.org/alpine/aports/-/tree/670c4c332e98ff2e88db95867c088c82161d1cf5/main/busybox)
- `src/`, the scripts that turn the program into a font

## Linux: GPL-2.0-only

`fonts/Linux.ttf` and `web/linux.html` contain Linux 7.3.9, compiled for the machine that the font is. So do
`third_party/linux/suri/Image.xz`, the kernel itself, and `System.map.xz`, its table of names. The corresponding source code is in this
repository:

- `third_party/linux/linux-7.3.9-suri.tar.xz`, all files that the compiler reads for this kernel, with our changes, and everything that
  controls the build. `src/sources.py` made the selection from the [official release](https://cdn.kernel.org/pub/linux/kernel/v7.x/linux-7.3.9.tar.xz).
- `third_party/linux/suri/`, the same changes as a patch, the configuration and the build script. With the same versions of clang and lld
  it gives the same `Image`, byte for byte.

These files contain pieces of the kernel 7.3.9-0-lts of Alpine Linux 3.25.1 for riscv64, from its entry point to the check
of the device tree:

- `fonts/KernelEntry.ttf`, `fonts/EarlyBoot.ttf` and `web/alpine.html`
- `data/alpine-rv64.json` and `data/alpine-fdt.json`

The corresponding source code is in this repository:

- `third_party/linux/linux-7.3.9-entry.tar.xz`, all files of the [official release](https://cdn.kernel.org/pub/linux/kernel/v7.x/linux-7.3.9.tar.xz)
  that the compiler reads for these functions, and everything that controls the build. The whole release has 150 MB.
  `src/sources.py` made the selection. Built from it, the functions have the same machine code as from the whole release.
- `third_party/linux/aports/`, Alpine's build recipe, configuration and patches of
  [v3.25.1](https://gitlab.alpinelinux.org/alpine/aports/-/tree/v3.25.1/main/linux-lts)

## musl: MIT

`fonts/Alpine.ttf`, `fonts/Linux.ttf`, `web/alpine-shell.html`, `web/linux.html`, `fonts/MuslRV.ttf`, `web/alpine.html` and
`data/alpine-rv64.json` contain machine code of musl 1.2.6-r7 from Alpine Linux 3.25.1. See [its copyright notice](third_party/musl/COPYRIGHT).

## CP/M: grant by DRDOS, Inc.

`fonts/CPM.ttf` and `web/cpm.html` contain the CCP and the BDOS of CP/M 2.2, © 1979 Digital Research, under
[the grant of 7 July 2022](LICENSES/LicenseRef-CPM.txt).

## Names

Alpine Linux, BusyBox, Linux, CP/M and the names of the browsers belong to their owners. This project is not affiliated
with any of them.
