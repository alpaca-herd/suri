"""An ARM computer with an operating system, as glyph rules: gmarm.py plus what a kernel needs.

Two modes. The flags cell stands for the whole status register: the four flags, the interrupt bit and
the mode. User and system addresses share the STATE glyphs, and the flags cell tells which rule is
meant. So the two may have twice as many states as there are glyph ids left.

One physical stack. A system call always finds the stack of the kernel empty, so its words simply lie on
top of those of the program. The sp and lr of the other mode wait in two more registers. The kernel also
finds words in the program's stack: the distance from both stack pointers is the depth.

More memory. A group has 60 pages, and the glyph in front of it tells which word of a page is meant. That
takes one lookup for each page and one for each word, instead of one for each pair.

The engine charges the way of its cursor. So actions near the start of a way come before those at its end,
and what only has to be seen is lookahead, where the cursor does not go.

A rule call that makes the text longer by 64 glyphs ends the round, and the kernel pushes a lot. So both top-level
lookups of a round run the machine: the one that drops the junk in front of it, and the one that brings new
junk. Matches are free in both, because the engine compares the lengths of what it has read and written as
unsigned numbers. BALLAST gives the second one the room that dropped junk gives the first.

Most of the time a user types and the machine waits. Then every lookup of every round still goes over the whole
text. The engine has a quick test for glyphs that a lookup cannot begin with, but with thousands of states that
test lets everything pass. So the rounds begin at one glyph of its own, PIVOT, which stands in front of the output.

Floating point registers are words of memory in a page that nothing else uses. Programs move 64-bit
values through them. There is no arithmetic.

Not translated: anything that needs a second kernel stack. There is no change of tasks.
"""
from arm_flow import LR, PC, SP, literal, service
from gmarm import LANES, PAGE, TP, FontArm, Untranslatable, chunks, lanes
import otl

SP2, LR2 = 17, 18                       # sp and lr of the other mode
VECTOR = 8                              # where a system call enters the kernel
QUIET, SYSTEM = 16, 32                  # bits of the flags cell above the four flags: interrupts off, system mode
STATUS = {0: 0x50, QUIET: 0xd0, SYSTEM: 0x53, SYSTEM | QUIET: 0xd3}         # low byte of the status register
PROCESSOR = 0x410fb767                  # what the ARM1176 of the reference machine says that it is
BALLAST = 4000                          # glyphs in front of everything
BLOCK = 4                               # pages that bkpt #4 clears at once
DEVICE = {1: 2, 2: 3, 3: 4, 4: 6}       # bkpt number: what service() calls it


class FontLinux(FontArm):
    pages, share, junks = 60, 16, 60
    banked = (SP2, LR2)
    modes = 4
    sites_most = 512
    kinds_of_head = PAGE
    near_first = True
    pivoted = 1
    minus = (SP, SP2)
    tails = {"LOAD": "MODE.LOAD", "STORE": "MODE.STORE"}
    openings = 2

    def __init__(self, *, system, kernel_stack, doubles, rounds=240, **more):
        """system(address): the code there runs in system mode. kernel_stack: its lowest address, and sp while it is empty.
        doubles: address of the words that stand for d0 to d15. multiply: the routines for umull and smull, for user mode and
        then for system mode."""
        self.is_system, self.kernel_stack, self.doubles = system, kernel_stack, doubles
        super().__init__(kernel=VECTOR, rounds=rounds, **more)

    # --- blocks and states
    @staticmethod
    def trap(op):
        if op & 0xfff000f0 == 0xe1200070:
            return DEVICE.get(op >> 4 & 0xfff0 | op & 15)
        return service(op)

    @staticmethod
    def long_product(op):
        """umull to smlal, smmul, smlaxy and smulxy: all by way of the 64-bit product."""
        return op >> 28 != 15 and (op & 0x0f8000f0 == 0x00800090 or op & 0x0ff000d0 == 0x07500010 or op & 0x0f900090 == 0x01000080 and op >> 21 & 3 in (0, 3))

    @classmethod
    def inflation(cls, op):
        # strexd, vldr and vmov to d write two words, more than the method below knows. A long product saves five registers.
        return (super().inflation(op) + 3 * (op & 0x0ff00ff0 == 0x01a00f90) + 6 * (op & 0x0f300f00 == 0x0d100b00 or op & 0x0ff00fd0 == 0x0c400b10)
                + 20 * cls.long_product(op))

    def system(self, label):
        return int(self.is_system(label[0] if isinstance(label, tuple) else label))

    def mode(self, g):
        """0 or 1, from a glyph of the flags cell."""
        return (g - self.base["F"]) // SYSTEM

    def by_mode(self):
        return {g: 1 + self.mode(g) for g in self.digits("F")}

    def wide_store(self, op):
        """stm to the stack without moving sp, of more words than one rule may expand."""
        return op >> 28 != 15 and op & 0x0e7f0000 == 0x080d0000 and 3 * bin(op & 0xffff).count("1") > self.room

    def phases(self, a, op):
        return super().phases(a, op) + ["rest"] * self.wide_store(op)

    def plan(self, code, starts, jumps):
        super().plan(code, starts, {*jumps, *(self.constants[literal(a, op)] for a, op in code.items() if self.far_jump(op))})
        self.parts = [[x for x in self.labels if self.system(x) == mode] for mode in (0, 1)]
        self.number = {x: i for part in self.parts for i, x in enumerate(part)}     # targets of indirect jumps still come first
        first = set(self.indirect)
        self.numbers = max(sum(x in first for x in part) for part in self.parts)
        self.follow = [({}, {}, {}), ({}, {}, {})]

    @staticmethod
    def far_jump(op):
        """ldr pc, =address"""
        return op & 0xff7ff000 == 0xe51ff000

    def width(self):
        return max(map(len, self.parts))

    def high_parts(self):
        return -(-self.numbers // 128) or 1

    # --- the lookup list has room for 64 KB. Two ways to need fewer lookups, for a few more steps
    def stack_word(self, w, act):
        """Mark the word, then do what is to be done at the marked word: one lookup for each depth and one for each action."""
        if act == "MARK.K":
            return super().stack_word(w, act)
        k = self[act] if isinstance(act, str) else act
        do = [(1, self["UNMARK.SK"])] + ([] if act == "UNMARK.SK" else [(1, self["OPEN.K"]), (1, k)])
        there = ("TOP", self.once(f"ON.{k}", lambda: [otl.context([self.top], [self.sk0], do)], see=self.sk0, stop="wall"))
        return [there] if act == "UNMARK.SK" else super().stack_word(w, "MARK.K") + [there]

    def shift_carry(self, o):
        """The last bit shifted out, taken from U instead of each register."""
        if o[0] in ("const", "reg"):
            return super().shift_carry(o)
        return self.get_u(o[1]) + super().shift_carry((o[0], "U", *o[2:]))

    # --- the status register
    def flags(self):
        super().flags()
        f0, sf, every = self.base["F"], self.base["SF"], range(self.sizes["F"])
        for name, turn in (("IRQ.OFF", lambda v: v | QUIET), ("IRQ.ON", lambda v: v & ~QUIET), ("ENTER", lambda v: v & 15 | QUIET | SYSTEM)):
            self.define(name, otl.single({f0 + v: f0 + turn(v) for v in every}))
        self.define("LEAVE", otl.chain_classes(self.digits("F"), {0: [((), (), (v + 1,), self.put(v)) for v in range(16)]},
                                               ahead={sf + v: v + 1 for v in range(16)}), see=self.digits("SF"))
        back = lambda name, value: self.define(name, otl.chain_classes(self.all, {0: [
            ((x + 1,), (), (), self.put(x)) for x in sorted({value(v) for v in every})]}, back={f0 + v: value(v) + 1 for v in every}), see=self.digits("F"), stop=None)
        back("STATUS.0", lambda v: STATUS[v & 48])
        back("STATUS.3", lambda v: (v & 15) << 4)
        self.define("SAVED.3", otl.chain_classes(self.all, {0: [((), (), (v + 1,), self.put(v << 4)) for v in range(16)]},
                                                 ahead={sf + v: v + 1 for v in range(16)}), see=self.digits("SF"))
        clear = [(i, k) for i in (1, 2) for _, k in self.put(0)]
        self.macro("STATUS", [(0, self["STATUS.0"]), *clear, (3, self["STATUS.3"])])
        self.macro("SAVED", [*self.put(STATUS[0]), *clear, (3, self["SAVED.3"])])

    def control(self, r):
        """The interrupt bit := the one in register r. Any other mode than the present one stops the machine."""
        b = self.base[f"R{r}.0"]
        return ("F", self.once(f"CONTROL.{r}", lambda: [otl.chain_classes(self.digits("F"), {0: [
            ((), (), (1,), [(0, self["IRQ.ON"])]), ((), (), (2,), [(0, self["IRQ.OFF"])])]}, ahead={b + STATUS[SYSTEM]: 1, b + STATUS[SYSTEM | QUIET]: 2}),
            otl.chain(self.digits("F"), records=[(0, self["BLANK"])])], see=self.digits(f"R{r}.0")))

    def save(self, r):
        """The saved status := register r, which must describe user mode."""
        low, high = self.base[f"R{r}.0"], self.base[f"R{r}.3"]
        return ("SF", self.once(f"SAVE.{r}", lambda: [otl.chain_classes(self.digits("SF"), {0: [
            ((1 + v, 20), (), (), self.put(v)) for v in range(16)]}, back={low + STATUS[0]: 20, **{high + (v << 4): 1 + v for v in range(16)}}),
            otl.chain(self.digits("SF"), records=[(0, self["BLANK"])])], see=[*self.digits(f"R{r}.0"), *self.digits(f"R{r}.3")], stop=None))

    # --- memory
    def more_ways(self):
        """After a word was stored: the number of its group."""
        return [f"P{big}" for big in range(self.groups())]

    def sweeping(self):
        """A group may hold many marks, so this is a tree of calls. A chain of them could nest too deep."""
        see = [*self.heads, self.dirty]
        for n in range(4):
            act = [(1, self["CLEAN"])] if not n else [(0, self[f"SWEEP.{n - 1}"])] * 4
            self.define(f"SWEEP.{n}" if n < 3 else "SWEEP", otl.context(self.heads, [[self.dirty]], act), see=see, stop="wall")

    def selection(self):
        P, one, heads = [self.page, self.dirty], self.attachment[3], self.heads
        kinds = {**{g: 1 + w for w, g in enumerate(heads)}, **dict.fromkeys(P, 20)}
        for w in range(PAGE):
            self.define(f"HEAD.{w}", otl.single_to(heads, heads[w]))
            self.define(f"PICK.{w}", otl.context(P, [one] * (w + 1), [(0, self["DIRTY"]), (w + 1, self["MARK.M"])]), see=one, stop=None)
            self.define(f"WRITE.{w}", otl.context(P, [one] * (w + 1), [(w + 1, self["PUT.M"])]), see=one, stop=None)
        for k in range(min(self.pages, -(-len(self.words) // PAGE))):
            clean = [(j, self["CLEAN"]) for j in range(1, k + 2)]
            for name, before, act in (("SELECT", clean, "PICK"), ("STORE", [], "WRITE")):
                self.define(f"{name}.IN.{k}", *otl.classes(heads, kinds, {1 + w: [((20,) * (k + 1), [*before, (k + 1, self[f"{act}.{w}"])])] for w in range(PAGE)}),
                            see=[*heads, *P], stop=None)

    def picking(self, n, at):
        big, k, w = self.place(n)
        return ([(1, self["WAY.M"]), *((at + m, self["SWEEP"]) for m in range(big)), (at + big, self[f"HEAD.{w}"]), (at + big, self[f"SELECT.IN.{k}"])],
                [(1, self[f"WAY.P{big}"]), (at + big, self[f"HEAD.{w}"]), (at + big, self[f"STORE.IN.{k}"])])

    def note(self, first, ways, marked):
        return otl.chain(first, inputs=[ways], ahead=[marked], records=[(1, self["WAY.K"])])

    def pending(self, ways):
        """At TOP, after a store to this group: if it met a one-glyph word, expand and write it."""
        for big in range(self.groups()):
            self.define(f"PENDING.{big}", otl.chain([self.top], ahead=[self.heads] * (big + 1) + [[self.pending_m]], records=[(0, self["COMMIT.PUTW.1"])]),
                        see=[*self.heads, self.pending_m], stop="wall")

    def committing(self, name):
        if name != "PUTW":
            return super().committing(name)
        after = {self.way["N"]: "COMMIT.PUTW.1", **{self.way[f"P{big}"]: f"PENDING.{big}" for big in range(self.groups())}}
        return [otl.chain_classes([self.top], {0: [((1 + i,), (), (), [(0, self[n])]) for i, n in enumerate(after.values())]}, back={g: 1 + i for i, g in enumerate(after)})]

    def commit_sees(self, name, ways):
        return [*ways, *self.heads] if name == "PUTW" else ways         # the heads only end a search to the right

    def pointers(self):
        super().pointers()
        t, lane = self.t_digits, self.lane
        self.define("BELOW", otl.context(t[1], [self.all, self.all, [g for g in t[3] if lane(g, 3) > 127]], [(0, self["LOST"])]))
        at = {"T": 0, **{f"T{i}": LANES.index(i) for i in (0, 2, 3)}}
        found = [(0, self[n]) for n in ("DISTANCE", "FOUND", "NOTE")]
        self.macro("OWN", [*((0, self[n]) for n in ("NORM", "SUBSP.1", "BELOW")), *found])
        # Depth of a word in the program's stack, seen from the kernel: (address - its sp) + (top - sp).
        self.macro("CROSS", [*((0, self[n]) for n in ("NORM", f"SUB{SP2}.1", "BELOW", "NORM", "SUBSP.1", "NORM")),
                             *((at[h], k) for h, k in self.addk(self.kernel_stack[1])), *found])
        for name, *each in (("MODE.LOAD", "OFFSET", "CROSS"), ("MODE.STORE", "OFFSET.ST", "CROSS"), ("MODE.OWN", "LOST", "OWN")):
            self.define(name, otl.chain_classes(t[1], {0: [((1 + mode,), (), (), [(0, self[n])]) for mode, n in enumerate(each)]}, back=self.by_mode()),
                        see=self.digits("F"), stop=None)
        self.wiping()

    def elsewhere(self, name):
        low, top = self.kernel_stack
        assert low >> 16 == top >> 16
        return [otl.context(self.byte(1, lambda v: low >> 8 & 255 <= v <= top >> 8 & 255), [self.t_digits[0], self.byte(2, lambda v: v == top >> 16)],
                            [(0, self["MODE.OWN"])])]

    def wiping(self):
        """bkpt #4 clears the 256 bytes at T. That works where 64 neighbouring words also lie side by side on the tape."""
        t, lane, P, heads, one, u1 = self.t_digits, self.lane, [self.page, self.dirty], self.heads, self.attachment[3], self.digits("U1")
        size, fit, groups = BLOCK * PAGE, self.pages // BLOCK, range(self.groups())
        blocks = {w[0] >> 8: divmod(i // size, fit) for i in range(0, len(self.words), size) for w in [self.words[i:i + size]]
                  if not w[0] & 255 and w == list(range(w[0], w[0] + 4 * size, 4))}
        self.define("WIPE.WORD", otl.context([*self.digits("M0"), *self.digits("SM0")], [self.all] * 3, [(i, self["ZERO"]) for i in range(4)]))
        self.define("WIPE.PAGE", otl.context(P, [one] * PAGE, [(w + 1, self["WIPE.WORD"]) for w in range(PAGE)]), see=one, stop=None)
        self.define("WIPE.HERE", *otl.classes(heads, {**{heads[q]: 1 + q for q in range(fit)}, **dict.fromkeys(P, 20)}, {
            1 + q: [((20,) * (BLOCK * (q + 1)), [(BLOCK * q + 1 + j, self["WIPE.PAGE"]) for j in range(BLOCK)])] for q in range(fit)}), see=[*heads, *P], stop=None)
        for q in range(fit):                                # U1 holds the number of the group
            self.define(f"WIPE.{q}", *otl.classes(t[0], {**{u1[b]: 1 + b for b in groups}, **dict.fromkeys(heads, 400)}, {0: [
                ((1 + b, *[400] * (b + 1)), [(2 + b, self[f"HEAD.{q}"]), (2 + b, self["WIPE.HERE"])]) for b in groups] or [((999,), [])]}), see=[*u1, *heads], stop=None)
        kinds = {**{g: 1 + lane(g, 1) for g in t[1]}, **{g: 600 for g in t[0] if not lane(g, 0)}, **{g: 300 + lane(g, 2) for g in t[2]},
                 **{g: 700 for g in t[3] if not lane(g, 3)}}
        rules = {}
        for p, (big, q) in sorted(blocks.items()):          # from T1: T0, T2, T3, WAY, U0, U1
            rules.setdefault(1 + (p & 255), []).append(((600, 300 + (p >> 8), 700, 0, 0, 0), [*((6, k) for _, k in self.put(big)), (1, self[f"WIPE.{q}"])]))
        self.define("WIPE", *otl.classes(t[1], kinds, rules), otl.context(t[1], [], [(0, self["LOST"])]))

    # --- instructions
    def handle(self, name, lookup):
        """TP and the registers of the other mode have no place of their own in a STEP rule. They lie right behind KLR."""
        if name in self.at:
            return super().handle(name, lookup)
        see = [*self.digits(f"{name}.0"), self.blank[f"{name}.0"]]
        return self.at["KLR"], self.once(f"FAR.{name}.{lookup}", lambda: [otl.context(self.digits("KLR"), [see], [(1, lookup)])], see=see, stop=None)

    def one(self, a, op, tag, s):
        if op & 0xfd70f000 == 0xf550f000 or op == 0xf57ff01f:                    # pld, and clrex: strex never fails here
            return self.then(a + 4)
        if op in (0xf10c0080, 0xf1080080):                                       # cpsid i, cpsie i
            return [("F", self["IRQ.OFF" if op & 0x40000 else "IRQ.ON"])] + self.then(a + 4)
        return super().one(a, op, tag, s)

    def instruction(self, a, op, tag, s, after):
        rn, rd, rm = op >> 16 & 15, op >> 12 & 15, op & 15
        word = op & 0x0fffffff
        if word & 0x0fff0fff == 0x010f0000:                                      # mrs rd, cpsr
            return [(f"R{rd}", self["STATUS"])] + self.then(after)
        if word & 0x0f1f0f10 == 0x0e070f10:                                      # barriers and caches
            return self.then(after)
        if word & 0x0fff0fff == 0x0e100f10:                                      # mrc: processor
            return self.constant(f"R{rd}", PROCESSOR) + self.then(after)
        if word & 0x0fff0fff == 0x0e0d0f70:                                      # mcr: thread pointer
            return [(f"R{TP}", self.write(f"R{rd}"))] + self.then(after)
        if word & 0x0f800ff0 == 0x01800f90 or word & 0x0f800fff == 0x01800f9f:
            return self.exclusive(word >> 20 & 7, rn, rd, rm) + self.then(after)
        if self.far_jump(op):
            return self.then(self.constants[literal(a, op)])
        if word & 0x0fff0003 == 0x05ad0000:                                      # str rd, [sp, #k]!
            k = op & 0xfff
            return self.stack_store(rd, k, "w") + self.pop_words(k // 4) + self.move_sp(k) + self.then(after)
        if word & 0x0f200f00 == 0x0d000b00 or word & 0x0fe00fd0 == 0x0c400b10:
            return self.double_move(a, op) + self.then(after)
        if self.system(a):
            if word == 0x01b0f00e:                                               # movs pc, lr
                return self.leave()
            if word & 0x0fff0fff == 0x014f0000:                                  # mrs rd, spsr
                return [(f"R{rd}", self["SAVED"])] + self.then(after)
            if word & 0x0ffffff0 == 0x0121f000:                                  # msr cpsr_c, rm
                return [self.control(rm)] + self.then(after)
            if word & 0x0ffffff0 == 0x016ff000:                                  # msr spsr_fsxc, rm
                return [self.save(rm)] + self.then(after)
            if word & 0x0e400000 == 0x08400000:
                return self.user_registers(op) + self.then(after)
        if self.long_product(op):
            return self.product(a, op, tag, after)
        if self.wide_store(op):
            half = self.room // 3
            words = [(r, 4 * j) for j, r in enumerate(r for r in range(16) if op >> r & 1)]
            out = [x for r, k in (words[half:] if tag == "rest" else words[:half]) for x in self.stack_store(r, k + 4 * (op >> 24 & 1), "w")]
            if not op >> 23 & 1:
                raise Untranslatable("stack multiple")
            return out + self.then(after if tag == "rest" else (a, "rest"))
        return super().instruction(a, op, tag, s, after)

    def exclusive(self, kind, rn, rd, rm):
        """ldrex, strex and their relatives. Nothing can come in between, so a store always succeeds, except the one that
        only ends a reservation: the kernel stores the address itself there."""
        load, size = kind & 1, {0: "w", 1: "d", 2: "b", 3: "h"}[kind >> 1]
        if not load and rm == rn:
            return self.constant(f"R{rd}", 1)
        r = rd if load else rm
        pair = [(r, 0)] if size != "d" else [(r, 0), (r + 1, 4)]
        if load and rn == r:
            pair.reverse()
        act = self.load if load else self.store
        out = [x for reg, k in pair for x in act(reg, self.get(rn) + self.addk(k), "w" if size == "d" else size)]
        return out if load else out + self.constant(f"R{rd}", 0)

    def double_move(self, a, op):
        """vldr, vstr, and vmov between d and two registers."""
        at = lambda d, i: self.t("ZERO4") + self.addk(self.doubles + 8 * d + i)      # T := address of one half of d
        put = self.t("CHECKW", "STORE") + [("T3", self["PUTW.W"]), ("TOP", self["COMMIT.PUTW"])]
        rn, is_load, out = op >> 16 & 15, op >> 20 & 1, []
        if op & 0x0fe00fd0 == 0x0c400b10:
            for r, i in ((op >> 12 & 15, 0), (rn, 4)):
                out += (self.load if is_load else self.store)(r, at(op >> 1 & 16 | op & 15, i), "w")
            return out
        d, k = op >> 18 & 16 | op >> 12 & 15, (1 if op >> 23 & 1 else -1) * 4 * (op & 255)
        for i in (0, 4):
            if rn == PC:
                out += self.constant("U", self.constants[a + 8 + k + i]) + at(d, i) + put
                continue
            there = self.get(rn) + self.addk(k + i)
            source, target = (there, at(d, i)) if is_load else (at(d, i), there)
            out += [*source, *self.t("CHECKW", "LOAD"), ("U", self["READ.S"]), ("T3", self["FREE"]), *target, *put]
        return out

    # --- rrx: the carry comes in from the left
    def operand(self, a, op):
        if not op >> 25 & 1 and op & 0xff0 == 0x060 and op & 15 != PC and not op >> 20 & 1:
            return "shift", op & 15, 1, 1, "carry"
        return super().operand(a, op)

    def shifted(self, o):
        if o[4:] != ("carry",):
            return super().shifted(o)
        carry = self.once("CARRYIN", lambda: [otl.chain_classes(self.all, {0: [((1,), (), (), [(0, self["ORR.1.8"])])]}, back={
            g: 1 for v, g in enumerate(self.digits("F")) if v & 2})], see=self.digits("F"), stop=None)
        return super().shifted(o[:4]) + [("T3", carry)]

    def user_registers(self, op):
        """ldm and stm that mean the sp and lr of the program."""
        pre, up, back, is_load, rn = op >> 24 & 1, op >> 23 & 1, op >> 21 & 1, op >> 20 & 1, op >> 16 & 15
        regs = [{SP: SP2, LR: LR2}.get(r, r) for r in range(16) if op >> r & 1]
        if back or PC in regs:
            raise Untranslatable("exception return")
        first = (4 if pre else 0) if up else -4 * len(regs) + (0 if pre else 4)
        order = sorted(enumerate(regs), key=lambda x: x[1] == rn)                # the base goes last
        act = self.load if is_load else self.store
        return [x for j, r in order for x in act(r, self.get(rn) + self.addk(first + 4 * j), "w")]

    # --- between the modes
    def jump_there(self, label):
        return [("STATE", self["GO.J"]), *(("STATE", k) for _, k in self.jump_to(self.number[label]))]

    def enter(self, after):
        """svc: the other sp and lr, the old flags are saved, and the kernel begins at its vector."""
        swap = [("T", self.fetch(f"R{SP}", True)), (f"R{SP}", self.fetch(f"R{SP2}")), (f"R{SP2}", self.write("T")), (f"R{LR2}", self.write(f"R{LR}"))]
        return [*swap, *self.constant(f"R{LR}", after), ("SF", self["SAVEF"]), ("F", self["ENTER"]), *self.jump_there(VECTOR)]

    def leave(self):
        """movs pc, lr: back to the program. The stack of the kernel must be empty."""
        cells = [[self.digit(n, b)] for n, b in zip(self.R[SP2], lanes(self.kernel_stack[1]))]
        empty = self.once("EMPTY", lambda: [otl.context(self.digits("KLR"), cells, []), otl.context(self.digits("KLR"), [], [(0, self["BLANK"])])],
                          see=[g for n in self.R[SP2] for g in self.digits(n)], stop=None)
        swap = [("U", self.fetch(f"R{SP}")), (f"R{SP}", self.fetch(f"R{SP2}")), (f"R{SP2}", self.write("U"))]
        return [("T", self.fetch(f"R{LR}", True)), (f"R{LR}", self.fetch(f"R{LR2}")), *swap, ("KLR", empty), ("F", self["LEAVE"]), *self.indirect_jump()]

    def service(self, a, number, s, after):
        if number == 0:
            return self.enter(after)
        if number == 6:
            return self.get(0) + self.t("WIPE") + self.then(after)
        return super().service(a, number, s, after)

    # --- products
    def routine(self, a, signed):
        return self.multiply[2 * self.system(a) + signed]

    def product(self, a, op, tag, after):
        if op & 0x0fa000f0 == 0x00800090 or op & 0x0fc000f0 == 0x00000090:       # umull, smull, mul, mla
            return super().product(a, op, tag, after)
        return self.composed(a, op, tag, after)

    def composed(self, a, op, tag, after):
        """umlal and smlal add the product to a pair of registers, smmul keeps its upper half, smlaxy multiplies halves."""
        rd, ra, rs, rm = op >> 16 & 15, op >> 12 & 15, op >> 8 & 15, op & 15
        high, half = op & 0x0ff000d0 == 0x07500010, op & 0x0f900090 == 0x01000080
        plain = half and op >> 21 & 3 == 3                                       # smulxy adds nothing
        used = (0, 1, 2, 3, 12)
        if PC in (rd, rs, rm) or high and (ra != PC or op >> 5 & 1) or op >> 20 & 1 and not high:
            raise Untranslatable("odd product")
        if tag is None:
            out = [("SF", self["SAVEF"])] + self.insert(used)
            if half:
                pairs = [(rm, op >> 5 & 1), (rs, op >> 6 & 1)]
                if rs == 12:
                    pairs.reverse()
                if rm == rs == 12:
                    raise Untranslatable("odd product")
                for (r, upper), to in zip(pairs, (12, 1)):
                    out += (self.get_u(r) + [("T", self.shift(3, 16))] if upper else self.get(r)) + self.put_t(to) + [(f"R{to}", self["SIGN16"])]
                out += self.get(12) + self.put_t(0)
            else:
                out += self.get(rm) + self.get_u(rs) + self.put_t(0) + [("R1", self.write("U"))]
            signed = 1 if high or half else op >> 22 & 1
            return out + self.site((a, "product")) + self.then(self.routine(a, signed))

        def old_u(r):
            """U := what the register held before."""
            if r not in used:
                return self.get_u(r)
            w = used.index(r)
            return self.stack_word(w, "MARK.K") + [("U", self["READ.SK"])] + self.stack_word(w, "UNMARK.SK")
        if high:
            out = self.get(3)
        elif half:
            out = self.get(2) + ([] if plain else old_u(ra) + self.t("ADD.0"))
        else:
            out = self.get(2) + old_u(ra) + self.t("ADD.0") + [("F", self["FLAGS"])] + self.put_t(2)
            out += self.get(3) + old_u(rd) + self.t("ADD.F") + self.put_t(3) + self.get(2) + self.get_u(3)
        for r in used:
            out += [(f"R{r}", self["READ.K"]), *self.pop_words(1)]
        out += [("F", self["LOADF"])] + self.put_t(rd if high or half else ra)
        return out + ([] if high or half else [(f"R{rd}", self.write("U"))]) + self.then(after)

    # --- the plan as rules
    def rules(self):
        out = []
        for mode, part in enumerate(self.parts):
            self.go, self.take, self.more = self.follow[mode]
            out += self.rule_tables(part, mode)
        return out

    def successors(self):
        for i, name in enumerate(("GO", "TAKE", "MORE")):
            for mode in (0, 1):
                m = self.follow[mode][i] or {self.first_state: self.jump}
                self.define(f"{name}.{mode}", *(otl.single(dict(part)) for part in chunks(sorted(m.items()), 15000)))
            self.define(name, otl.chain_classes(self.run, {0: [((), (), (1 + mode,), [(0, self[f"{name}.{mode}"])]) for mode in (0, 1)]}, ahead=self.by_mode()),
                        see=self.digits("F"))

    def jump_tables(self):
        super().jump_tables(self.numbers, {g: 700 + self.mode(g) for g in self.digits("F")})

    def jumping(self, a):
        return (700 + self.system(a),)

    # --- the tape
    def running(self):
        return otl.context(self.pivots, [self.run], [(1, self["STEP"])] if self.single else [(1, self["RUN"])] * 4)

    def meanwhile(self):
        return [] if self.single else [otl.chain(self.pivots, inputs=[self.run], records=[(1, self["RUN"])] * 4)]

    def initial_run(self, start):
        run = super().initial_run(start)
        if self.single:
            return [*self.pivots, *run]
        front = 1 + 60 * self.junks             # ANCHOR and the junk
        return [*[self.ballast] * BALLAST, *run[:front], *self.pivots, *run[front:]]

    def opening(self):
        """The memory is almost the same for every start, so its groups are glyphs of their own at first. They take their
        place behind the typed keys, at the first padding character: the way to the next key has to be short."""
        self.ballast = self.glyphs("BALLAST")
        parts, front, rules = {}, {}, []
        for i, (b, start) in enumerate(zip(self.begin, self.starts)):
            run = self.initial_run(start)
            cuts = [j for j, g in enumerate(run) if g in self.heads] + [len(run)]
            memory = []
            for j, k in zip(cuts, cuts[1:]):
                piece = tuple(run[j:k])
                if piece not in parts:
                    parts[piece] = self.glyphs("PART")
                memory.append(parts[piece])
            front[b] = run[:cuts[0]]
            rules.append(((1 + i,), (), (), [(0, self.define(f"MEMORY.{i}", otl.multiple({self.pad: [*memory, self.pad]})))]))
        tables, batch, size = [otl.multiple({b: out}) for b, out in front.items()], {}, 0
        for piece, g in parts.items():
            if size + 2 * len(piece) > 60000:
                tables.append(otl.multiple(batch))
                batch, size = {}, 0
            batch[g] = list(piece)
            size += 2 * len(piece) + 8
        begin = {b: 1 + i for i, b in enumerate(self.begin)}
        return [(0, self.marks(self.begin), [otl.chain_classes([self.pad], {0: rules}, back=begin)]), (0, None, [*tables, otl.multiple(batch)])]
