"""The Alpine guest and its independent reference machine.

Guest: the official armhf busybox and musl of Alpine 3.25.1, unmodified, plus the small
kernel of kernel.S. Reference: Unicorn executes every instruction. Only the six SVC
numbers of kernel.S are answered here. Nothing in this file is part of the font.
"""
from hashlib import sha256
import pickle
import struct
import subprocess
import tempfile
from pathlib import Path

from unicorn import Uc, UC_ARCH_ARM, UC_HOOK_MEM_WRITE, UC_MODE_ARM
import unicorn.arm_const as uc

from arm_user import BUSYBOX, EXE_BASE, HWCAP_TLS, LDSO_BASE, MMAP_BASE, MUSL, PAGE, STACK_TOP, Image
from engine import ROOT

KERNEL = 0x1000
STACK_LOW = STACK_TOP - 0x20000
CACHE = ROOT / ".cache/arm"
REGS = [getattr(uc, f"UC_ARM_REG_R{i}") for i in range(13)] + [uc.UC_ARM_REG_SP, uc.UC_ARM_REG_LR]
ARGV = ("sh", "-i")
ENV = ("PATH=/bin", "HOME=/root")


def kernel():
    """(machine code, {label: address})"""
    source = ROOT / "src/kernel.S"
    with tempfile.TemporaryDirectory() as tmp:
        obj, elf, raw = (Path(tmp) / n for n in ("k.o", "k.elf", "k.bin"))
        subprocess.run(["clang", "--target=armv6-none-eabi", "-c", source, "-o", obj], check=True)
        subprocess.run(["ld.lld", "--image-base=0", "-e", "entry", f"-Ttext={KERNEL:#x}", obj, "-o", elf], check=True)
        subprocess.run(["llvm-objcopy", "-O", "binary", "-j", ".text", elf, raw], check=True)
        names = subprocess.run(["llvm-nm", elf], check=True, capture_output=True, text=True).stdout
        return raw.read_bytes(), {n: int(a, 16) for a, _, n in (x.split() for x in names.splitlines())}


class Wait(Exception):
    """The guest wants a key that nobody has typed yet."""


class Halted(Exception):
    pass


class Reference:
    def __init__(self, keys=b"", state=None):
        """state: a snapshot(), otherwise a new process at the entry point of the dynamic linker."""
        self.keys, self.at, self.screen, self.steps = keys, 0, bytearray(), 0
        self.uc = Uc(UC_ARCH_ARM, UC_MODE_ARM)
        self.uc.ctl_set_cpu_model(uc.UC_CPU_ARM_CORTEX_A7)
        self.uc.mem_map(0, STACK_TOP)
        # musl moves a few 64-bit constants through a VFP register.
        self.uc.reg_write(uc.UC_ARM_REG_C1_C0_2, self.uc.reg_read(uc.UC_ARM_REG_C1_C0_2) | 0xf << 20)
        self.uc.reg_write(uc.UC_ARM_REG_FPEXC, 0x40000000)
        self.klr, self.stack_writes = 0, []
        self.uc.hook_add(UC_HOOK_MEM_WRITE, lambda u, kind, addr, size, value, _: self.stack_writes.append((addr, size)),
                         begin=STACK_LOW, end=STACK_TOP)
        if state:
            self.uc.mem_write(0, state["memory"])
            for r, v in zip(REGS, state["registers"]):
                self.uc.reg_write(r, v)
            mode = self.uc.reg_read(uc.UC_ARM_REG_CPSR) & 0x0fffffff
            self.uc.reg_write(uc.UC_ARM_REG_CPSR, state["flags"] << 28 | mode)
            self.uc.reg_write(uc.UC_ARM_REG_C13_C0_3, state["tls"])
            self.pc, self.klr = state["pc"], state["klr"]
            self.at, self.steps, self.screen = state["at"], state["steps"], bytearray(state["screen"])
        else:
            self.start()

    def start(self):
        self.exe, self.libc = Image(BUSYBOX, EXE_BASE), Image(MUSL, LDSO_BASE)
        for image in (self.exe, self.libc):
            for addr, data, _, _ in image.segments:
                self.uc.mem_write(addr, data)
        code, names = kernel()
        heap = -(-self.exe.end // PAGE) * PAGE
        self.uc.mem_write(KERNEL, code)
        self.uc.mem_write(names["state"], struct.pack("<2I", heap, MMAP_BASE))        # the column and the width keep their initial values
        top, strings = STACK_TOP - 16, {}
        for s in [*ENV, *ARGV]:
            raw = s.encode() + b"\0"
            top -= len(raw)
            self.uc.mem_write(top, raw)
            strings[s] = top
        top = (top - 16) & ~15
        self.uc.mem_write(top, bytes(range(16)))   # AT_RANDOM: fixed, so that runs repeat
        aux = [(3, self.exe.phdr), (4, self.exe.phent), (5, self.exe.phnum), (6, PAGE), (7, LDSO_BASE), (8, 0),
               (9, self.exe.entry), (11, 0), (12, 0), (13, 0), (14, 0), (16, HWCAP_TLS), (23, 0), (25, top), (0, 0)]
        words = [len(ARGV), *(strings[a] for a in ARGV), 0, *(strings[e] for e in ENV), 0, *(w for p in aux for w in p)]
        sp = (top - 4 * len(words)) & ~7
        self.uc.mem_write(sp, struct.pack(f"<{len(words)}I", *words))
        self.uc.reg_write(uc.UC_ARM_REG_SP, sp)
        self.pc = self.libc.entry

    # --- state
    def registers(self):
        return [self.uc.reg_read(r) for r in REGS]

    def flags(self):
        return self.uc.reg_read(uc.UC_ARM_REG_CPSR) >> 28

    def memory(self):
        return bytes(self.uc.mem_read(0, STACK_TOP))

    def snapshot(self):
        return dict(memory=self.memory(), registers=self.registers(), flags=self.flags(), pc=self.pc, klr=self.klr,
                    tls=self.uc.reg_read(uc.UC_ARM_REG_C13_C0_3), at=self.at, steps=self.steps, screen=bytes(self.screen))

    # --- execution
    def step(self):
        u, pc = self.uc, self.pc
        op, = struct.unpack("<I", u.mem_read(pc, 4))
        if op & 0x0f000000 == 0x0f000000 and op >> 28 != 15:
            self.pc = pc + 4
            if self.holds(op >> 28):
                self.service(op & 0xffffff)
        else:
            sp = u.reg_read(uc.UC_ARM_REG_SP)
            u.emu_start(pc, 0xffffffff, count=1)
            self.pc = u.reg_read(uc.UC_ARM_REG_PC)
            # Memory below the stack pointer may be overwritten at any time on real systems, so
            # programs cannot rely on it. The glyph machine deletes popped words. Here they are
            # cleared, so that new stack space starts out as zero on both machines.
            top = u.reg_read(uc.UC_ARM_REG_SP)
            if top > sp:
                u.mem_write(sp, bytes(top - sp))
            # Compilers probe new stack space by writing below sp. Those writes are dropped, too.
            for addr, size in self.stack_writes:
                if addr < top:
                    u.mem_write(addr, bytes(size))
            self.stack_writes.clear()
        self.steps += 1

    def holds(self, cond):
        f = self.flags()
        n, z, c, v = f >> 3 & 1, f >> 2 & 1, f >> 1 & 1, f & 1
        base = (z, c, n, v, c and not z, n == v, n == v and not z, True)[cond >> 1]
        return bool(base) != bool(cond & 1 and cond < 14)

    def service(self, number):
        u = self.uc
        if number == 0:
            self.klr, self.pc = self.pc, KERNEL
        elif number == 1:
            self.pc = self.klr
        elif number == 2:
            self.screen.append(u.reg_read(REGS[0]) & 127)
        elif number == 3:
            if self.at == len(self.keys):
                self.pc -= 4
                raise Wait
            u.reg_write(REGS[0], self.keys[self.at])
            self.at += 1
        elif number == 5:
            u.reg_write(uc.UC_ARM_REG_C13_C0_3, u.reg_read(REGS[0]))
        elif number == 4:
            self.pc -= 4
            raise Halted
        else:
            raise ValueError(f"svc #{number} at {self.pc - 4:#x}")

    def run(self, limit=3_000_000, watch=None):
        """Run until a key is missing, the guest halts, or watch(self) returns true."""
        try:
            while self.steps < limit:
                if watch and watch(self):
                    return "watch"
                self.step()
        except Wait:
            return "waiting for a key"
        except Halted:
            return "halted"
        return "step limit"


def after_linking():
    """Snapshot at the entry point of busybox: musl's dynamic linker has finished."""
    key = sha256(b"".join([BUSYBOX.read_bytes(), MUSL.read_bytes(), kernel()[0], repr((ARGV, ENV)).encode(), Path(__file__).read_bytes()])).hexdigest()[:16]
    path = CACHE / f"linked-{key}.pkl"
    if not path.exists():
        m = Reference()
        entry = m.exe.entry
        assert m.run(watch=lambda s: s.pc == entry) == "watch"
        CACHE.mkdir(exist_ok=True)
        path.write_bytes(pickle.dumps(m.snapshot()))
    return pickle.loads(path.read_bytes())


def with_columns(state, columns):
    """The same snapshot on a screen of another width. It must be one that has printed nothing yet."""
    assert not state["screen"]
    memory = bytearray(state["memory"])
    struct.pack_into("<I", memory, kernel()[1]["state"] + 12, columns)
    return {**state, "memory": bytes(memory)}


if __name__ == "__main__":
    import sys
    import time
    t = time.time()
    linked = after_linking()
    print(f"dynamic linker: {linked['steps']:,} instructions, {time.time() - t:.1f} s")
    m = Reference(state=linked)
    print(m.run(), f"{m.steps - linked['steps']:,} to the first prompt, {time.time() - t:.1f} s")
    ready = m.snapshot()
    for keys in sys.argv[1:] or ["echo hello!echo $((6*7))!pwd!"]:
        m = Reference(keys.replace("!", "\n").encode(), ready)
        why = m.run()
        print(f"== {keys!r}: {why}, {m.steps - ready['steps']:,} instructions")
        print(m.screen.decode())
