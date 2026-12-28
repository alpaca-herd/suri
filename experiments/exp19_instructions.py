"""Is every instruction in Linux.ttf translated right, also those that no recorded session runs?

A session shows only what it happens to run. So this takes every different instruction word in the font that is not a jump,
and puts it into programs that do nothing sensible: before each one, registers get new values and pointers are set to
words that exist. The programs are then followed step by step, like the windows of exp18_linux.py: after each instruction, all
registers, flags, stacks and the memory on the tape must equal those of an independent ARM emulator.

It also visits the whole memory: one word of every page on the tape is read, written and read again, and one word in every
256 bytes of constants is read. A session uses only the busy part of it.
"""
from collections import Counter
from copy import copy
import os
import random
import struct
import sys
import time

from unicorn import UcError

import paths  # noqa: F401
from arm_flow import LR, PC, SP, branch, immediate, stops, writes_pc
from engine import RESULTS, ROOT, digest, save_json
from exp16_shell import pool
from exp18_linux import LinuxFollower, Reference, common, guest, template
from gm import Shaper
from gmarm import COLUMNS, PAGE
from gmlinux import FontLinux
from linux_font import DOUBLES, FONT, begin, reader, text_for
from linux_guest import CPSR, GENERAL, LR as LINK, SP as STACK_POINTER, behaviour, cached, ready
from linux_survey import follow

STEPS = 900                                 # instructions in a program, with those that prepare registers
PROGRAMS = 6                                # that share a font
AREA, SIZE = 0xa40000, 0x4000               # where they lie: free memory that the font does not have. A program with its literals takes SIZE bytes
VALUES = [0, 1, 2, 3, 4, 7, 8, 16, 31, 32, 33, 127, 128, 255, 256, 0x7fff, 0x8000, 0xffff, 0x10000, 0x7fffffff, 0x80000000, 0x80000001, 0xffff0000, 0xfffffffe, 0xffffffff]
AL = 0xe0000000
REACH = 1500                                # stack words from sp that a pointer may be away. The rules count up to 1,536


class Bare(Reference):
    """Without the flag that says that a sum was too large (Q). The font has none. Only `mrs` shows it, and random numbers set it."""
    def settle(self, *step):
        super().settle(*step)
        status = self.uc.reg_read(CPSR)
        if status & 1 << 27:
            self.uc.reg_write(CPSR, status & ~(1 << 27))


class Skip(Exception):
    """This test cannot provide what the instruction needs."""


def kind(op):
    """What a program has to prepare for the instruction."""
    if op >> 28 == 15:
        return "plain"
    if op & 0x0fb00ff0 == 0x01000090 or op & 0x0f8000f0 == 0x01800090:
        return "exclusive"
    if op & 0x0e000090 == 0x00000090 and op & 0x60 or op & 0x0c000000 == 0x04000000 and op & 0x02000010 != 0x02000010:
        return "transfer"
    if op & 0x0e000000 == 0x08000000:
        return "multiple"
    if op & 0x0fe00fd0 in (0x0c400b10, 0x0c400a10):
        return "plain"
    if op & 0x0e000000 == 0x0c000000:
        return "double"
    return "plain"


def reads(op):
    """Registers that a plain instruction may read."""
    if op & 0x0c000000 == 0 and not op >> 25 & 1 and op & 0x90 == 0x90 or op & 0x0e000010 == 0x06000010:        # multiplies and media instructions
        return {op >> 16 & 15, op >> 12 & 15, op >> 8 & 15, op & 15}
    if op & 0x0c000000 == 0:
        out = {op >> 16 & 15, op >> 12 & 15}
        return out if op >> 25 & 1 else out | {op & 15} | ({op >> 8 & 15} if op >> 4 & 1 else set())
    return {op >> 16 & 15, op >> 12 & 15}


class Writer:
    """Writes one program while the emulator runs it, so it always knows what is in the registers."""
    def __init__(self, base, state, words, far, chance):
        self.base, self.chance = base, chance
        self.ref = Bare(b"", dict(state, pc=base + SIZE // 2, steps=0), common()[1]["stacks"])
        self.words, self.far = words, far                                    # addresses on the tape, and of constants
        self.known = set(words)
        self.at, self.odd, self.tested, self.skipped, self.retry = base + SIZE // 2, set(), [], [], None
        self.pools = [base + SIZE // 2 - 2 * STEPS, base + SIZE // 2 + 4 * STEPS]    # literals for the first half in front of the program, the others behind it
        low, high = common()[1]["stacks"][0 if self.system() else 1]
        self.low, self.top = low, high
        self.sp = self.get(SP)

    def system(self):
        return self.ref.system()

    def get(self, r):
        return self.ref.uc.reg_read(STACK_POINTER if r == SP else LINK if r == LR else GENERAL[r])

    def room(self):
        return self.at < self.base + SIZE // 2 + 4 * STEPS - 80

    def emit(self, op):
        """Append an instruction and run it."""
        self.ref.uc.mem_write(self.at, struct.pack("<I", op))
        self.ref.uc.ctl_remove_cache(self.at, self.at + 4)                        # it may already know what was there before
        assert self.ref.pc == self.at
        before = self.ref.uc.context_save()
        try:
            self.ref.step()
        except (RuntimeError, UcError) as e:                                      # memory is as before, so the next one can take its place
            self.ref.uc.context_restore(before)
            self.ref.stores.clear()
            self.ref.pc = self.at
            raise Skip(f"the emulator refuses it: {str(e).split(' at ')[0]}") from None
        self.at += 4
        if self.ref.pc != self.at:
            raise RuntimeError(f"{op:08x} jumps to {self.ref.pc:#x}")

    def put(self, r, v):
        """Register r := v, from a literal."""
        v &= 0xffffffff
        if r == PC or r == SP:
            raise Skip("register")
        if self.get(r) == v:
            return
        i = int(self.at >= self.base + SIZE // 2 + 2 * STEPS)
        place, self.pools[i] = self.pools[i], self.pools[i] + 4
        self.ref.uc.mem_write(place, struct.pack("<I", v))
        k = place - self.at - 8
        assert abs(k) < 4096 and (i or self.pools[0] <= self.base + SIZE // 2)
        self.emit(AL | 0x051f0000 | (k >= 0) << 23 | r << 12 | abs(k))

    def value(self):
        c = self.chance
        return c.choice(VALUES) if c.random() < .5 else c.getrandbits(c.choice((8, 16, 32, 32)))

    def stir(self, registers, keep=()):
        """New values for most of these registers."""
        for r in sorted(registers - {SP, PC} - set(keep)):
            if self.chance.random() < .6:
                self.put(r, self.value())

    def target(self, size, is_load, count=1):
        """An address with `count` words behind it that the instruction may use."""
        c = self.chance
        for _ in range(200):
            p = c.random()
            if p < .12:
                sp = self.get(SP)
                return c.randrange(sp, min(self.top, sp + 4 * REACH) - 4 * count, 4), "stack"
            a = c.choice(self.far if is_load and p < .25 else self.words)
            if all(a + 4 * i in self.known or is_load and a + 4 * i in common()[0]["rom"] for i in range(count)):
                return a, "memory"
        raise Skip("no such block of words")

    def test(self, op):
        """Prepare for `op`, run it, and put the stack pointer back."""
        c, k, sp = self.chance, kind(op), self.get(SP)
        cond = op >> 28
        if k == "plain":
            regs, own = reads(op), op & 0x0ffff000 in (0x024dd000, 0x028dd000)     # own: sp := sp plus or minus a constant
            self.stir(regs)
            if op & 0x0c000000 == 0 and op >> 12 & 15 == SP and op & 0x01900000 != 0x01000000 and not own:
                self.stack_pointer(op)
            if op & 0x0e000090 == 0x10 and op & 0x0fff0ff0 != 0x016f0f10:         # shift by a register, not clz
                self.put(op >> 8 & 15, c.choice((0, 1, 7, 8, 15, 16, 31, 32, 33, 40, 255, 256 + 5)))
            if own:
                n = immediate(op)
                if n & 3:
                    raise Skip("computes a stack pointer")
                if n > (sp - self.low if op & 0x00400000 else self.top - sp - 400) - 256:
                    raise Skip("a stack this deep")
        elif op >> 20 & 1 and (op >> 13 & 1 if k == "multiple" else k == "transfer" and op >> 12 & 15 == SP):
            raise Skip("computes a stack pointer")
        elif k == "multiple":
            self.multiple(op)
        else:
            self.memory(op, k)
        self.emit(op)
        self.tested.append(op)
        if cond not in (14, 15) and not self.ran(cond):
            self.retry = op & 0x0fffffff | AL
        now = self.get(SP)
        if abs(now - sp) > 8192:
            raise RuntimeError(f"{op:08x} moves the stack pointer from {sp:#x} to {now:#x}")
        while now != sp:                                                          # back to where it was, in pieces that an instruction can say
            n = min(abs(now - sp), 1020)
            self.emit(AL | (0x024dd000 if now > sp else 0x028dd000) | (n if n < 256 else 0xf00 | n >> 2))
            now = self.get(SP)

    def stack_pointer(self, op):
        """Prepare for an instruction that makes a stack pointer from other registers, as at the end of a function."""
        sp, how, constant, rn, rm = self.get(SP), op >> 21 & 15, op >> 25 & 1, op >> 16 & 15, op & 15
        goal = sp + 4 * self.chance.randrange(-40, 40)
        if constant and how in (2, 4) and rn != SP:                               # sub sp, rN, #k and add
            self.put(rn, goal + immediate(op) * (1 if how == 2 else -1))
        elif not constant and op & 0xff0 == 0 and how == 13:                      # mov sp, rM
            self.put(rm, goal)
        elif not constant and op & 0xff0 == 0 and how in (2, 4) and rm not in (rn, SP):
            n = 4 * self.chance.randrange(0, 40)
            self.put(rm, n)
            if rn != SP:
                self.put(rn, goal + n * (1 if how == 2 else -1))
        elif not (constant and how == 14 and rn == SP and immediate(op) < 256):   # bic sp, sp, #7
            raise Skip("computes a stack pointer")

    def ran(self, cond):
        n, z, cy, v = (self.ref.flags() >> i & 1 for i in (3, 2, 1, 0))
        return bool((z, cy, n, v, cy and not z, n == v, not z and n == v)[cond >> 1]) != bool(cond & 1)

    def memory(self, op, k):
        c, rn, rd, rm = self.chance, op >> 16 & 15, op >> 12 & 15, op & 15
        pre, up, wb, is_load = op >> 24 & 1, op >> 23 & 1, op >> 21 & 1, op >> 20 & 1
        extra = k == "transfer" and op & 0x0e000000 == 0
        pair = extra and not is_load and op >> 5 & 3 in (2, 3)
        if pair:
            is_load = op >> 5 & 3 == 2
        size = 4 if k == "double" or pair else (1 if op >> 5 & 3 == 2 else 2) if extra else 1 if op >> 22 & 1 and k == "transfer" else 4
        if k == "exclusive":
            size, pair, pre, up = {0: 4, 1: 8, 2: 1, 3: 2}[op >> 21 & 3], op >> 21 & 3 == 1, 1, 1
            offset = 0
        elif k == "double":
            offset, pair = 4 * (op & 255), op & 0xf00 == 0xb00
        elif extra:
            offset = op >> 4 & 0xf0 | op & 15 if op >> 22 & 1 else None
        else:
            offset = None if op >> 25 & 1 else op & 0xfff
        data = {rd, rd + 1} if pair and k != "double" else {rd} if k != "double" else set()
        if k == "exclusive" and not is_load:
            data = {rm, rm + 1} if pair else {rm}
        index = offset is None
        if not is_load:
            self.stir({r for r in data if r < 15}, keep=(rn,))
        if index:
            if rm == PC or rn in (SP, PC) and rm in (SP, PC):
                raise Skip("register")
            if rn not in (SP, PC) and rm != rn:
                self.put(rm, c.choice((0, 1, 4, 8, 60, 0x1000, 0xfffffffc, c.getrandbits(32))) & (~3 if extra and size > 1 else ~0))
        offset_now = lambda: self.offset(op, extra) if index else offset
        a, where = self.target(size, is_load, 2 if pair or k == "double" else 1)
        while k == "exclusive" and pair and a & 7:
            a, where = self.target(size, is_load, 2)
        if size < 4 or not pair and k == "transfer" and not extra and a % 4 == 0 and is_load and op & 0xf000 != 0xf000 and c.random() < .1 and rd != rn and rn != PC:
            a += c.randrange(0, 4, 1 if size == 1 else 2 if size == 2 else 1)
            if size == 4 and a & 3:
                if a // 4 * 4 + 4 not in self.known or where == "stack":
                    a &= ~3
                else:
                    self.odd.add(None)                                            # the address of this instruction, once it is known
        sign = 1 if up else -1
        if rn == PC:
            if not index:
                raise Skip("a literal")
            here = lambda: (a - (self.at + 8)) & 0xffffffff
            if op >> 4 & 0xff or not up:
                raise Skip("a literal")
            for _ in range(3):                                                    # putting it there may take an instruction, which moves pc
                self.put(rm, here() - (0 if self.get(rm) == here() else 4))
                if self.get(rm) == here():
                    break
            else:
                raise Skip("a literal")
        elif rn == SP:
            if index:
                if not (op >> 4 & 0xff == 0 and up and pre and not wb):
                    raise Skip("a stack word by a scaled index")
                self.put(rm, 4 * c.randrange(0, 40) if size == 4 else c.randrange(0, 160, size))
            elif (offset if pre and up else 0) + 8 > self.top - self.get(SP):
                raise Skip("a stack this deep")
        else:
            if index and rm == rn:                                                # base and index are the same register
                self.put(rn, 0)
                raise Skip("base and index in one register")
            self.put(rn, a - (sign * offset_now() if pre else 0))
        if None in self.odd:
            self.odd.discard(None)
            self.odd.add(self.at)
        if k == "exclusive" and not is_load and rm == rn:                         # the kernel does this only to end a reservation, when there is none
            self.emit(0xf57ff01f)                                                 # clrex
        elif k == "exclusive" and not is_load:                                    # a store needs a load of the same address before it
            spare = next(r for r in range(0, 12, 2) if not {r, r + 1} & {rn, rd, rm, rm + 1})
            self.emit(op & 0xfff00000 | 0x00100000 | rn << 16 | spare << 12 | 0xf9f)

    def offset(self, op, extra):
        v = self.get(op & 15)
        if extra:
            return v
        n, how, carry = op >> 7 & 31, op >> 5 & 3, self.ref.flags() >> 1 & 1
        signed = v - (v >> 31 << 32)
        return ((v << n) & 0xffffffff if how == 0 else v >> (n or 32) if how == 1 else signed >> (n or 32) & 0xffffffff if how == 2 else
                (v >> n | v << 32 - n) & 0xffffffff if n else carry << 31 | v >> 1)

    def multiple(self, op):
        rn, regs = op >> 16 & 15, [r for r in range(16) if op >> r & 1]
        pre, up, is_load, n = op >> 24 & 1, op >> 23 & 1, op >> 20 & 1, len(regs)
        if not is_load:
            self.stir({r for r in regs if r < 15}, keep=(rn,))
        first = (4 if pre else 0) if up else -4 * n + (0 if pre else 4)
        if rn == SP:
            if first + 4 * n > self.top - self.get(SP) - 8:
                raise Skip("a stack this deep")
            return
        a, _ = self.target(4, is_load, n)
        self.put(rn, a - first)


def material():
    """({mode: [instruction words]}, what is left out and why)"""
    parts, _ = common()
    trapped, out, left = reader().trapped, {0: set(), 1: set()}, Counter()
    seen = {0: set(), 1: set()}
    for a, op in parts["code"].items():
        if a >= parts["multiply"][0]:
            continue
        mode = int(parts["system"](a))
        if op in seen[mode]:
            continue
        seen[mode].add(op)
        rd = op >> 12 & 15
        if a in trapped:
            left["stops the machine on purpose"] += 1
        elif branch(a, op) is not None or stops(op) or writes_pc(op) or FontLinux.trap(op) is not None or op & 0x0ffffff0 in (0x012fff10, 0x012fff30, 0x012fff20):
            left["a jump"] += 1
        elif op & 0x0f7f0000 == 0x051f0000 or op & 0x0f7f0f00 == 0x0d1f0b00 or op & 0x0e5f0090 == 0x005f0090 and op & 0x60 or op & 0x0e5f00f0 == 0x004f00d0:
            left["a literal, known when the font is built"] += 1
        elif op & 0x0fb00000 in (0x01200000, 0x03200000) and rd == PC or op & 0x0fff0fff == 0x014f0000 or op & 0x0e400000 == 0x08400000 or op & 0xfff10020 == 0xf1000000:
            left["changes between modes"] += 1
        else:
            out[mode].add(op)
    return out, left


def starts():
    """{mode: a state with a deep stack}. From a session that calls functions."""
    keys = "f() { local a=$1; [ $a = 0 ] || f $((a-1)); }`f 2; read x </etc/hostname`"
    def find():
        run, out = follow(guest(keys).decode()), {}
        for mode, inside in ((0, lambda s: s >= 0x800000), (1, lambda s: s < 0x800000)):
            k = min((s, i) for i, s in enumerate(run["sps"]) if inside(s))[1]
            ref = Reference(guest(keys), ready(), common()[1]["stacks"])
            ref.walk(ref.steps + k)
            state = ref.snapshot()
            assert state["system"] == bool(mode)
            out[mode] = state
        return out
    return cached("deep", behaviour() + keys.encode(), find)


def ground(mode):
    """The template, for programs that run in this mode."""
    base = copy(template())
    base.is_system = lambda a, real=base.is_system: bool(mode) if AREA <= a < AREA + 64 * SIZE else real(a)
    return base


def products():
    parts, _ = common()
    return {a: op for a, op in parts["code"].items() if a >= parts["multiply"][0]}


def written(state, raw, words, far, chance, queue, each):
    """The programs for one font. each(writer, item) deals with one item of the queue. What does not fit stays there."""
    writers = []
    while queue and len(writers) < PROGRAMS:
        w = Writer(AREA + len(writers) * SIZE, dict(state, raw=bytes(raw)), words, far, chance)
        while queue and w.room():
            each(w, queue.pop())
        w.ref.uc.mem_write(w.at, struct.pack("<I", AL | 0x01a00000))               # mov r0, r0 ends it
        raw[w.base:w.base + SIZE] = w.ref.uc.mem_read(w.base, SIZE)
        writers.append(w)
    return writers


def follow_written(base, mode, state, raw, writers, whole):
    """Build a font for these programs and follow each. Returns (steps, [failures])."""
    _, info = common()
    raw, code = bytes(raw), products()
    for w in writers:
        code.update((a, int.from_bytes(raw[a:a + 4], "little")) for a in range(w.base + SIZE // 2, w.at + 4, 4))
    base.constants, base.unaligned = copy(base.constants), set().union(*(w.odd for w in writers))
    base.constants.memory = raw
    cut = None if whole else 2 * PAGE * FontLinux.pages
    begins = [dict(begin(dict(state, pc=w.base + SIZE // 2), raw, info["stacks"]), cut=cut) for w in writers]
    font = base.with_code(code, begins, ())
    path, steps, wrong = ROOT / f".cache/single-{os.getpid()}.ttf", 0, []
    font.build(path, "SURI Linux instructions", outlines=False)
    shaper = Shaper(path)
    path.unlink()
    for w, columns in zip(writers, COLUMNS):
        span = (w.at - w.base - SIZE // 2) // 4
        follow = LinuxFollower(font, Bare(b"", dict(state, raw=raw, pc=w.base + SIZE // 2), info["stacks"]), info, span, cut)
        try:
            ok, _, _ = shaper.shape(text_for("", 9000, columns), watch=follow, lazy=True)
            if not ok or follow.steps < span:
                a = follow.last[0] if isinstance(follow.last, tuple) else follow.last
                follow.fail(f"stopped by {follow.done} after {follow.steps} of {span}: {font.trapped.get(a)}")
            follow.finish()
        except AssertionError as e:
            words = [f"{font.code.get(a, 0):08x}" for a in follow.log[-4:]]        # the last one has not been run, unless the machine stopped there
            registers = [f"{r:x}" for r in follow.ref.registers()]
            wrong.append(f"{'kernel' if mode else 'program'} {' '.join(words)}: {e}; reference {' '.join(registers)}")
        steps += follow.steps
    shaper.close()
    return steps, wrong


def follow_programs(job):
    """Write some programs for one mode, build a font for them, and follow each. Returns (steps, [instructions tested], [skipped], [failures], what is left)."""
    mode, ops, seed, whole = job
    parts, _ = common()
    state, words = starts()[mode], [a for a in parts["words"][:2 * PAGE * FontLinux.pages] if not DOUBLES <= a < DOUBLES + 4096]
    far = sorted(a for a in parts["rom"] if not AREA <= a < AREA + 64 * SIZE)
    base, raw = ground(mode), bytearray(state["raw"])
    # Some have no rule. They stop the machine with a mark, so there is nothing to compare.
    probe = {AREA + 8 * i: op for i, op in enumerate(ops)}
    stop = base.with_code({**products(), **probe}, [], tuple(probe)).trapped
    queue = [op for i, op in enumerate(ops) if AREA + 8 * i not in stop]

    def each(w, op):
        w.retry = None
        try:
            w.test(op)
            if w.retry is not None and w.room():                                  # the condition did not hold: once more without it
                w.test(w.retry)
        except Skip as e:
            w.skipped.append((op, str(e)))
    writers = written(state, raw, words, far, random.Random(seed), queue, each)
    steps, wrong = follow_written(base, mode, state, raw, writers, whole) if writers else (0, [])
    return steps, [op for w in writers for op in w.tested], [s for w in writers for s in w.skipped] + [(0, "stops the machine")] * len(stop), wrong, queue


def follow_places(job):
    """Read these words. Those that can change are also written and read again. Returns (steps, [failures])."""
    mode, places, whole = job
    parts, _ = common()
    state, writable = starts()[mode], set(parts["words"])
    raw, queue = bytearray(state["raw"]), list(places)

    def each(w, a):
        w.put(0, a)
        w.emit(AL | 0x05901000)                                                   # ldr r1, [r0]
        if a in writable:
            w.put(2, w.chance.getrandbits(32))
            w.emit(AL | 0x05802000)                                               # str r2, [r0]
            w.emit(AL | 0x05903000)                                               # ldr r3, [r0]
    writers = written(state, raw, [], [], random.Random(places[0]), queue, each)
    assert not queue
    return follow_written(ground(mode), mode, state, raw, writers, whole)


def places():
    """(memory, constants): one word of each page on the tape, at another place in the page each time, and one of each 256 bytes of constants."""
    parts, _ = common()
    words, chance, constants = parts["words"], random.Random(19), {}
    for a in parts["rom"]:
        constants.setdefault(a >> 8, []).append(a)
    return ([a for i in range(0, len(words), PAGE) for a in [words[i + i // PAGE * 7 % PAGE]] if not DOUBLES <= a < DOUBLES + 4096],
            [chance.choice(sorted(x)) for _, x in sorted(constants.items())])


def jobs(out, seed=19):
    """Every instruction once, in random order, cut into pieces that fill the programs of a font. The words that stand for floating
    point registers are far back on the tape, so moves of those come last, with the whole tape."""
    chance, size = random.Random(seed), PROGRAMS * STEPS * 2 // 5
    for whole in (False, True):
        for mode, ops in out.items():
            ops = sorted(op for op in ops if (op & 0x0e000e00 == 0x0c000a00) == whole)
            chance.shuffle(ops)
            for i in range(0, len(ops), size):
                yield mode, ops[i:i + size], chance.getrandbits(32), whole


def main():
    began = time.time()
    template()
    out, left = material()
    starts()
    work, total = list(jobs(out)), sum(map(len, out.values()))
    if sys.argv[1:]:                                                              # exp19_instructions.py N: only N fonts
        work = work[::max(1, len(work) // int(sys.argv[1]))]
    print(f"prepared in {time.time() - began:.0f} s: {total:,} different instructions in {len(work)} fonts; left out {dict(left)}", flush=True)
    steps, tested, skipped, samples, wrong = 0, set(), Counter(), set(), []
    memory, constants = places()
    with pool() as workers:
        visits = [(i % 2, memory[i::6], True) for i in range(6)] + [(mode, constants[mode::2], False) for mode in (0, 1)]
        visits = [workers.submit(follow_places, job) for job in visits]
        while work:
            again = []
            for (mode, _, seed, whole), (n, good, bad, failed, rest) in zip(work, workers.map(follow_programs, work)):
                steps += n
                tested.update((mode, op) for op in good)
                skipped.update(why for _, why in bad)
                samples.update((why, mode, f"{op:08x}") for op, why in bad if op)
                wrong += failed
                for w in failed:
                    print("FAILED", w[:900], flush=True)
                if rest:
                    again.append((mode, rest, seed + 1, whole))
            work = again
        for v in visits:
            n, failed = v.result()
            steps += n
            wrong += failed
            for w in failed:
                print("FAILED", w[:900], flush=True)
    done = sum(op in out[mode] for mode, op in tested)
    print(f"{steps:,} instructions followed, {done:,} of {total:,} different ones tested, {len(memory):,} pages of memory and {len(constants):,} ranges of constants visited, {len(wrong)} programs failed; not tested {dict(skipped)}; {time.time() - began:.0f} s")
    if not sys.argv[1:]:
        save_json(RESULTS / "exp19_instructions.json", dict(
            font_sha256=digest(FONT), instructions_followed=steps, different_instructions=total, tested=done, wrong=len(wrong),
            pages_of_memory_visited=len(memory), ranges_of_constants_visited=len(constants),
            not_tested=dict(skipped), examples={why: sorted(op for w, _, op in samples if w == why)[:40] for why in skipped if why != "stops the machine"}, left_out=dict(left)))
    assert not wrong


if __name__ == "__main__":
    main()
