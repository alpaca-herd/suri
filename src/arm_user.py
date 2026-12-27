"""Reference machine: official Alpine armhf busybox + musl in user mode, without a kernel.

Unicorn executes the unmodified ARM machine code. This file plays the part of the kernel:
it maps the two ELF files, builds the initial stack and answers system calls. It is the
independent oracle for the font machine and is never part of what the font runs on.
"""
from collections import Counter
from dataclasses import dataclass, field
import struct

from elftools.elf.elffile import ELFFile
from unicorn import (Uc, UC_ARCH_ARM, UC_HOOK_CODE, UC_HOOK_INTR, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE,
                     UC_HOOK_MEM_INVALID, UC_MEM_WRITE, UC_MODE_ARM)
import unicorn.arm_const as uc

from alpine import archive
from engine import ROOT

ROOTFS = ROOT / ".cache/arch/armhf"
BUSYBOX, MUSL = ROOTFS / "bin/busybox", ROOTFS / "lib/ld-musl-armhf.so.1"
for _file in (BUSYBOX, MUSL):
    if not _file.exists():          # from the official release, whose checksum is in alpine.py
        _file.parent.mkdir(parents=True, exist_ok=True)
        with archive("armhf") as _root:
            _file.write_bytes(_root.extractfile(f"./{_file.relative_to(ROOTFS)}").read())
# Low, compact addresses. Any page-aligned choice is a legal position for a PIE.
EXE_BASE, LDSO_BASE = 0x10000, 0x200000
MMAP_BASE, STACK_TOP, STACK_SIZE = 0x300000, 0x400000, 0x20000
PAGE = 4096
REGS = [getattr(uc, f"UC_ARM_REG_R{i}") for i in range(13)] + [uc.UC_ARM_REG_SP, uc.UC_ARM_REG_LR, uc.UC_ARM_REG_PC]
HWCAP_TLS = 1 << 15

ENOENT, EBADF, EINVAL, ENOTTY, ENOSYS = 2, 9, 22, 25, 38
CALLS = {1: "exit", 3: "read", 4: "write", 5: "open", 6: "close", 20: "getpid", 33: "access", 45: "brk",
         54: "ioctl", 64: "getppid", 65: "getpgrp", 91: "munmap", 122: "uname", 125: "mprotect",
         146: "writev", 173: "rt_sigreturn", 174: "rt_sigaction", 175: "rt_sigprocmask", 183: "getcwd",
         192: "mmap2", 195: "stat64", 196: "lstat64", 197: "fstat64", 199: "getuid32", 200: "getgid32",
         201: "geteuid32", 202: "getegid32", 205: "getgroups32", 220: "madvise", 221: "fcntl64",
         224: "gettid", 248: "exit_group", 256: "set_tid_address", 322: "openat", 403: "clock_gettime64",
         0xf0005: "set_tls"}


class Exit(Exception):
    pass


@dataclass
class Image:
    path: object
    base: int
    segments: list = field(default_factory=list)

    def __post_init__(self):
        self.raw = self.path.read_bytes()
        with self.path.open("rb") as f:
            elf = ELFFile(f)
            assert elf["e_machine"] == "EM_ARM" and elf["e_type"] == "ET_DYN"
            self.entry = self.base + elf["e_entry"]
            self.phdr = self.base + elf["e_phoff"]
            self.phnum, self.phent = elf["e_phnum"], elf["e_phentsize"]
            for seg in elf.iter_segments():
                if seg["p_type"] == "PT_LOAD":
                    self.segments.append((self.base + seg["p_vaddr"], seg.data(), seg["p_memsz"], seg["p_flags"]))
            table = elf.get_section_by_name(".dynsym")
            self.symbols = {s.name: self.base + s["st_value"] for s in table.iter_symbols()
                            if s["st_value"] and s.name}
            self.sections = {s.name: (self.base + s["sh_addr"], s["sh_size"]) for s in elf.iter_sections()
                             if s["sh_addr"]}
        self.end = max(a + size for a, _, size, _ in self.segments)


class Process:
    """One process image. `stdin` is the whole standard input. There is no file system."""
    def __init__(self, argv, stdin=b"", env=("PATH=/bin",)):
        self.exe, self.ldso = Image(BUSYBOX, EXE_BASE), Image(MUSL, LDSO_BASE)
        self.stdin, self.at, self.out = stdin, 0, bytearray()
        self.log, self.unknown, self.status = [], Counter(), None
        self.uc = Uc(UC_ARCH_ARM, UC_MODE_ARM)
        self.uc.ctl_set_cpu_model(uc.UC_CPU_ARM_CORTEX_A7)  # armhf code plus the v7 barriers musl picks
        self.uc.mem_map(0, STACK_TOP)
        for image in (self.exe, self.ldso):
            for addr, data, _, _ in image.segments:
                self.uc.mem_write(addr, data)
        self.brk0 = self.brk = -(-self.exe.end // PAGE) * PAGE
        self.mmap_top = MMAP_BASE
        self.regions = [("exe", EXE_BASE, self.exe.end), ("heap", self.brk0, LDSO_BASE),
                        ("libc", LDSO_BASE, self.ldso.end), ("mmap", MMAP_BASE, STACK_TOP - STACK_SIZE),
                        ("stack", STACK_TOP - STACK_SIZE, STACK_TOP)]
        # VFP is only touched by a few printf paths, but must not fault.
        self.uc.reg_write(uc.UC_ARM_REG_C1_C0_2, self.uc.reg_read(uc.UC_ARM_REG_C1_C0_2) | (0xf << 20))
        self.uc.reg_write(uc.UC_ARM_REG_FPEXC, 0x40000000)
        self.setup(argv, env)
        self.uc.hook_add(UC_HOOK_INTR, self.syscall)
        self.uc.hook_add(UC_HOOK_MEM_INVALID, self.fault)

    def setup(self, argv, env):
        top = STACK_TOP - 16
        strings = {}
        for s in [*env, *argv]:
            raw = s.encode() + b"\0"
            top -= len(raw)
            self.uc.mem_write(top, raw)
            strings[s] = top
        top = (top - 16) & ~15
        self.uc.mem_write(top, bytes(range(16)))  # AT_RANDOM: fixed, documented
        aux = [(3, self.exe.phdr), (4, self.exe.phent), (5, self.exe.phnum), (6, PAGE), (7, LDSO_BASE),
               (8, 0), (9, self.exe.entry), (11, 0), (12, 0), (13, 0), (14, 0), (16, HWCAP_TLS), (23, 0),
               (25, top), (0, 0)]
        words = [len(argv), *(strings[a] for a in argv), 0, *(strings[e] for e in env), 0,
                 *(w for pair in aux for w in pair)]
        sp = (top - 4 * len(words)) & ~7
        self.uc.mem_write(sp, struct.pack(f"<{len(words)}I", *words))
        self.uc.reg_write(uc.UC_ARM_REG_SP, sp)
        self.uc.reg_write(uc.UC_ARM_REG_PC, self.ldso.entry)

    def fault(self, u, kind, addr, size, value, _):
        raise RuntimeError(f"bad access {kind} at {addr:#x}, pc {u.reg_read(uc.UC_ARM_REG_PC):#x}")

    def text(self, addr):
        raw = bytes(self.uc.mem_read(addr, 256))
        return raw[:raw.index(0)].decode()

    def syscall(self, u, number, _):
        nr, *a = [u.reg_read(r) for r in (REGS[7], *REGS[:6])]
        name = CALLS.get(nr, str(nr))
        try:
            result = getattr(self, "sys_" + name, self.missing)(*a)
        except Exit:
            u.emu_stop()
            result = 0
        self.log.append((name, a, result))
        u.reg_write(REGS[0], result & 0xffffffff)

    def missing(self, *a):
        self.unknown[self.uc.reg_read(REGS[7])] += 1
        return -ENOSYS

    def sys_read(self, fd, buf, n, *_):
        if fd:
            return -EBADF
        part = self.stdin[self.at:self.at + n]
        self.uc.mem_write(buf, part)
        self.at += len(part)
        return len(part)

    def sys_write(self, fd, buf, n, *_):
        if fd not in (1, 2):
            return -EBADF
        self.out += self.uc.mem_read(buf, n)
        return n

    def sys_writev(self, fd, vec, n, *_):
        total = 0
        for i in range(n):
            base, size = struct.unpack("<2I", self.uc.mem_read(vec + 8 * i, 8))
            total += self.sys_write(fd, base, size) if size else 0
        return total

    def sys_exit(self, status, *_):
        self.status = status
        raise Exit

    sys_exit_group = sys_exit

    def sys_brk(self, want, *_):
        if self.brk0 <= want <= LDSO_BASE:
            self.brk = want
        return self.brk

    def sys_mmap2(self, addr, size, prot, flags, fd, offset):
        if not flags & 0x20 or flags & 0x10 and not self.brk0 <= addr < LDSO_BASE:
            return -EINVAL  # anonymous only
        if flags & 0x10:
            return addr
        at = self.mmap_top
        self.mmap_top += -(-size // PAGE) * PAGE
        assert self.mmap_top <= STACK_TOP - STACK_SIZE
        return at

    def sys_set_tls(self, value, *_):
        self.uc.reg_write(uc.UC_ARM_REG_C13_C0_3, value)
        return 0

    def sys_getcwd(self, buf, size, *_):
        self.uc.mem_write(buf, b"/\0")
        return 2

    def zero(self, *_):
        return 0

    sys_getuid32 = sys_geteuid32 = sys_getgid32 = sys_getegid32 = zero
    sys_munmap = sys_mprotect = sys_madvise = sys_rt_sigaction = sys_rt_sigprocmask = sys_close = zero

    def sys_getpid(self, *_):
        return 1

    sys_gettid = sys_set_tid_address = sys_getpgrp = sys_getpid

    def sys_getppid(self, *_):
        return 0

    def sys_ioctl(self, *_):
        return -ENOTTY

    def sys_open(self, *_):
        return -ENOENT

    sys_openat = sys_access = sys_open
    sys_stat64 = sys_lstat64 = sys_open

    def sys_fcntl64(self, fd, *_):
        return 0 if fd <= 2 else -EBADF

    def region(self, addr):
        return next((n for n, lo, hi in self.regions if lo <= addr < hi), hex(addr))

    def run(self, limit=50_000_000):
        self.uc.emu_start(self.uc.reg_read(uc.UC_ARM_REG_PC), 0xffffffff, count=limit)
        return bytes(self.out)


class Profile:
    """Counts per phase: dynamic linking, start-up, then everything after the first read."""
    def __init__(self, proc):
        self.p, self.phase, self.data = proc, "ldso", {}
        proc.uc.hook_add(UC_HOOK_CODE, self.code)
        proc.uc.hook_add(UC_HOOK_MEM_READ | UC_HOOK_MEM_WRITE, self.memory)
        self.enter("ldso")

    def enter(self, name):
        self.phase = name
        self.d = self.data.setdefault(name, dict(n=0, pcs=Counter(), read=Counter(), write=Counter(),
                                                 words=Counter(), written=set()))

    def code(self, u, pc, size, _):
        if self.phase == "ldso" and pc == self.p.exe.entry:
            self.enter("start")
        elif self.phase == "start" and any(c[0] == "read" for c in self.p.log):
            self.enter("commands")
        self.d["n"] += 1
        self.d["pcs"][pc] += 1

    def memory(self, u, kind, addr, size, value, _):
        store = kind == UC_MEM_WRITE
        self.d["write" if store else "read"][self.p.region(addr), size] += 1
        self.d["words"][addr & ~3] += 1
        if store:
            self.d["written"].add(addr & ~3)


if __name__ == "__main__":
    import sys
    import time
    cases = [(["sh"], b"echo hello\n"), (["sh"], b"x=6; echo $((x*7))\n"),
             (["sh"], b"for i in 1 2 3; do echo $i; done\n"),
             (["sh"], b"f() { echo \"got $1\"; }; f 5; f a; echo done\n"),
             (["busybox", "echo", "hello"], b""), (["busybox", "seq", "3"], b"")]
    for argv, script in cases[:int(sys.argv[1]) if sys.argv[1:] else None]:
        t = time.time()
        p = Process(argv, script)
        prof = Profile(p)
        p.run()
        print(f"== {argv} {script!r} -> {bytes(p.out)!r} status {p.status} ({time.time() - t:.1f}s)",
              "unknown", dict(p.unknown))
        for name, d in prof.data.items():
            print(f"  {name:9} {d['n']:>8,} instructions, {len(d['pcs']):>6,} distinct;"
                  f" reads {sum(d['read'].values()):,} writes {sum(d['write'].values()):,};"
                  f" words touched {len(d['words']):,} written {len(d['written']):,}")
            by = Counter()
            for k in ("read", "write"):
                for (region, size), n in d[k].items():
                    by[f"{region} {k}{size}"] += n
            print("     ", ", ".join(f"{k} {n}" for k, n in by.most_common(14)))
        print("  syscalls:", " ".join(f"{n}{'='+str(r) if r < 0 else ''}" for n, a, r in p.log))
