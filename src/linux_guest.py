"""Linux without an MMU, on a machine with nothing but memory, a screen and a keyboard.

Guest: Linux 7.3.9 compiled for this machine, see third_party/linux/suri, and the official armhf busybox and musl of Alpine,
unmodified. Reference: Unicorn executes every instruction of all three. Only four breakpoint
instructions are answered here, see arch/arm/mach-suri/suri.c. Nothing in this file is part of the font.
"""
from functools import lru_cache
from hashlib import sha256
from inspect import getsource
import lzma
import pickle
import struct
import zlib

from unicorn import Uc, UcError, UC_ARCH_ARM, UC_HOOK_BLOCK, UC_HOOK_CODE, UC_HOOK_INTR, UC_HOOK_MEM_INVALID, UC_HOOK_MEM_WRITE, UC_MODE_ARM
import unicorn.arm_const as uc

from alpine import archive
from arm_user import BUSYBOX, MUSL
from engine import ROOT

KERNEL = ROOT / "third_party/linux/suri"
CACHE = ROOT / ".cache/linux"
MEMORY = 0x1000000
TEXT, ATAGS, INITRD = 0x8000, 0x2000, 0xc00000
MACHINE = 9999
# Small hash tables: every bucket is memory that a file name can reach. After a panic the machine halts.
COMMAND_LINE = "console=suri,{} lpj=4096 panic=-1 dhash_entries=64 ihash_entries=16 mhash_entries=16 mphash_entries=16 rdinit=/bin/sh PATH=/bin HOME=/root -- -i"
STACK = 8192                                                # bytes of a kernel stack. The last two words are never used
USER, SYSTEM, IRQ_OFF = 0x10, 0x13, 0x80
FILES = ("etc/alpine-release", "etc/hostname", "etc/motd", "etc/passwd", "usr/lib/os-release")      # as in the official release
GENERAL = [getattr(uc, f"UC_ARM_REG_R{i}") for i in range(13)]
SP, LR, PC, CPSR, SPSR, TLS = (uc.UC_ARM_REG_SP, uc.UC_ARM_REG_LR, uc.UC_ARM_REG_PC, uc.UC_ARM_REG_CPSR, uc.UC_ARM_REG_SPSR,
                               uc.UC_ARM_REG_C13_C0_3)


def cpio(entries):
    """A newc archive. entries: (name, mode, device numbers or None, content)."""
    out = bytearray()
    for i, (name, mode, device, content) in enumerate([*entries, ("TRAILER!!!", 0, None, b"")]):
        major, minor = device or (0, 0)
        fields = (i + 1, mode, 0, 0, 1, 0, len(content), 0, 0, major, minor, len(name) + 1, 0)
        out += b"070701" + b"".join(b"%08x" % f for f in fields) + name.encode() + b"\0"
        out += bytes(-len(out) % 4) + content
        out += bytes(-len(out) % 4)
    return bytes(out)


@lru_cache(None)
def official():
    """{name: content} of the small text files"""
    with archive("armhf") as release:
        return {name: release.extractfile("./" + name).read() for name in FILES}


def small_files():
    return list(official().values())


def root():
    """The root file system. Other names of busybox are left out: running a second program needs far more memory than a font has."""
    folder, program, text, link, device = 0o040755, 0o100755, 0o100644, 0o120777, 0o020666
    files = dict(official())
    files["etc/os-release"] = files.pop("usr/lib/os-release")
    return cpio([*((name, folder, None, b"") for name in ("bin", "dev", "etc", "lib", "proc", "root", "tmp")),
                 ("dev/console", device, (5, 1), b""), ("dev/null", device, (1, 3), b""), ("dev/zero", device, (1, 5), b""),
                 *((name, text, None, content) for name, content in sorted(files.items())),
                 ("bin/busybox", program, None, BUSYBOX.read_bytes()), ("bin/sh", link, None, b"busybox"),
                 ("lib/ld-musl-armhf.so.1", program, None, MUSL.read_bytes())])


def tag(number, *words):
    return struct.pack(f"<{2 + len(words)}I", 2 + len(words), number, *words)


@lru_cache(None)
def image():
    return lzma.decompress((KERNEL / "Image.xz").read_bytes())


@lru_cache(None)
def symbols():
    """{name: address}, the sorted addresses of all functions of the kernel, and those of its data."""
    rows = [x.split() for x in lzma.decompress((KERNEL / "System.map.xz").read_bytes()).decode().splitlines()]
    names = {n: int(a, 16) for a, _, n in rows}
    inside = lambda a: names["_text"] <= a < names["_etext"]
    return (names, sorted({int(a, 16) for a, t, _ in rows if t in "tTwW" and inside(int(a, 16))}),
            sorted({int(a, 16) for a, t, _ in rows if t in "rRdDbB" and names["_etext"] <= int(a, 16) < names["_end"]}))


class Wait(Exception):
    """The guest wants a key that nobody has typed yet."""


class Halted(Exception):
    pass


class Machine:
    def __init__(self, keys=b"", state=None, columns=80):
        """state: a snapshot(), otherwise the machine starts at the first instruction of the kernel."""
        self.keys, self.at, self.screen, self.steps, self.why, self.entry = keys, 0, bytearray(), 0, None, None
        u = self.uc = Uc(UC_ARCH_ARM, UC_MODE_ARM)
        u.ctl_set_cpu_model(uc.UC_CPU_ARM_1176)
        u.mem_map(0, MEMORY)
        if state:
            u.mem_write(0, zlib.decompress(state["memory"]))
            u.context_restore(state["context"])
            self.at, self.steps, self.screen, self.entry = state["at"], state["steps"], bytearray(state["screen"]), state["entry"]
            self.pc = state["pc"]
        else:
            self.start(columns)
        self.stores, self.stacks = [], ()
        u.hook_add(UC_HOOK_INTR, self.trap)
        u.hook_add(UC_HOOK_MEM_INVALID, self.invalid)

    def start(self, columns):
        u, files = self.uc, root()
        line = COMMAND_LINE.format(columns).encode() + b"\0"
        line += bytes(-len(line) % 4)
        u.mem_write(TEXT, image())
        u.mem_write(INITRD, files)
        u.mem_write(ATAGS, tag(0x54410001, 1, 4096, 0) + tag(0x54410002, MEMORY, 0) + tag(0x54420005, INITRD, len(files))
                    + tag(0x54410009, *struct.unpack(f"<{len(line) // 4}I", line)) + bytes(8))
        u.reg_write(CPSR, 0xd3)
        for r, v in zip(GENERAL, (0, MACHINE, ATAGS)):
            u.reg_write(r, v)
        self.pc = TEXT

    # --- state
    def registers(self):
        """r0 to r12, sp and lr of the present mode."""
        return [self.uc.reg_read(r) for r in (*GENERAL, SP, LR)]

    def others(self):
        """sp and lr of the other mode."""
        u, now = self.uc, self.uc.reg_read(CPSR)
        u.reg_write(CPSR, now & ~31 | (0x1f if self.system() else SYSTEM))
        out = [u.reg_read(SP), u.reg_read(LR)]
        u.reg_write(CPSR, now)
        return out

    def flags(self):
        return self.uc.reg_read(CPSR) >> 28

    def system(self):
        return self.uc.reg_read(CPSR) & 31 != USER

    def quiet(self):
        """True while interrupts are off. None ever come, but the kernel looks at this bit."""
        return bool(self.uc.reg_read(CPSR) & IRQ_OFF)

    def memory(self):
        return bytes(self.uc.mem_read(0, MEMORY))

    def snapshot(self):
        return dict(memory=zlib.compress(self.memory(), 1), context=self.uc.context_save(), registers=self.registers(), others=self.others(),
                    flags=self.flags(), quiet=self.quiet(), system=self.system(), saved=self.uc.reg_read(SPSR) >> 28 if self.system() else 0,
                    tls=self.uc.reg_read(TLS), pc=self.pc, at=self.at, steps=self.steps, screen=bytes(self.screen), entry=self.entry)

    # --- the device and the exceptions
    def invalid(self, u, kind, addr, size, value, _):
        self.why = f"access to {addr:#x} at {u.reg_read(PC):#x}"
        return False

    def enter(self, vector, back):
        """What the processor does on an exception, for the ones that Unicorn hands over."""
        u, old = self.uc, self.uc.reg_read(CPSR)
        u.reg_write(CPSR, old & ~0x3f | IRQ_OFF | {4: 0x1b, 8: SYSTEM}[vector])
        u.reg_write(SPSR, old)
        u.reg_write(LR, back)
        u.reg_write(PC, vector)

    def device(self, number):
        """One of the breakpoint instructions. Returns why the machine cannot go on, or None."""
        r0 = GENERAL[0]
        if number == 1:
            self.screen.append(self.uc.reg_read(r0) & 255)
        elif number == 2 and self.at < len(self.keys):
            self.uc.reg_write(r0, self.keys[self.at])
            self.at += 1
        elif number == 4:
            self.uc.mem_write(self.uc.reg_read(r0), bytes(256))
        else:
            return {2: "waiting for a key", 3: "halted"}.get(number, f"bkpt #{number}")

    def trap(self, u, number, _):
        pc = u.reg_read(PC)
        if number == 2:
            return self.enter(8, pc)
        if number == 1:
            return self.enter(4, pc + 4)
        op = int.from_bytes(u.mem_read(pc, 4), "little") if number == 7 else 0
        self.why = self.device(op >> 4 & 0xfff0 | op & 15) if number == 7 else f"exception {number} at {pc:#x}"
        if self.why:
            return u.emu_stop()
        u.reg_write(PC, pc + 4)

    # --- execution, all at once
    def run(self, limit=0):
        """Run until a key is missing or the guest halts, at most about `limit` instructions."""
        self.why = None

        def block(u, addr, size, _):
            self.steps += size // 4
            if self.entry is None and u.reg_read(CPSR) & 31 == USER:
                self.entry = u.reg_read(SP)                 # all above belongs to the arguments of the first program
        hook = self.uc.hook_add(UC_HOOK_BLOCK, block)
        self.uc.ctl_flush_tb()                              # what was translated before carries no hook that came later
        try:
            self.uc.emu_start(self.pc, 0xfffffffc, count=limit)
        except UcError as e:
            self.why = self.why or f"{e} at {self.uc.reg_read(PC):#x}"
        self.uc.hook_del(hook)
        self.pc = self.uc.reg_read(PC)
        return self.why or "step limit"

    # --- execution, one instruction at a time
    def careful(self, *stacks):
        """Before step(): (lowest, highest) address of the two stacks. A program cannot rely on what lies below its stack
        pointer. The glyph machine deletes popped words and drops what a program writes below the pointer, so both are cleared here."""
        self.stacks = stacks
        for lo, hi in stacks:
            self.uc.hook_add(UC_HOOK_MEM_WRITE, lambda u, kind, addr, size, value, _: self.stores.append((addr, size)), begin=lo, end=hi)
            top = next(sp for sp in (self.uc.reg_read(SP), self.others()[0]) if lo <= sp <= hi)
            self.uc.mem_write(lo, bytes(top - lo))

    def step(self):
        u, pc = self.uc, self.pc
        op = int.from_bytes(u.mem_read(pc, 4), "little")
        self.steps += 1
        if op & 0xfff000f0 == 0xe1200070:
            why = self.device(op >> 4 & 0xfff0 | op & 15)
            if why:
                self.steps -= 1
                raise (Wait if why.startswith("waiting") else Halted)(why)
            self.pc = pc + 4
            return
        sp, mode, self.why = u.reg_read(SP), self.system(), None
        u.emu_start(pc, 0xfffffffc, count=1)
        self.pc = u.reg_read(PC)
        if self.why:
            raise RuntimeError(self.why)
        self.settle(pc, sp, mode, u.reg_read(SP), self.system())

    def settle(self, pc, sp, mode, new_sp, new_mode):
        """After the instruction at pc: sp and mode before and after it. Clears what careful() talks about."""
        if mode == new_mode:
            if new_sp > sp:
                self.uc.mem_write(sp, bytes(new_sp - sp))
            if self.stores and not mode:
                for addr, size in self.stores:
                    if addr < new_sp:
                        self.uc.mem_write(addr, bytes(size))
        self.stores.clear()

    def walk(self, limit, watch=None):
        """Does the same as step() until a key is missing, the guest halts, or `limit` steps have been made in all. Much faster,
        because the emulator runs on and a hook in front of every instruction does the rest. watch(self) is called there."""
        if self.steps >= limit:
            return "step limit"
        u, self.why, before = self.uc, None, None

        def each(u, pc, size, _):
            nonlocal before
            sp, mode = u.reg_read(SP), u.reg_read(CPSR) & 31 != USER
            if before:
                self.settle(*before, sp, mode)
            before = pc, sp, mode
            if self.steps >= limit:
                self.why = "step limit"
                return u.emu_stop()
            self.pc = pc
            if watch:
                watch(self)
            self.steps += 1
        hook = u.hook_add(UC_HOOK_CODE, each)
        u.ctl_flush_tb()
        try:
            u.emu_start(self.pc, 0xfffffffc)
        except UcError as e:
            self.why = self.why or f"{e} at {u.reg_read(PC):#x}"
        u.hook_del(hook)
        u.ctl_flush_tb()
        self.pc = u.reg_read(PC)
        if self.why.startswith("waiting") or self.why == "halted":
            self.steps -= 1                                 # the instruction that asked for the key is still to come
        elif self.why != "step limit":
            raise RuntimeError(self.why)
        return self.why


def behaviour():
    """Everything that a run of the machine depends on. The key for whatever is kept of one."""
    parts = tag, cpio, Machine.__init__, Machine.start, Machine.others, Machine.system, Machine.snapshot, Machine.enter, Machine.device, Machine.trap, Machine.run
    numbers = MEMORY, TEXT, ATAGS, INITRD, MACHINE, COMMAND_LINE, USER, SYSTEM, IRQ_OFF
    return image() + root() + "".join(map(getsource, parts)).encode() + repr(numbers).encode()


def cached(name, key, make):
    """make() once for each key."""
    path = CACHE / f"{name}-{sha256(key).hexdigest()[:16]}.pkl"
    if not path.exists():
        CACHE.mkdir(parents=True, exist_ok=True)
        value = make()
        part = path.with_suffix(".part")
        part.write_bytes(pickle.dumps(value))
        part.replace(path)
    return pickle.loads(path.read_bytes())


def ready(columns=80):
    """Snapshot at the first prompt: the shell waits for its first key."""
    def boot():
        m = Machine(columns=columns)
        why = m.run()
        assert why == "waiting for a key", why + "\n" + m.screen.decode("latin1")
        return m.snapshot()
    return cached(f"ready-{columns}", behaviour(), boot)


if __name__ == "__main__":
    import sys
    import time
    begin = time.time()
    first = ready()
    print(f"{first['steps']:,} instructions to the first prompt, {time.time() - begin:.1f} s")
    print(first["screen"].decode())
    for keys in sys.argv[1:] or ["echo hello`echo $((6*7))`"]:
        begin, m = time.time(), Machine(keys.replace("`", "\n").encode(), first)
        why = m.run()
        print(f"== {keys!r}: {why}, {m.steps - first['steps']:,} instructions, {time.time() - begin:.1f} s")
        print(m.screen[len(first["screen"]):].decode("latin1"))
