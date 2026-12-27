"""32-bit ARM machine code, translated to glyph rules. See gm.py for the idea.

The run is [printed text][STATE F T U registers latches][TOP, recent stack][memory][old stack][keys].
A register is four glyphs, one per byte. T and U are the operands of the byte-wise adder.

Copying to the left is cheap, because a rule at the destination can look ahead and HarfBuzz
fetches the next visible glyph once for a whole rule set. To the right each rule searches back on
its own, so values are written two bits at a time, with four rules each.

The stack is physical: pushing inserts glyphs behind TOP, popping deletes them. A word at
[sp, #4n] is always the n-th stack word, however deep the stack is. Other memory is an
ordered list of words, the busiest first.

Every address that has no rule turns T into NOWHERE. No rule accepts that glyph, nothing
replaces it, and the machine stops instead of computing with a wrong value.
"""
from collections import defaultdict
from copy import copy

from fontTools.ttLib.tables._g_l_y_f import Glyph, GlyphComponent

from arm_flow import LR, PC, SP, branch, is_call, service, writes_pc
from gm import Machine
import otl
import pixels

ORDER = (3, 0, 2, 1, 12, 4, 5, 6, 7, 8, 9, 10, 11, 14, 13)   # registers, busiest first, sp next to the stack
TP = 16                     # the thread pointer, kept like a register
LANES = (1, 0, 2, 3)        # tape order of the bytes of T: address dispatch starts at byte 1
THANDLE = {1: "T", 0: "T0", 2: "T2", 3: "T3"}
ROWS, CELL, LINE, EM, DOT = 50, 192, 320, 320, 32
STARTS, PAD, SCRIPTS = "\u00a7\u00b6", "\u00b7", "\u0391\u3042"
ENTER = "`"
PAGE, PAGES = 15, 16        # words per page, pages per group
FULL = 0xffffffff


def lanes(v):
    return [v >> 8 * i & 255 for i in range(4)]


def chunks(items, n):
    items = list(items)
    return [items[i:i + n] for i in range(0, len(items), n)]


class Untranslatable(Exception):
    pass


class FontArm(Machine):
    def __init__(self, *, code, starts, rom, words, jumps, kernel, multiply, constants, unaligned=(),
                 rounds=400, single=False, states=None):
        """code: {address: instruction}. rom: {word address: value}. words: writable words outside
        the physical stack, in tape order. jumps: possible targets of indirect jumps. constants:
        {address: value} of literals. multiply: kernel routines for umull and smull.
        starts: [dict(pc, registers, flags, stack, front, memory, tls, klr, screen)], one per start
        character. single: one instruction per block and per top-level lookup, for tests.
        states: make a template with room for that many states, to be completed by with_code()."""
        super().__init__(1 + rounds + 2)
        self.rom, self.words = rom, words
        self.kernel, self.multiply, self.constants = kernel, multiply, constants
        self.unaligned, self.rounds, self.single = set(unaligned), rounds, single
        self.outs = [f"O{r}" for r in range(ROWS)]
        self.R = {r: [f"R{r}.{i}" for i in range(4)] for r in (*ORDER, TP)}
        self.T, self.U, self.Q = ([f"{k}{i}" for i in range(4)] for k in "TUQ")
        memory = [f"{k}{i}" for k in ("K", "M", "SK", "SM") for i in range(4)]
        registers = [n for r in self.R for n in self.R[r]]
        self.cell_types([*self.T, *self.U, "F", "SF", "COL", "ROW", "KLR", "CR", *registers, *self.Q, *memory, *self.outs],
                        {"T0": 512, "T1": 512, "T2": 512, "T3": 1024, "F": 16, "SF": 16, "ROW": ROWS, "COL": 128, "CR": 128,
                         **{o: 128 for o in self.outs}})
        self.resting.update(g for i in range(4) for g in [*self.digits(f"M{i}"), self.blank[f"M{i}"]])
        self.way = {k: self.glyphs(f"WAY.{k}") for k in ("M", "K", "Q")}          # where the last load found its word
        self.group, self.page, self.dirty = self.glyphs("PP"), self.glyphs("P"), self.glyphs("PX")
        self.top, self.busy, self.dead = self.glyphs("TOP"), self.glyphs("TOP.BUSY"), self.glyphs("TOP.DEAD")
        self.nowhere, self.jump = self.glyphs("NOWHERE"), self.glyphs("J")
        self.key, self.eaten = self.glyphs("KEY", 128), self.glyphs("EATEN")
        self.begin = [self.glyphs("BEGIN") for _ in STARTS]
        self.slot, self.nul, self.shape, self.void = self.glyphs("SLOT"), self.glyphs("NUL"), self.glyphs("SHAPE", 128), self.glyphs("VOID")
        self.stops = {n: self.glyphs(n) for n in ("WAIT", "HALT")}
        self.cursor, self.failed = self.glyphs("CURSOR", ROWS), self.glyphs("ERROR", ROWS)
        self.near = ["STATE", "F", *(f"T{i}" for i in LANES), *self.U, *(n for r in ORDER for n in self.R[r]),
                     *self.Q, "WAY", "COL", "ROW", "SF", "KLR", *self.R[TP]]
        handles = ["STATE", "F", "T", "T0", "T2", "T3", "U", *(f"R{r}" for r in ORDER), "COL", "ROW", "SF", "KLR", "TOP"]
        self.at = {h: i for i, h in enumerate(handles)}
        self.shown = {"F": "F", "T": "T1", "T0": "T0", "T2": "T2", "T3": "T3", "U": "U0", "COL": "COL", "ROW": "ROW", "SF": "SF",
                      "KLR": "KLR", **{f"R{r}": f"R{r}.0" for r in ORDER}}
        self.room = 64 - len(handles)       # glyphs a rule may insert before HarfBuzz abandons it
        self.plan(code, starts, jumps)
        self.jx = self.glyphs("JX", 128 if states else self.high_parts())
        self.first_state = self.glyphs("S", states or len(self.labels))
        self.run = range(self.first_state, self.count)
        self.all = range(1, self.count)
        self.cells()
        self.copies()
        self.adder()
        self.logic()
        self.flags()
        self.stack_operations()
        self.memory_operations()
        self.console()
        if not states:
            self.steps()

    def with_code(self, code, starts, jumps):
        """A finished machine that shares the lookups of this template."""
        new = copy(self)
        for name in ("tables", "index", "sets", "set_index"):
            setattr(new, name, copy(getattr(self, name)))
        new.plan(code, starts, jumps)
        if len(new.labels) > len(new.run) or new.high_parts() > 128:
            raise OverflowError(f"{len(new.labels)} states")
        new.steps()
        return new

    # --- blocks and states
    @staticmethod
    def growth(op):
        """Stack words this instruction adds (positive) or drops (negative), if it says so itself."""
        if op & 0x0fff0000 == 0x092d0000:                                       # push {...}
            return bin(op & 0xffff).count("1")
        if op & 0x0fff0000 == 0x08bd0000:                                       # pop {...}
            return -bin(op & 0xffff).count("1")
        if op & 0x0ffff000 in (0x024dd000, 0x028dd000):                         # sub sp, sp, #k and add
            rot = (op >> 8 & 15) * 2
            v = op & 255
            v = (v >> rot | v << 32 - rot) & FULL if rot else v
            return v // 4 if op & 0x0ffff000 == 0x024dd000 else -(v // 4)
        if op & 0x0f7f0000 == 0x052d0000 and not op >> 23 & 1:                  # str rX, [sp, #-k]!
            return (op & 0xfff) // 4
        if op & 0x0fff0000 == 0x049d0000:                                       # ldr rX, [sp], #k
            return -((op & 0xfff) // 4)
        if op & 0x0f7f00f0 == 0x016d00f0 and not op >> 23 & 1:                  # strd rX, [sp, #-k]!
            return (op >> 4 & 0xf0 | op & 15) // 4
        if op & 0x0fff00f0 == 0x00cd00d0:                                       # ldrd rX, [sp], #k
            return -((op >> 4 & 0xf0 | op & 15) // 4)
        return 0

    @staticmethod
    def moves_stack(op):
        """sp := something other than sp plus a constant."""
        if op >> 28 == 15 or op & 0x0c000000 or op >> 12 & 15 != SP or op & 0x01900000 == 0x01000000 or op & 0x02000090 == 0x90:
            return False
        kind = op >> 21 & 15
        return kind not in (8, 9, 10, 11) and not (kind in (2, 4) and op >> 16 & 15 == SP and op >> 25 & 1)

    @staticmethod
    def long_product(op):
        return op >> 28 != 15 and op & 0x0f8000f0 == 0x00800090

    def phases(self, a, op):
        """Extra states of an instruction that needs more than one."""
        out = ["then"] if op >> 28 < 14 and (branch(a, op) is None or is_call(op)) else []
        if self.long_product(op):
            out.append("product")
        if a in self.unaligned and op & 0x0c500000 == 0x04100000:               # a word load
            out.append("second")
        if self.moves_stack(op):
            out += ["drop", "done", "grow"]
        if op & 0x0fff0000 == 0x092d0000 and self.growth(op) * 4 > self.room:
            out.append("rest")
        return out

    def ends(self, a, op):
        """True if the next instruction cannot belong to the same block."""
        return bool(self.single or branch(a, op) is not None or is_call(op) or writes_pc(op) or service(op) is not None
                    or self.phases(a, op) or 4 * self.growth(op) > self.room)

    def plan(self, code, starts, jumps):
        """Split the code into blocks and number their states, indirect targets first."""
        self.code, self.starts, self.trapped = code, starts, {}
        self.sites = sorted({s["klr"] for s in starts if s["klr"] in code})       # a start may lie inside the kernel
        targets = {a for a in jumps if a in code} | {a + 4 for a, op in code.items() if service(op) == 0 and a + 4 in code} | set(self.sites)
        lead = targets | {s["pc"] for s in self.starts} | {self.kernel, *self.multiply}
        for a, op in code.items():
            t = branch(a, op)
            if t in code:
                lead.add(t)
            if service(op) == 2:        # printing moves STATE, so it needs a rule of its own
                lead.add(a)
            if self.ends(a, op) and a + 4 in code:
                lead.add(a + 4)
        # A rule that inserts too many glyphs is abandoned by the engine, so cut it earlier.
        work = list(lead)
        while work:
            a, room = work.pop(), self.room
            while a in code:
                n = 4 * self.growth(code[a])
                if n > room and room < self.room:
                    if a not in lead:
                        lead.add(a)
                        work.append(a)
                    break
                room = min(self.room, room - n)
                if self.ends(a, code[a]) or a + 4 in lead:
                    break
                a += 4
        self.lead = lead = {a for a in lead if a in code}
        self.indirect = sorted(targets & lead)
        first = set(self.indirect)
        phases = [(a, tag) for a in sorted(code) for tag in self.phases(a, code[a])]
        self.indirect += [x for x in phases if x[1] == "product"]
        self.labels = [*self.indirect, *sorted(lead - first), *(x for x in phases if x[1] != "product")]
        self.number = {a: i for i, a in enumerate(self.labels)}
        self.go, self.take, self.more = {}, {}, {}       # the possible successors of a state

    def high_parts(self):
        return -(-len(self.indirect) // 128) or 1

    def state(self, label):
        """An address without a state leads to J, which only an indirect jump can leave."""
        return self.first_state + self.number[label] if label in self.number else self.jump

    # --- lookup helpers
    def cells(self):
        """BLANK empties a cell, SET.v fills an empty one."""
        inner = [(g, self.blank[t]) for t in self.types if t[0] != "O" and t != "CR" for g in self.digits(t)]
        self.define("BLANK", *(otl.single(dict(part)) for part in chunks(inner, 15000)))
        for v in range(256):
            self.define(f"SET.{v}", otl.single({self.blank[t]: self.base[t] + v for t in self.types if v < min(self.sizes[t], 256)}))

    def known(self, name):
        return name in self.index and self.tables[self.index[name] - self.tops] is not None

    def once(self, name, make, **more):
        """The lookup `name`. make() returns its subtables, the first time it is needed."""
        if not self.known(name):
            self.define(name, *make(), **more)
        return self.index[name]

    def macro(self, name, records, width=4):
        """Like on(), for a name that must be new."""
        if self.known(name):
            raise ValueError("defined twice: " + name)
        return self.on(name, records, width)

    def on(self, name, records, width=4):
        """A macro on `width` neighbouring glyphs. records: a list, or a function returning it."""
        return self.once(name, lambda: [otl.context(self.all, [self.all] * (width - 1), records() if callable(records) else records)])

    # --- copying
    def copies(self):
        self.targets = [n for n in self.types if n[0] in "RUKMS" and n not in ("ROW", "SF")]
        for g in range(4):
            for v in (1, 2, 3):
                self.define(f"OR.{g}.{v}", otl.single({self.base[n] + x: self.base[n] + x + (v << 2 * g)
                                                       for n in self.targets for x in range(0, 256, 4 << 2 * g)}))
        self.macro("HIGH0", [(i, k) for i in (1, 2, 3) for _, k in self.put(0)])
        self.macro("ZERO16", [(i, k) for i in (2, 3) for _, k in self.put(0)])
        self.macro("ZERO4", [(i, k) for i in range(4) for _, k in self.put(0)])

    def names(self, source):
        return self.T if source == "T" else self.U if source == "U" else self.Q if source == "Q" else \
            self.R[int(source[1:])] if source[0] == "R" else [f"{source}{i}" for i in range(4)]

    def ahead(self, name, stop="fence"):
        """This cell := the nearest cell `name` to the right."""
        return self.copy([name], True, first=self.all, name=f"COPY.{name}", stop=stop)

    def fetch(self, source, to_t=False, stop="fence"):
        """Four cells := a register further right. to_t: the cells are T, in its own order."""
        n = self.names(source)
        order = LANES if to_t else range(4)
        return self.on(f"{'GETT' if to_t else 'GET'}.{source}", lambda: [(j, self.ahead(n[i], stop)) for j, i in enumerate(order)])

    def back(self, name):
        """Records: this cell := the nearest cell `name` to the left."""
        out = self.put(0)
        for g in (3, 2, 1, 0):
            see = self.digits(name)
            out.append((0, self.once(f"BITS.{name}.{g}", lambda: [otl.chain_classes(self.all, {0: [
                ((v + 1,), (), (), [(0, self[f"OR.{g}.{v}"])] if v else []) for v in range(4)]},
                back={x: 1 + ((x - self.base[name]) >> 2 * g & 3) for x in see})], see=see, stop=None)))
        return out

    def write(self, source):
        """Four cells := a register further left."""
        return self.on(f"PUT.{source}", lambda: [(i, k) for i, n in enumerate(self.names(source)) for _, k in self.back(n)])

    def constant(self, handle, v):
        """Records that store a 32-bit constant in four cells."""
        b = lanes(v)
        out = [(handle, self["BLANK"]), (handle, self[f"SET.{b[0]}"])]
        if not any(b[1:]):
            return out + [(handle, self["HIGH0"])]
        for i in (1, 2, 3):
            out.append((handle, self.on(f"LANE.{i}.{b[i]}", [(i, k) for _, k in self.put(b[i])], i + 1)))
        return out

    # --- arithmetic
    def adder(self):
        """Adding a constant byte is one constant shift of the glyph number, carry included."""
        t = [self.base[n] for n in self.T]
        for v in range(256):
            for c in (0, 1):
                over = {a for a in range(256) if (a ^ v) & 128 == 0 and (a ^ (a + v + c)) & 128}
                subs = [otl.single({t[i] + a: t[i] + a + v + c for i in range(4) for a in range(256) if i < 3 or a not in over})]
                if over:
                    subs.append(otl.single({t[3] + a: t[3] + a + v + c + 512 for a in over}))
                self.define(f"ADC.{v}.{c}", *subs)
        self.define("NORM.1", *(otl.single({t[i] + x: t[i] + x % 256 for i in range(4) for x in range(256 * k, 256 * k + 256)
                                            if x < self.sizes[f"T{i}"]}) for k in (1, 2, 3)))
        self.macro("NORM", [(i, self["NORM.1"]) for i in range(4)])
        self.define("NOT.1", otl.single({b + a: b + 255 - a for b in t for a in range(256)}))
        self.macro("NOT", [(i, self["NOT.1"]) for i in range(4)])
        # Carry out of the byte below: T0 stands behind T1 on the tape, the others in front.
        self.below = {1: ("T0", True), 2: ("T1", False), 3: ("T2", False)}
        carry = lambda n: {g: 301 + ((g - self.base[n]) >> 8 & 1) for g in self.digits(n)}
        for name, flip, u in (("ADD", 0, self.U), ("SUB", 255, self.U), ("SUBSP", 255, self.R[SP])):
            for c in (0, 1):
                self.define(f"{name}.L0.{c}", otl.chain_classes(self.all, {0: [
                    ((), (), (v + 1,), [(0, self[f"ADC.{v ^ flip}.{c}"])]) for v in range(256)]}, ahead=self.valued(u[0])),
                    see=self.digits(u[0]))
            if name != "SUBSP":
                cf = {self.base["F"] + v: 301 + (v >> 1 & 1) for v in range(16)}
                self.define(f"{name}.L0.F", otl.chain_classes(self.all, {0: [
                    ((301 + c,), (), (v + 1,), [(0, self[f"ADC.{v ^ flip}.{c}"])]) for c in (0, 1) for v in range(256)]},
                    back=cf, ahead=self.valued(u[0])), see=[*self.digits(u[0]), *cf])
            for i in (1, 2, 3):
                low, right = self.below[i]
                cy, val = carry(low), self.valued(u[i])
                rules = [((), (), (301 + c, v + 1), [(0, self[f"ADC.{v ^ flip}.{c}"])]) if right else
                         ((301 + c,), (), (v + 1,), [(0, self[f"ADC.{v ^ flip}.{c}"])]) for c in (0, 1) for v in range(256)]
                sides = dict(ahead={**cy, **val}) if right else dict(back=cy, ahead=val)
                self.define(f"{name}.L{i}", otl.chain_classes(self.all, {0: rules}, **sides), see=[*cy, *val])
        for name, carries in (("ADD", "01F"), ("SUB", "1F"), ("SUBSP", "1")):
            for c in carries:
                self.macro(f"{name}.{c}", [(1, self[f"{name}.L0.{c}"]), (0, self[f"{name}.L1"]), (2, self[f"{name}.L2"]), (3, self[f"{name}.L3"])])
        # U := 2 U and U := 256 U, for multiplication.
        u = [self.base[n] for n in self.U]
        for c in (0, 1):
            self.define(f"DBL.{c}", otl.single({b + v: b + (v << 1 & 255 | c) for b in u for v in range(256)}))
        top_bit = {b + v: 1 + (v >> 7) for b in u for v in range(256)}
        self.define("DBL.N", otl.chain_classes(self.all, {0: [((1 + c,), (), (), [(0, self[f"DBL.{c}"])]) for c in (0, 1)]}, back=top_bit))
        self.macro("DOUBLE", [(3, self["DBL.N"]), (2, self["DBL.N"]), (1, self["DBL.N"]), (0, self["DBL.0"])])
        self.define("SHL8.N", otl.chain_classes(self.all, {0: [((v + 1,), (), (), self.put(v)) for v in range(256)]}, back=self.valued(*self.U)))
        self.macro("SHL8", [(3, self["SHL8.N"]), (2, self["SHL8.N"]), (1, self["SHL8.N"]), *self.put(0)])

    def addk(self, k, cin=0):
        """T := T + k + cin for a constant k. T must not carry marks of an earlier sum."""
        b = lanes(k & FULL)
        out = [("T0", self[f"ADC.{b[0]}.{cin}"])] if b[0] or cin else []
        for i in (1, 2, 3):
            if b[i] or out:
                out.append((THANDLE[i], self.lane_add(i, b[i])))
        return out

    def lane_add(self, i, v):
        name = f"LANEADD.{i}.{v}"
        if self.known(name):
            return self.index[name]
        low, right = self.below[i]
        cy = {g: 1 + ((g - self.base[low]) >> 8 & 1) for g in self.digits(low)}
        rules = [(((), (), (1 + c,)) if right else ((1 + c,), (), ())) + ([(0, self[f"ADC.{v}.{c}"])] if v or c else [],) for c in (0, 1)]
        return self.once(name, lambda: [otl.chain_classes(self.all, {0: rules}, **{"ahead" if right else "back": cy})], see=list(cy))

    def times(self, rs):
        """T := T + U * register rs, one byte of the multiplier at a time. U is used up."""
        out = []
        for j in range(4):
            name = f"MULBYTE.{rs}.{j}"
            if not self.known(name):
                see = self.digits(self.R[rs][j])
                for b in range(8):
                    self.define(f"MULBIT.{rs}.{8 * j + b}", otl.chain_classes(self.all, {0: [((), (), (1,), [(0, self["NORM"]), (0, self["ADD.0"])])]},
                                                                            ahead={g: 1 for g in see if (g - see[0]) >> b & 1}), see=see)
                steps = [r for b in range(8) for r in ((0, self[f"MULBIT.{rs}.{8 * j + b}"]), (4, self["DOUBLE"]))]
                self.define(name, otl.chain_classes(self.all, {0: [
                    ((), (0, 0, 0, 1), (1,), [(4, self["SHL8"])]), ((), (0, 0, 0, 1), (2,), steps)]},
                    ahead={g: 1 + (g > see[0]) for g in see}, inputs={g: 1 for g in self.digits("U0")}),
                    see=[*(g for n in self.T for g in self.digits(n)), *self.digits("U0"), *see])
            out.append(("T", self[name]))
        return out

    def logic(self):
        t = [self.base[n] for n in self.T]
        for name, f in {"AND": lambda a, b: a & b, "ORR": lambda a, b: a | b, "EOR": lambda a, b: a ^ b}.items():
            for n in range(16):
                for half in (0, 1):      # low and high nibble. The other half is left alone.
                    b = n << 4 * half | (0xf0 >> 4 * half if name == "AND" else 0)
                    self.define(f"{name}.{half}.{n}", otl.single({x + a: x + f(a, b) for x in t for a in range(256)}))
        for name, op, flip in (("AND", "AND", 0), ("ORR", "ORR", 0), ("EOR", "EOR", 0), ("BIC", "AND", 15)):
            for i, u in enumerate(self.U):
                for half in (0, 1):
                    self.define(f"{name}.U{i}.{half}", otl.chain_classes(self.all, {0: [
                        ((), (), (n + 1,), [(0, self[f"{op}.{half}.{n ^ flip}"])]) for n in range(16)]},
                        ahead={g: 1 + ((g - self.base[u]) >> 4 * half & 15) for g in self.digits(u)}), see=self.digits(u))
            self.macro(f"{name}.U", [(j, self[f"{name}.U{i}.{h}"]) for j, i in enumerate(LANES) for h in (0, 1)])

    def logick(self, op, k):
        """T := T op k for a constant k."""
        idle = 15 if op == "AND" else 0
        return [(THANDLE[i], self[f"{op}.{h}.{n}"]) for i in LANES for h in (0, 1) if (n := k >> 8 * i + 4 * h & 15) != idle]

    def flags(self):
        f0, sf = self.base["F"], self.base["SF"]
        see = {}
        for i, n in enumerate(self.T):
            for g in self.digits(n):
                v, x = (g - self.base[n]) % 256, (g - self.base[n]) >> 8
                see[g] = (2 if v else 1) if i < 3 else 10 + (0 if v == 0 else 1 if v < 128 else 2) + 3 * x
        low = [(a, b, c) for a in (1, 2) for b in (1, 2) for c in (1, 2)]

        def rules(value):
            return [((), (), (*r, 10 + n + 3 * x), self.put(value(n == 2, n == 0 and r == (1, 1, 1), x & 1, x >> 1)))
                    for n in range(3) for x in range(4) for r in low]
        self.define("FLAGS", otl.chain_classes(self.digits("F"), {0: rules(lambda n, z, c, v: n << 3 | z << 2 | c << 1 | v)}, ahead=see),
                    see=list(see))
        self.define("FLAGSNZ", otl.chain_classes(self.digits("F"), {
            old + 1: rules(lambda n, z, c, v, old=old: n << 3 | z << 2 | old) for old in range(4)},
            ahead=see, inputs={f0 + v: 1 + (v & 3) for v in range(16)}), see=list(see))
        self.define("SETC", otl.single({f0 + v: f0 + (v | 2) for v in range(16)}))
        self.define("CLRC", otl.single({f0 + v: f0 + (v & 13) for v in range(16)}))
        self.define("SAVEF", otl.chain_classes(self.digits("SF"), {0: [((v + 1,), (), (), self.put(v)) for v in range(16)]},
                                               back={f0 + v: v + 1 for v in range(16)}), see=self.digits("F"), stop=None)
        self.define("LOADF", otl.chain_classes(self.digits("F"), {0: [((), (), (v + 1,), self.put(v)) for v in range(16)]},
                                               ahead={sf + v: v + 1 for v in range(16)}), see=self.digits("SF"))
        test = (lambda n, z, c, v: z, lambda n, z, c, v: c, lambda n, z, c, v: n, lambda n, z, c, v: v,
                lambda n, z, c, v: c and not z, lambda n, z, c, v: n == v, lambda n, z, c, v: n == v and not z)
        for cond in range(14):
            yes = [bool(test[cond >> 1](v >> 3 & 1, v >> 2 & 1, v >> 1 & 1, v & 1)) != bool(cond & 1) for v in range(16)]
            self.define(f"IF.{cond}", otl.chain_classes(self.run, {0: [
                ((), (), (1 + y,), [(0, self["TAKE" if y else "GO"])]) for y in (0, 1)]}, ahead={f0 + v: 1 + y for v, y in enumerate(yes)}),
                see=self.digits("F"))

    def carry_from(self, r, bit):
        """C := one bit of a register."""
        n = self.R[r][bit >> 3]
        see = self.digits(n)
        return ("F", self.once(f"CBIT.{r}.{bit}", lambda: [otl.chain_classes(self.digits("F"), {0: [
            ((), (), (1,), [(0, self["CLRC"])]), ((), (), (2,), [(0, self["SETC"])])]},
            ahead={g: 1 + ((g - self.base[n]) >> (bit & 7) & 1) for g in see})], see=see))

    def moved(self, j, f, name, merge):
        """This cell := f(byte j of U), or |= if merge."""
        u, tag = self.U[j], f"MOVED.{j}.{name}.{int(merge)}"
        if self.known(tag):
            return self.index[tag]
        cls = {self.base[u] + v: f(v) + 1 for v in range(256)}
        values = sorted(set(cls.values()))
        if merge:
            rules = [((), (), (c,), [(0, self[f"ORR.{h}.{n}"]) for h in (0, 1) if (n := c - 1 >> 4 * h & 15)]) for c in values]
        else:
            rules = [((), (), (c,), self.put(c - 1)) for c in values]
        return self.define(tag, otl.chain_classes(self.all, {0: rules}, ahead=cls), see=list(cls))

    def shift(self, kind, n):
        """T := U shifted. kind: 0 LSL, 1 LSR, 2 ASR, 3 ROR. n: 0 to 32."""
        tag = f"SHIFT.{kind}.{n}"
        if self.known(tag):
            return self[tag]
        self.once("SIGNFILL", lambda: [otl.chain_classes(self.all, {0: [((), (), (1 + s,), self.put(255 * s)) for s in (0, 1)]},
                                                         ahead={self.base["U3"] + v: 1 + (v >> 7) for v in range(256)})], see=self.digits("U3"))
        q, s = divmod(n, 8)
        records = []
        for j, i in enumerate(LANES):
            left = kind == 0
            a, b = (i - q, i - q - 1) if left else (i + q, i + q + 1)
            if kind == 3:
                a, b = a % 4, b % 4
            if not 0 <= a < 4:
                records += [(j, self["SIGNFILL"])] if kind == 2 else [(j, k) for _, k in self.put(0)]
                continue
            if left:
                records.append((j, self.moved(a, lambda v: v << s & 255, f"L{s}", False)))
            elif kind == 2 and a == 3:
                records.append((j, self.moved(a, lambda v: (v - (v >> 7 << 8) >> s) & 255, f"A{s}", False)))
            else:
                records.append((j, self.moved(a, lambda v: v >> s, f"R{s}", False)))
            if s and 0 <= b < 4:
                records.append((j, self.moved(b, (lambda v: v >> 8 - s) if left else (lambda v: v << 8 - s & 255),
                                              f"R{8 - s}" if left else f"L{8 - s}", True)))
        return self.on(tag, records)

    def shift_by(self, kind, r):
        """Shift distance in the low byte of register r."""
        n = self.R[r][0]
        limit = {g: 1 + (min(g - self.base[n], 32 if kind < 2 else 31) if kind < 3 else (g - self.base[n]) % 32) for g in self.digits(n)}
        return self.once(f"SHIFTBY.{kind}.{r}", lambda: [otl.chain_classes(self.all, {0: [
            ((), (), (c,), [(0, self.shift(kind, c - 1))]) for c in sorted(set(limit.values()))]}, ahead=limit)], see=list(limit))

    # --- stack
    def stack_operations(self):
        self.k0 = k0 = [*self.digits("K0"), *self.digits("SK0")]
        for a, b in (("K", "SK"), ("M", "SM")):
            for x, y in ((a, b), (b, a)):
                self.define(f"{x}>{y}", otl.single({self.base[f"{x}{i}"] + v: self.base[f"{y}{i}"] + v for i in range(4) for v in range(256)}))
            self.macro(f"MARK.{a}", [(i, self[f"{a}>{b}"]) for i in range(4)])
            self.macro(f"UNMARK.{b}", [(i, self[f"{b}>{a}"]) for i in range(4)])
        # The cell takes one byte of the nearest marked word, of the top stack word, or of the constant latch.
        # Two neighbouring bytes stay visible, so that HarfBuzz finds the two glyphs it fetches at once.
        for kind in ("K", "SK", "SM"):
            for i in range(4):
                pair = [f"{kind}{i & 2}", f"{kind}{i | 1}"]
                rules = [((), (), (0, v + 1) if i & 1 else (v + 1,), self.put(v)) for v in range(256)]
                self.define(f"READ.{kind}{i}", otl.chain_classes(self.all, {0: rules}, ahead=self.valued(f"{kind}{i}")),
                            see=[g for n in pair for g in self.digits(n)], stop="wall")
        for kind in ("K", "SK", "SM", "Q"):
            read = (lambda i, kind=kind: self[f"READ.{kind}{i}"]) if kind != "Q" else (lambda i: self.ahead(self.Q[i]))
            self.macro(f"READ.{kind}", [(i, read(i)) for i in range(4)])
            self.macro(f"READT.{kind}", [(j, read(i)) for j, i in enumerate(LANES)])
            for b in range(4):
                self.macro(f"READB.{kind}.{b}", [(0, read(b))], 1)
                if b < 3:
                    self.macro(f"READH.{kind}.{b}", [(0, read(b)), (1, read(b + 1))], 2)
                if b:
                    self.macro(f"READW1.{kind}.{b}", [(i, read(b + i)) for i in range(4 - b)])
                    self.macro(f"READW2.{kind}.{b}", [(i, read(b + i - 4)) for i in range(4 - b, 4)])
            self.macro(f"READW1.{kind}.0", [(0, self[f"READ.{kind}"])])
        self.define("DELETE", otl.multiple({self.base[f"{k}{i}"] + v: [] for k in ("K", "SK") for i in range(4) for v in range(256)}))
        self.macro("DELETE4", [(0, self["DELETE"])] * 4)
        tops = [self.top, self.busy]
        self.define("POP1", otl.context(tops, [k0], [(1, self["DELETE4"])]), otl.context(tops, [], [(0, self["DIE"])]), see=k0, stop="wall")
        self.define("DIE", otl.single({self.top: self.dead, self.busy: self.dead}))
        self.define("IDLE", otl.single({self.busy: self.top}))
        sk0 = self.digits("SK0")
        self.define("FREE", otl.context([self.busy], [sk0], [(1, self["UNMARK.SK"]), (0, self["IDLE"])]), see=sk0, stop="wall")

    def insert(self, regs):
        """Push registers, or a number of zero words. One insertion, then the values."""
        n = regs if isinstance(regs, int) else len(regs)
        zero = [self.base[f"K{i}"] for i in range(4)] * n
        many = self.once(f"WORDS.{n}", lambda: [otl.multiple({self.top: [self.top, *zero], self.busy: [self.busy, *zero]})])
        if isinstance(regs, int):
            return [("TOP", many)]
        name = "PUSH." + ".".join(map(str, regs))
        return [("TOP", self.once(name, lambda: [otl.context([self.top], [], [
            (0, many), *((1 + 4 * j, self.write(f"R{r}")) for j, r in enumerate(regs))])]))]

    def pop_words(self, n):
        return [("TOP", self.on(f"POP.{n}", [(0, self["POP1"])] * n, 1) if n > 1 else self["POP1"])] if n else []

    def stack_word(self, w, act):
        """Do `act`, a lookup name or index, at the w-th stack word."""
        if w > 61:
            raise Untranslatable("far stack offset")
        k = self[act] if isinstance(act, str) else act
        return ("TOP", self.once(f"AT.{w}.{k}", lambda: [otl.context([self.top, self.busy], [self.k0] * (w + 1), [(w + 1, k)]),
                                                         otl.context([self.top, self.busy], [], [(0, self["DIE"])])], see=self.k0, stop="wall"))

    def move_sp(self, delta):
        """The number in sp += delta."""
        if not delta:
            return []
        s = [self.base[n] for n in self.R[SP]]
        if abs(delta) > 252:
            return self.get(SP) + self.addk(delta) + self.put_t(SP)
        d, one = abs(delta), 1 if delta > 0 else -1
        shift = lambda i, vs, x: otl.single({s[i] + v: s[i] + (v + x) % 256 for v in vs})
        safe = [v for v in range(256) if 0 <= v + delta < 256]
        wrap = [v for v in range(256) if not 0 <= v + delta < 256]
        edge = 255 if one > 0 else 0
        for i in (1, 2):
            self.once(f"SPSTEP.{i}.{one}", lambda: [shift(i, range(256), one)])
        self.once(f"SPNEXT.{one}", lambda: [
            otl.context([s[1] + v for v in range(256) if v != edge], [], [(0, self[f"SPSTEP.1.{one}"])]),
            otl.context([s[1] + edge], [self.all], [(0, self[f"SPSTEP.1.{one}"]), (1, self[f"SPSTEP.2.{one}"])])])
        self.once(f"SPLOW.{delta}", lambda: [shift(0, range(256), delta)])
        return [(f"R{SP}", self.once(f"SPADD.{delta}", lambda: [
            otl.context([s[0] + v for v in safe], [], [(0, self[f"SPLOW.{delta}"])]),
            otl.context([s[0] + v for v in wrap], [self.all], [(0, self[f"SPLOW.{delta}"]), (1, self[f"SPNEXT.{one}"])])]))]

    # --- other memory
    def memory_operations(self):
        t = [self.digits(n) for n in self.T]
        value = lambda g, i: (g - self.base[f"T{i}"]) % 256
        P, PP, sk0, sm0 = [self.page, self.dirty], self.group, self.digits("SK0"), self.digits("SM0")
        ways = list(self.way.values())
        self.define("LOST", otl.single({g: self.nowhere for g in t[1]}))
        # Fail-stop checks at T1, whose neighbours are T0, T2 and T3: beyond 16 MB, or not aligned.
        beyond = otl.context(t[1], [self.all, self.all, [g for g in t[3] if value(g, 3)]], [(0, self["LOST"])])
        self.define("CHECK", beyond)
        self.define("CHECKW", beyond, otl.context(t[1], [[g for g in t[0] if value(g, 0) & 3]], [(0, self["LOST"])]))
        self.define("CHECKH", beyond, otl.context(t[1], [[g for g in t[0] if value(g, 0) & 1]], [(0, self["LOST"])]))
        for k, g in self.way.items():
            self.define(f"WAY.{k}", otl.single({w: g for w in ways}))
        # A selected word leaves its mark in place. Whoever passes by later removes it.
        self.define("DIRTY", otl.single({self.page: self.dirty}))
        self.define("CLEAR", otl.single({self.dirty: self.page}))
        sm = [self.digits(f"SM{i}") for i in range(4)]
        self.define("CLEAN", otl.context([self.dirty], sm, [(0, self["CLEAR"]), *((i, self["SM>M"]) for i in range(1, 5))]),
                    see=[g for s in sm for g in s], stop="wall")
        self.define("SWEEP", *(otl.context([PP], [[self.dirty]] * n, [(j, self["CLEAN"]) for j in range(1, n + 1)]) for n in range(PAGES, 0, -1)),
                    see=[PP, self.dirty], stop="wall")
        for w in range(PAGE):
            self.define(f"PICK.{w}", otl.context(P, [self.all] * (4 * w + 1), [(0, self["DIRTY"]), (4 * w + 1, self["MARK.M"])]))
            self.define(f"WRITE.{w}", otl.context(P, [self.all] * (4 * w + 1), [(4 * w + 1, self.write("U"))]))
        used = {divmod(n % (PAGE * PAGES), PAGE) for n in range(len(self.words))}
        for k, w in sorted(used):
            self.define(f"SELECT.{k}.{w}", otl.context([PP], [P] * (k + 1), [*((j, self["CLEAN"]) for j in range(1, k + 2)), (k + 1, self[f"PICK.{w}"])]),
                        see=[PP, *P], stop="wall")
            self.define(f"STORE.{k}.{w}", otl.context([PP], [P] * (k + 1), [(k + 1, self[f"WRITE.{w}"])]), see=[PP, *P], stop="wall")
        # Stack words reached through a pointer: the distance from sp picks the word.
        # Compilers probe new stack space by writing below sp. Such a store has no effect.
        self.define("FOUND", otl.context(t[1], [[self.wall]], [(0, self["LOST"])]), see=sk0, stop="wall")
        self.define("FOUND.ST", otl.context(t[1], [t[0], t[2], [g for g in t[3] if value(g, 3) < 128], [self.wall]], [(0, self["LOST"])]),
                    see=[*t[0], *t[2], *t[3], *sk0], stop="wall")
        self.define("NOTE", otl.context(t[1], [ways, [self.top], sk0], [(1, self["WAY.K"]), (2, self["BUSY"])]), see=[*ways, self.top, *sk0], stop="wall")
        self.define("BUSY", otl.single({self.top: self.busy}))
        for name in ("FOUND", "FOUND.ST"):
            self.macro(name.replace("FOUND", "OFFSET"), [(0, self[n]) for n in ("NORM", "SUBSP.1", "DISTANCE", name, "NOTE")])
        k0, far = self.k0, range(1, 24)
        word = {g: 1 + (value(g, 0) >> 2) for g in t[0]}
        self.define("DISTANCE.0", otl.classes(t[0], word, {
            1 + w: [((0,) * (w + 1), [(w + 1, self["MARK.K"])])] for w in range(63)} | {64: [((0,) * 63, [(63, self["NEXTWORD"])])]}),
            see=k0, stop="wall")
        self.define("NEXTWORD", otl.context(k0, [k0], [(1, self["MARK.K"])]), see=k0, stop="wall")
        for b in far:
            self.define(f"HOP.{b}", otl.context(k0, [k0] * 63, [(63, self[f"HOP.{b}.1"])]), see=k0, stop="wall")
            self.define(f"HOP.{b}.1", otl.context(k0, [k0], [(1, self[f"HOP.{b - 1}" if b > 1 else "HOP.0"])]), see=k0, stop="wall")
        for w in range(1, 64):
            self.define(f"SKIP.{w}", otl.context(k0, [k0] * w, [(w, self["MARK.K"])]), see=k0, stop="wall")
        self.define("HOP.0", otl.chain_classes(k0, {0: [((1 + w,), (), (), [(0, self[f"SKIP.{w}" if w else "MARK.K"])]) for w in range(64)]},
                                               back=word), see=t[0], stop=None)
        zero = [[g for g in t[i] if value(g, i) == 0] for i in (2, 3)]
        self.define("DISTANCE", *(otl.context([g for g in t[1] if value(g, 1) == b], [t[0], *zero],
                                              [(0, self[f"FAR.{b}"]) if b else (1, self["DISTANCE.0"])]) for b in (0, *far)))
        for b in far:
            self.define(f"FAR.{b}", otl.context(t[1], [k0], [(1, self[f"HOP.{b}"])]), see=k0, stop="wall")
        # Address dispatch at T1: byte 1 picks the rule set, byte 2 the 256-byte page, byte 0 the word.
        pages = defaultdict(dict)
        for n, a in enumerate(self.words):
            pages[a >> 8][a >> 2 & 63] = n
        for a, v in self.rom.items():
            pages[a >> 8].setdefault(a >> 2 & 63, (v,))
        on_stack = [g for g in t[2] if value(g, 2) in (0x3e, 0x3f)]
        level = {**{g: 1 + value(g, 1) for g in t[1]}, **{g: 300 + value(g, 2) for g in t[2]}}
        load, store = defaultdict(list), defaultdict(list)
        latch = [g for n in self.Q for g in [*self.digits(n), self.blank[n]]]
        self.macro("LATCH", [(i, self["BLANK"]) for i in range(4)])
        for p, words in sorted(pages.items()):
            other = [self["OFFSET" + x] if p >> 8 in (0x3e, 0x3f) else self["LOST"] for x in ("", ".ST")]
            low = {g: word[g] for g in t[0] if word[g] - 1 in words}
            reads, writes = [], []
            for w, n in sorted(words.items()):
                if isinstance(n, tuple):
                    b = lanes(n[0])
                    reads.append(((1 + w, 0, 500, 500, 500, 500, 501), [(3, self["LATCH"]), *((3 + i, self[f"SET.{x}"]) for i, x in enumerate(b)),
                                                                      (7, self["WAY.Q"])]))
                else:
                    pg, i = divmod(n, PAGE)
                    big, k = divmod(pg, PAGES)
                    reads.append(((1 + w, 0, 500, 500, 500, 500, 501, *[400] * (big + 1)), [(7, self["WAY.M"]), *((8 + m, self["SWEEP"]) for m in range(big)),
                                                                                         (8 + big, self[f"SELECT.{k}.{i}"])]))
                    writes.append(((1 + w, 0, *[400] * (big + 1)), [(3 + big, self[f"STORE.{k}.{i}"])]))
            kinds = {**low, **{g: 500 for g in latch}, **{g: 501 for g in ways}, PP: 400}
            self.define(f"LOAD.{p:x}", otl.classes(t[1], kinds, {0: reads}), otl.context(t[1], [], [(0, other[0])]),
                        see=[*t[0], *t[2], *latch, *ways, PP], stop="wall")
            load[1 + (p & 255)].append(((0, 300 + (p >> 8)), [(0, self[f"LOAD.{p:x}"])]))
            if writes:
                self.define(f"STORE.{p:x}", otl.classes(t[1], {**low, PP: 400}, {0: writes}), otl.context(t[1], [], [(0, other[1])]),
                            see=[*t[0], *t[2], PP], stop="wall")
                store[1 + (p & 255)].append(((0, 300 + (p >> 8)), [(0, self[f"STORE.{p:x}"])]))
        for name, rules, tail in (("LOAD", load, "OFFSET"), ("STORE", store, "OFFSET.ST")):
            self.define(name, otl.classes(t[1], level, rules), otl.context(t[1], [t[0], on_stack], [(0, self[tail])]),
                        otl.context(t[1], [], [(0, self["LOST"])]), see=[*t[0], *t[2]], stop=None)
        # Reading the selected word. WAY tells which kind of mark to look for.
        way = {g: 1 + i for i, g in enumerate(ways)}
        kinds = {"M": "SM", "K": "SK", "Q": "Q"}
        for name in ("READ", "READT"):
            self.define(f"{name}.S", otl.chain_classes(self.all, {0: [((), (), (1 + i,), [(0, self[f"{name}.{kinds[k]}"])]) for i, k in enumerate(self.way)]},
                                                       ahead=way), see=ways)
        low = {g: 10 + (value(g, 0) & 3) for g in t[0]}
        for name, lanes_ok in (("READB", range(4)), ("READH", (0, 2)), ("READW1", range(4)), ("READW2", (1, 2, 3))):
            self.define(f"{name}.S", otl.chain_classes(self.all, {0: [((10 + b,), (), (1 + i,), [(0, self[f"{name}.{kinds[k]}.{b}"])])
                                                                      for b in lanes_ok for i, k in enumerate(self.way)]}, back=low, ahead=way),
                        see=[*ways, *t[0]])
        # Writing into it. The low address bits pick the byte, also after OFFSET, since sp is aligned.
        for i in range(2):
            self.macro(f"PUTL.{i}", self.back(self.U[i]), 1)
        for b in range(4):
            self.macro(f"PUTB.{b}", [(b, self["PUTL.0"])], b + 1)
        for b in (0, 2):
            self.macro(f"PUTH.{b}", [(b, self["PUTL.0"]), (b + 1, self["PUTL.1"])], b + 2)
        for name, lanes_ok in (("PUTB", range(4)), ("PUTH", (0, 2))):
            self.define(name, otl.chain_classes(self.all, {0: [((10 + b,), (), (), [(0, self[f"{name}.{b}"])]) for b in lanes_ok]}, back=low),
                        see=t[0], stop=None)
            self.define(f"{name}.M", otl.chain_classes([self.top], {0: [((1,), (1,), (), [(1, self[name])]), ((), (), (), [(0, self["DIE"])])]},
                                                       back={self.way["M"]: 1}, inputs={g: 1 for g in sm0}), see=[*ways, *sm0], stop="wall")
        for name, act in (("PUT.U", self.write("U")), ("PUTB", self["PUTB"]), ("PUTH", self["PUTH"])):
            self.define(f"{name}.K", otl.context([self.busy], [sk0], [(1, act), (1, self["UNMARK.SK"]), (0, self["IDLE"])]), see=sk0, stop="wall")
        self.define("SIGN8", *(otl.context([self.base[f"R{r}.0"] + v for r in ORDER for v in range(256) if v >> 7 == s], [self.all] * 3,
                                           [(i, k) for i in (1, 2, 3) for _, k in self.put(255 * s)]) for s in (0, 1)))
        self.define("SIGN16", *(otl.context([g for r in ORDER for g in self.digits(f"R{r}.0")],
                                            [[self.base[f"R{r}.1"] + v for r in ORDER for v in range(256) if v >> 7 == s], self.all, self.all],
                                            [(i, k) for i in (2, 3) for _, k in self.put(255 * s)]) for s in (0, 1)))
        self.define("ALIGNED", otl.chain_classes(self.run, {0: [((), (), (1 + (b > 0),), [(0, self["TAKE" if b else "GO"])]) for b in (0, 1)]},
                                                 ahead={g: 1 + (value(g, 0) & 3 > 0) for g in t[0]}), see=t[0])

    # --- terminal
    def console(self):
        c0, r0, col = self.base["R0.0"], self.base["ROW"], self.base["COL"]
        kind = {c0 + v: 501 if 32 <= v < 127 else {10: 502, 8: 503}.get(v, 504) for v in range(256)}
        rows = {r0 + r: 1 + r for r in range(ROWS)}
        self.define("COL+", otl.single({col + v: col + min(v + 1, 127) for v in range(128)}))
        self.define("COL-", otl.single({col + v: col + max(v - 1, 0) for v in range(128)}))
        self.define("ROW+", otl.single({r0 + r: r0 + min(r + 1, ROWS - 1) for r in range(ROWS)}))
        self.define("COLUMN", otl.chain_classes(self.digits("COL"), {0: [
            ((501,), (), (), [(0, self["COL+"])]), ((502,), (), (), self.put(0)), ((503,), (), (), [(0, self["COL-"])])]}, back=kind),
            see=list(kind), stop=None)
        self.define("LINE", otl.chain_classes(self.digits("ROW"), {0: [((502,), (), (), [(0, self["ROW+"])])]}, back=kind), see=list(kind), stop=None)
        for r, o in enumerate(self.outs):
            self.define(f"SLOT.{r}", otl.single({self.slot: self.blank[o]}))
        self.define("SLOT.CR", otl.single({self.slot: self.blank["CR"]}))
        self.define("SLOT.NUL", otl.single({self.slot: self.nul}))
        self.define("PLACE", otl.chain_classes([self.slot], {0: [
            *(((), (), (501, 600 + r), [(0, self[f"SLOT.{r}"])]) for r in range(ROWS)),
            ((), (), (502,), [(0, self["SLOT.CR"])]), ((), (), (503,), [(0, self["SLOT.NUL"])]), ((), (), (504,), [(0, self["SLOT.NUL"])])]},
            ahead={**kind, **{g: 599 + c for g, c in rows.items()}}), see=[*kind, *rows])
        self.copy(["R0.0"], True, first=[self.blank[o] for o in self.outs], name="INK", values=range(32, 127))
        self.copy(["COL"], True, first=[self.blank["CR"]], name="RETURN", values=range(128))
        self.printed = [*self.digits("CR"), self.nul, *(g for o in self.outs for g in self.digits(o))]
        self.bases.update([self.slot, self.nul, self.void, *self.printed, self.blank["CR"], *(self.blank[o] for o in self.outs),
                           *range(self.cursor, self.cursor + ROWS), *range(self.failed, self.failed + ROWS), *self.stops.values()])
        for o in self.outs:
            for c in range(32, 127):
                self.advances[self.base[o] + c] = CELL
        keys = range(self.key, self.key + 128)
        code = {self.key + c: (10 if chr(c) == ENTER else c) + 1 for c in range(32, 127)}
        self.define("KEY", otl.chain_classes(self.all, {0: [((), (), (c,), self.put(c - 1)) for c in sorted(set(code.values()))]}, ahead=code),
                    see=keys, stop=None)
        self.define("EAT.1", otl.single({k: self.eaten for k in keys}))
        self.define("EAT", otl.context([self.top, self.busy], [keys], [(1, self["EAT.1"])]), see=keys, stop=None)
        for n, g in self.stops.items():
            self.define(f"STOP.{n}", otl.single_to(self.run, g))
        self.define("AWAIT", otl.chain(self.run, ahead=[keys]), otl.chain(self.run, records=[(0, self["STOP.WAIT"])]), see=keys, stop=None)

    # --- micro-programs
    def get(self, r):
        return [("T", self.fetch(f"R{r}", True))]

    def get_u(self, r):
        return [("U", self.fetch(f"R{r}"))]

    def put_t(self, r):
        return [(f"R{r}", self.write("T"))]

    def t(self, *names):
        return [("T", self[n]) for n in names]

    def then(self, address):
        self.next = address
        return []

    def indirect_jump(self):
        """Continue at the address in T."""
        return [("STATE", self["GO.J"]), ("STATE", self["TARGET"])]

    def translate(self, label):
        """The records of one state. A block runs until control may leave it."""
        a, tag = label if isinstance(label, tuple) else (label, None)
        s, out = self.state(label), []
        while True:
            self.next = None
            try:
                out += self.one(a, self.code[a], tag, s)
            except (Untranslatable, KeyError) as e:
                self.trapped[a] = str(e) if isinstance(e, Untranslatable) else f"no literal at {e}"
                self.go[s] = self.jump
                return out + [("STATE", self["GO"])]
            if self.next is None:
                return out
            if self.next != a + 4 or tag or self.next in self.lead or self.next not in self.code or self.ends(a, self.code[a]):
                self.go[s] = self.state(self.next)
                go = ("STATE", self["GO"])
                # An insertion may end the rule, so the state has to change before it.
                return [*out[:-1], go, out[-1]] if out and 4 * self.growth(self.code[a]) > self.room and not tag else [*out, go]
            a += 4

    def one(self, a, op, tag, s):
        cond, after = op >> 28, a + 4
        if cond == 15:
            if op & 0xfffffff0 in (0xf57ff040, 0xf57ff050, 0xf57ff060):          # barriers: there is one processor
                return self.then(after)
            raise Untranslatable("unconditional space")
        if cond < 14 and tag is None:
            jump = branch(a, op) is not None and not is_call(op)
            self.take[s], self.go[s] = self.state(branch(a, op) if jump else (a, "then")), self.state(after)
            return [("STATE", self[f"IF.{cond}"])]
        return self.instruction(a, op, None if tag == "then" else tag, s, after)

    def instruction(self, a, op, tag, s, after):
        kind = op >> 25 & 7
        if op & 0x0ffffff0 in (0x012fff10, 0x012fff30):                          # bx, blx
            return self.get(op & 15) + (self.constant(f"R{LR}", after) if op >> 5 & 1 else []) + self.indirect_jump()
        t = branch(a, op)
        if t is not None:
            return (self.constant(f"R{LR}", after) if is_call(op) else []) + self.then(t)
        if service(op) is not None:
            return self.service(a, service(op), s, after)
        if op & 0x0fc000f0 == 0x00000090 or op & 0x0f8000f0 == 0x00800090:
            return self.product(a, op, tag, after)
        if op & 0x0fff0ff0 == 0x016f0f10:                                        # clz
            return self.get_u(op & 15) + self.clz() + self.put_t(op >> 12 & 15) + self.then(after)
        if op & 0x0fff0ff0 == 0x06bf0f30:                                        # rev
            n = self.R[op & 15]
            flip = self.on(f"REVT.R{op & 15}", lambda: [(j, self.ahead(n[3 - i])) for j, i in enumerate(LANES)])
            return [("T", flip)] + self.put_t(op >> 12 & 15) + self.then(after)
        if op & 0x0f8000f0 == 0x06800070:                                        # sxtb to uxtah
            return self.extend(op) + self.then(after)
        if op & 0x0fff0fff == 0x0e1d0f70:                                        # mrc: thread pointer
            return [(f"R{op >> 12 & 15}", self.fetch(f"R{TP}"))] + self.then(after)
        if op & 0x0ffffff0 == 0x0320f000:                                        # nop and hints
            return self.then(after)
        if op & 0x0ff00fff == 0x01900f9f:                                        # ldrex
            return self.load(op >> 12 & 15, self.get(op >> 16 & 15), "w") + self.then(after)
        if op & 0x0ff00ff0 == 0x01800f90:                                        # strex always succeeds
            return self.store(op & 15, self.get(op >> 16 & 15), "w") + self.constant(f"R{op >> 12 & 15}", 0) + self.then(after)
        if op & 0x0f300f00 == 0x0d000b00:                                        # vstr
            return self.vstr(a, op) + self.then(after)
        if op & 0x0f3f0f00 == 0x0d1f0b00:                                        # vldr of a literal, see vstr
            return self.then(after)
        if kind == 0 and op & 0x90 == 0x90:
            return self.transfer(a, op, tag, s, after, extra=True)
        if kind in (2, 3) and not (kind == 3 and op & 0x10):
            return self.transfer(a, op, tag, s, after)
        if kind == 4:
            return self.multiple(a, op, tag, after)
        if kind in (0, 1) and not op & 0x01900000 == 0x01000000:
            return self.data(a, op, tag, s, after)
        raise Untranslatable("instruction")

    # Data processing
    def operand(self, a, op):
        """("const", value, carry or None), ("reg", r), ("shift", r, kind, n) or ("by", r, kind, rs)."""
        if op >> 25 & 1:
            rot = (op >> 8 & 15) * 2
            v = op & 255
            v = (v >> rot | v << 32 - rot) & FULL if rot else v
            return "const", v, (v >> 31 if rot else None)
        r, kind = op & 15, op >> 5 & 3
        if op >> 4 & 1:
            return "by", r, kind, op >> 8 & 15
        n = op >> 7 & 31
        if r == PC:
            if n or kind:
                raise Untranslatable("shifted pc")
            return "const", a + 8, None
        if not n and not kind:
            return "reg", r
        if not n and kind == 3:
            raise Untranslatable("rrx")
        return "shift", r, kind, n or 32

    def shifted(self, o):
        """T := the shifted operand."""
        if o[0] == "reg":
            return self.get(o[1])
        return self.get_u(o[1]) + [("T", self.shift(o[2], o[3]) if o[0] == "shift" else self.shift_by(o[2], o[3]))]

    def shift_carry(self, o):
        if o[0] == "const":
            return [] if o[2] is None else [("F", self["SETC" if o[2] else "CLRC"])]
        if o[0] == "reg":
            return []
        _, r, kind, n = o
        if o[0] == "shift":
            return [self.carry_from(r, min(32 - n if kind == 0 else n - 1, 31))]
        see = self.digits(self.R[n][0])

        def step(v):
            if v == 0:
                return []
            if kind == 0:
                bit = 32 - v if v <= 32 else None
            elif kind == 1:
                bit = v - 1 if v <= 32 else None
            else:
                bit = min(v - 1, 31) if kind == 2 else (v - 1) % 32
            return [(0, self["CLRC"] if bit is None else self.carry_from(r, bit)[1])]
        return [("F", self.once(f"CARRYBY.{r}.{kind}.{n}", lambda: [otl.chain_classes(self.digits("F"), {0: [
            ((), (), (v + 1,), step(v)) for v in range(256)]}, ahead={g: v + 1 for v, g in enumerate(see)})], see=see))]

    def data(self, a, op, tag, s, after):
        code, sets = op >> 21 & 15, op >> 20 & 1
        rn, rd = op >> 16 & 15, op >> 12 & 15
        name = "AND EOR SUB RSB ADD ADC SBC RSC TST TEQ CMP CMN ORR MOV BIC MVN".split()[code]
        writes = name not in ("TST", "TEQ", "CMP", "CMN")
        logical = name in ("AND", "EOR", "TST", "TEQ", "ORR", "MOV", "BIC", "MVN")
        if tag in ("drop", "done", "grow"):
            return self.stack_loop(a, tag, s, after)
        o = self.operand(a, op)
        const = o[1] if o[0] == "const" else None
        unary = name in ("MOV", "MVN")
        base = a + 8 if rn == PC and not unary else None
        carry = self.shift_carry(o) if sets and logical else []
        if const is not None and (unary or base is not None):        # everything is known now
            v = {"MOV": const, "MVN": ~const, "ADD": (base or 0) + const, "SUB": (base or 0) - const}.get(name)
            if v is None:
                raise Untranslatable("constant expression")
            if not sets and rd not in (PC, SP):
                return self.constant(f"R{rd}", v & FULL) + self.then(after)
            calc = self.constant("U", v & FULL) + [("T", self.fetch("U", True))]
        elif name == "MOV" and o[0] == "reg" and not sets and rd not in (PC, SP):
            m = o[1]
            if m == rd:
                return self.then(after)
            right = ORDER.index(m) > ORDER.index(rd)
            return [(f"R{rd}", self.fetch(f"R{m}") if right else self.write(f"R{m}"))] + self.then(after)
        elif unary:
            calc = self.shifted(o) + (self.t("NOT") if name == "MVN" else [])
        elif rd == SP and rn == SP and const is not None and name in ("ADD", "SUB") and not sets:
            if const & 3 or const > 0x8000:
                raise Untranslatable("odd stack adjustment")
            if name == "ADD":
                return self.pop_words(const // 4) + self.move_sp(const) + self.then(after)
            return self.move_sp(-const) + (self.insert(const // 4) if const else []) + self.then(after)
        elif base is not None:
            if name != "ADD":
                raise Untranslatable("pc operand")
            calc = self.shifted(o) + self.addk(base)
        else:
            calc = self.binary(name, rn, o, const)
        effects = (carry + [("F", self["FLAGSNZ"])] if logical else [("F", self["FLAGS"])]) if sets else []
        if not writes:
            return calc + effects + self.then(after)
        if rd == PC:
            if sets:
                raise Untranslatable("exception return")
            return calc + self.indirect_jump()
        if rd == SP:
            if sets:
                raise Untranslatable("flags of a stack move")
            # T holds the new sp. Turn it into a distance, then drop words one by one.
            return calc + self.t("NORM", "SUBSP.1") + self.then((a, "drop"))
        return calc + effects + self.put_t(rd) + self.then(after)

    def binary(self, name, rn, o, const):
        """T := rn (name) operand."""
        t = self.t
        if name in ("ADD", "CMN"):
            if const is not None:
                return self.get(rn) + self.addk(const)
            return self.get(rn) + self.get_u(o[1]) + t("ADD.0") if o[0] == "reg" else self.shifted(o) + self.get_u(rn) + t("ADD.0")
        if name in ("SUB", "CMP"):
            if const is not None:
                return self.get(rn) + self.addk(~const, 1)
            return self.get(rn) + self.get_u(o[1]) + t("SUB.1") if o[0] == "reg" else self.shifted(o) + t("NOT") + self.get_u(rn) + t("ADD.1")
        if name == "RSB":
            if const is not None:
                return self.get(rn) + t("NOT") + self.addk(const, 1)
            return self.shifted(o) + self.get_u(rn) + t("SUB.1")
        if name in ("ADC", "SBC"):
            if const is not None:
                return self.get(rn) + self.constant("U", const if name == "ADC" else ~const & FULL) + t("ADD.F")
            if o[0] == "reg":
                return self.get(rn) + self.get_u(o[1]) + t("ADD.F" if name == "ADC" else "SUB.F")
            return self.shifted(o) + (t("NOT") if name == "SBC" else []) + self.get_u(rn) + t("ADD.F")
        if name == "RSC":
            if const is not None:
                return self.get(rn) + t("NOT") + self.constant("U", const) + t("ADD.F")
            return self.shifted(o) + self.get_u(rn) + t("SUB.F")
        op = {"AND": "AND", "TST": "AND", "EOR": "EOR", "TEQ": "EOR", "ORR": "ORR", "BIC": "BIC"}[name]
        if const is not None:
            return self.get(rn) + (self.logick("AND", ~const & FULL) if op == "BIC" else self.logick(op, const))
        if o[0] == "reg":
            return self.get(rn) + self.get_u(o[1]) + t(f"{op}.U")
        return self.shifted(o) + (t("NOT") if op == "BIC" else []) + self.get_u(rn) + t(f"{'AND' if op == 'BIC' else op}.U")

    def stack_loop(self, a, tag, s, after):
        """T = distance of the new sp from the present one, a multiple of four. One word per round."""
        if tag == "drop":
            self.go[s], self.take[s], self.more[s] = self.state(after), self.state((a, "done")), self.state((a, "grow"))
            return [("STATE", self.zero_t())]
        step = self.pop_words(1) + self.move_sp(4) if tag == "done" else self.insert(1) + self.move_sp(-4)
        return step + self.t("NORM") + self.addk(-4 if tag == "done" else 4) + self.then((a, "drop"))

    def zero_t(self):
        """At STATE: GO if T is zero, TAKE if it is positive, MORE if it is negative."""
        cls = {g: 1 if (g - self.base[n]) % 256 == 0 else 2 for n in self.T for g in self.digits(n)}
        cls.update({g: 3 for g in self.digits("T3") if (g - self.base["T3"]) % 256 > 127})
        rules = [((), (), (x, y, z, w), [(0, self["MORE" if w == 3 else "GO" if x == y == z == w == 1 else "TAKE"])])
                 for x in (1, 2) for y in (1, 2) for z in (1, 2) for w in (1, 2, 3)]
        return self.once("TZERO", lambda: [otl.chain_classes(self.run, {0: rules}, ahead=cls)], see=list(cls))

    def clz(self):
        for i, u in enumerate(self.U if not self.known("CLZ") else ()):
            cls = {self.base[u] + v: 1 + 8 - v.bit_length() for v in range(256)}
            rules = [((), (), (1 + z,), self.put(8 * (3 - i) + z)) for z in range(8)]
            rules.append(((), (), (9,), [(0, self[f"CLZ.{i - 1}"])] if i else self.put(32)))
            self.define(f"CLZ.{i}", otl.chain_classes(self.all, {0: rules}, ahead=cls), see=self.digits(u))
        self.on("CLZ", [*((j, k) for j in (0, 2, 3) for _, k in self.put(0)), (1, self["CLZ.3"])])
        return self.t("CLZ")

    def extend(self, op):
        kind, rn, rd, rot, rm = op >> 20 & 7, op >> 16 & 15, op >> 12 & 15, op >> 10 & 3, op & 15
        if kind not in (2, 3, 6, 7):
            raise Untranslatable("parallel extend")
        load = self.get_u(rm) + [("T", self.shift(3, 8 * rot))] if rot else self.get(rm)
        mask = 0xffff if kind & 1 else 0xff
        if rn != PC:
            if kind < 6:
                raise Untranslatable("signed extend and add")
            return load + self.logick("AND", mask) + self.get_u(rn) + self.t("ADD.0") + self.put_t(rd)
        if kind >= 6:
            return load + self.logick("AND", mask) + self.put_t(rd)
        return load + self.put_t(rd) + [(f"R{rd}", self["SIGN16" if kind & 1 else "SIGN8"])]

    def product(self, a, op, tag, after):
        """mul and mla in place. umull and smull run a routine of kernel.S, with everything it clobbers saved."""
        long, signed, acc, sets = op >> 23 & 1, op >> 22 & 1, op >> 21 & 1, op >> 20 & 1
        rd, ra, rs, rm = op >> 16 & 15, op >> 12 & 15, op >> 8 & 15, op & 15
        if sets or PC in (rd, rs, rm):
            raise Untranslatable("odd product")
        if not long:
            rs, rm = sorted((rs, rm), key=ORDER.index)      # it commutes, so few registers need lookups
            start = self.get(ra) if acc else self.t("ZERO4")
            return start + self.get_u(rm) + self.times(rs) + self.put_t(rd) + self.then(after)
        if acc:
            raise Untranslatable("accumulating long product")
        used = (0, 1, 2, 3, 12)
        if tag is None:
            return ([("SF", self["SAVEF"])] + self.insert(used) + self.get(rm) + self.get_u(rs) + self.put_t(0)
                    + [("R1", self.write("U"))] + self.site((a, "product")) + self.then(self.multiply[signed]))
        out = self.get(2) + self.get_u(3)
        for r in used:
            out += [(f"R{r}", self["READ.K"]), *self.pop_words(1)]
        return out + [("F", self["LOADF"])] + self.put_t(ra) + [(f"R{rd}", self.write("U"))] + self.then(after)

    # Memory
    def address(self, a, op, extra):
        """(base register, constant offset or None, (operand, up) or None)"""
        rn, up = op >> 16 & 15, op >> 23 & 1
        if extra:
            o = ("const", op >> 4 & 0xf0 | op & 15) if op >> 22 & 1 else ("reg", op & 15)
        elif op >> 25 & 1:
            o = self.operand(a, op & ~(1 << 25))
        else:
            o = ("const", op & 0xfff)
        if o[0] == "const":
            return rn, o[1] if up else -o[1], None
        return rn, None, (o, up)

    def effective(self, rn, k, index):
        """T := rn + offset."""
        return self.get(rn) + self.addk(k) if k is not None else self.binary("ADD" if index[1] else "SUB", rn, index[0], None)

    def transfer(self, a, op, tag, s, after, extra=False):
        pre, wb, is_load, rd = op >> 24 & 1, op >> 21 & 1, op >> 20 & 1, op >> 12 & 15
        if extra:
            sh = op >> 5 & 3
            if not is_load and sh in (2, 3):
                return self.double(a, op, sh == 2, after)
            size = {1: "h", 2: "sb", 3: "sh"}[sh]
        else:
            size = "b" if op >> 22 & 1 else "w"
        if not pre and wb:
            raise Untranslatable("user mode transfer")
        rn, k, index = self.address(a, op, extra)
        leave = self.indirect_jump() if is_load and rd == PC else self.then(after)
        if rn == PC and k is None and is_load and pre and not wb and index[1]:
            return self.load(rd, self.shifted(index[0]) + self.addk(a + 8), size) + leave
        if rn == PC:
            if not is_load or k is None or rd == PC or not pre or wb:
                raise Untranslatable("pc-relative transfer")
            at = a + 8 + k
            v = self.constants[at & ~3] >> 8 * (at & 3)
            v = {"w": v, "b": v & 255, "h": v & 0xffff}.get(size)
            if v is None or size != "b" and at & (3 if size == "w" else 1):
                raise Untranslatable("odd literal")
            return self.constant(f"R{rd}", v) + leave
        if tag == "second":        # the first bytes are done, U still has the address
            return ([("T", self.fetch("U", True))] + self.addk(4) + self.t("LOAD") + [(f"R{rd}", self["READW2.S"]), ("TOP", self["FREE"])] + leave)
        writeback = wb or not pre
        if rn == SP and not writeback and k is not None and 0 <= k < 240:
            return (self.stack_load if is_load else self.stack_store)(rd, k, size) + leave
        if rn == SP and writeback:
            if k is None or size != "w" or k & 3 or rd == SP:
                raise Untranslatable("stack writeback")
            if pre and k < 0 and not is_load:
                put = self.insert((rd,)) if k == -4 else self.insert(-k // 4) + [self.stack_word(0, self.write(f"R{rd}"))]
                return put + self.move_sp(k) + leave
            if not pre and k > 0 and is_load:
                return self.stack_load(rd, 0, size) + self.pop_words(k // 4) + self.move_sp(k) + leave
            raise Untranslatable("stack writeback")
        if rd == rn and writeback:
            raise Untranslatable("base written twice")
        address = self.effective(rn, k, index) if pre else self.get(rn)
        if a in self.unaligned and size == "h" and not is_load and not writeback and k is not None:
            # memset writes halves at odd addresses, perhaps across two words: one byte at a time
            return (self.store(rd, address, "b") + self.effective(rn, k + 1, None) + self.t("CHECK", "LOAD")
                    + [("U", self.ahead(self.R[rd][1])), ("TOP", self["PUTB.M"]), ("TOP", self["PUTB.K"])] + leave)
        if a in self.unaligned and is_load and size == "w" and not writeback and rd != PC:
            self.next = None
            self.take[s], self.go[s] = self.state((a, "second")), self.state(after)
            return (address + [("U", self.write("T"))] + self.t("CHECK", "LOAD") + [(f"R{rd}", self["READW1.S"]), ("TOP", self["FREE"]),
                                                                                  ("STATE", self["ALIGNED"])])
        if wb:
            address = address + self.put_t(rn)
        body = self.load(rd, address, size) if is_load else self.store(rd, address, size)
        if not pre:
            body += self.effective(rn, k, index) + self.put_t(rn)
        return body + leave

    def load(self, rd, address, size):
        out = address + self.t({"w": "CHECKW", "b": "CHECK", "sb": "CHECK", "h": "CHECKH", "sh": "CHECKH"}[size], "LOAD")
        free = [("TOP", self["FREE"])]
        if rd == PC:
            if size != "w":
                raise Untranslatable("jump through a byte")
            return out + self.t("READT.S") + free
        read = {"w": ["READ.S"], "b": ["READB.S", "HIGH0"], "h": ["READH.S", "ZERO16"], "sb": ["READB.S", "SIGN8"], "sh": ["READH.S", "SIGN16"]}[size]
        return out + [(f"R{rd}", self[n]) for n in read] + free

    def store(self, rd, address, size):
        if rd == PC:
            raise Untranslatable("store pc")
        if size == "w":
            return address + self.t("CHECKW") + self.get_u(rd) + self.t("STORE") + [("TOP", self["PUT.U.K"])]
        act = {"b": "PUTB", "h": "PUTH"}[size]
        return (address + self.t("CHECK" if size == "b" else "CHECKH", "LOAD") + self.get_u(rd)
                + [("TOP", self[f"{act}.M"]), ("TOP", self[f"{act}.K"])])

    def stack_load(self, rd, k, size):
        w, b = divmod(k, 4)
        mark, free = [self.stack_word(w, "MARK.K")], [self.stack_word(w, "UNMARK.SK")]
        if size == "w":
            if b:
                raise Untranslatable("unaligned stack word")
            if rd == PC:
                return mark + self.t("READT.SK") + free if w else self.t("READT.K")
            return mark + [(f"R{rd}", self["READ.SK"])] + free if w else [(f"R{rd}", self["READ.K"])]
        r = f"R{rd}"
        if size in ("b", "sb"):
            return mark + [(r, self[f"READB.SK.{b}"]), (r, self["HIGH0" if size == "b" else "SIGN8"])] + free
        if b & 1:
            raise Untranslatable("unaligned stack half")
        return mark + [(r, self[f"READH.SK.{b}"]), (r, self["ZERO16" if size == "h" else "SIGN16"])] + free

    def stack_store(self, rd, k, size):
        w, b = divmod(k, 4)
        if rd == PC:
            raise Untranslatable("store pc")
        if size == "w":
            if b:
                raise Untranslatable("unaligned stack word")
            return [self.stack_word(w, self.write(f"R{rd}"))]
        if size == "h" and b & 1:
            raise Untranslatable("unaligned stack half")
        return self.get_u(rd) + [self.stack_word(w, f"PUT{size.upper()}.{b}")]

    def double(self, a, op, is_load, after):
        pre, wb, rd = op >> 24 & 1, op >> 21 & 1, op >> 12 & 15
        rn, k, index = self.address(a, op, True)
        if rd & 1 or rd == LR:
            raise Untranslatable("odd pair")
        leave = self.then(after)
        if k is None:
            if wb or not pre or not is_load or rn == PC:
                raise Untranslatable("double with an index register")
            at = self.effective(rn, None, index)
            pair = [(rd, at), (rd + 1, at + self.t("NORM") + self.addk(4))]
            if rd in (rn, index[0][1]):
                pair.reverse()
            if rd + 1 in (rn, index[0][1]) and pair[0][0] == rd + 1:
                raise Untranslatable("double overwrites its address")
            return [r for reg, where in pair for r in self.load(reg, where, "w")] + leave
        if rn == PC:
            if not is_load or wb or not pre:
                raise Untranslatable("double near pc")
            return self.constant(f"R{rd}", self.constants[a + 8 + k]) + self.constant(f"R{rd + 1}", self.constants[a + 12 + k]) + leave
        if rn == SP:
            act = self.stack_load if is_load else self.stack_store
            if pre and not wb and 0 <= k < 236:
                return act(rd, k, "w") + act(rd + 1, k + 4, "w") + leave
            if pre and wb and k <= -8 and not is_load and not k & 3:
                return self.insert(-k // 4) + act(rd, 0, "w") + act(rd + 1, 4, "w") + self.move_sp(k) + leave
            if not pre and k >= 8 and is_load and not k & 3:
                return act(rd, 0, "w") + act(rd + 1, 4, "w") + self.pop_words(k // 4) + self.move_sp(k) + leave
            if wb or not pre:
                raise Untranslatable("stack writeback")
        at = k if pre else 0
        act = self.load if is_load else self.store
        pair = [(rd, at), (rd + 1, at + 4)]
        if is_load and rd == rn:
            pair.reverse()                                               # the base goes last
        if is_load and rn in (rd, rd + 1) and (wb or not pre):
            raise Untranslatable("base written twice")
        out = [r for reg, off in pair for r in act(reg, self.get(rn) + self.addk(off), "w")]
        if wb or not pre:
            out += self.get(rn) + self.addk(k) + self.put_t(rn)
        return out + leave

    def multiple(self, a, op, tag, after):
        pre, up, wb, is_load, rn = op >> 24 & 1, op >> 23 & 1, op >> 21 & 1, op >> 20 & 1, op >> 16 & 15
        if op >> 22 & 1:
            raise Untranslatable("user registers")
        regs = [r for r in range(16) if op >> r & 1]
        n = len(regs)
        if rn == SP:
            if not is_load and pre and not up and wb:                    # push
                if SP in regs[1:] or PC in regs:         # the lowest register is stored before sp changes
                    raise Untranslatable("push of sp or pc")
                most = self.room // 4
                if tag == "rest":
                    return self.insert(tuple(regs[:-most])) + self.move_sp(-4 * (n - most)) + self.then(after)
                if n > most:
                    return self.insert(tuple(regs[-most:])) + self.move_sp(-4 * most) + self.then((a, "rest"))
                return self.insert(tuple(regs)) + self.move_sp(-4 * n) + self.then(after)
            if is_load and not pre and up and wb:                        # pop
                if SP in regs:
                    raise Untranslatable("pop of sp")
                out = []
                for r in regs:
                    out += (self.t("READT.K") if r == PC else [(f"R{r}", self["READ.K"])]) + self.pop_words(1)
                return out + self.move_sp(4 * n) + (self.indirect_jump() if PC in regs else self.then(after))
            if wb or not up or PC in regs:
                raise Untranslatable("stack multiple")
            act = self.stack_load if is_load else self.stack_store
            return [r for j, reg in enumerate(regs) for r in act(reg, 4 * (j + pre), "w")] + self.then(after)
        if SP in regs or PC in regs:
            raise Untranslatable("multiple with sp or pc")
        first = (4 if pre else 0) if up else -4 * n + (0 if pre else 4)
        order = list(enumerate(regs))
        if rn in regs:
            if wb:
                raise Untranslatable("base written twice")
            order.sort(key=lambda x: x[1] == rn)                         # the base goes last
        act = self.load if is_load else self.store
        out = [r for j, reg in order for r in act(reg, self.get(rn) + self.addk(first + 4 * j), "w")]
        if wb:
            out += self.get(rn) + self.addk(4 * n if up else -4 * n) + self.put_t(rn)
        return out + self.then(after)

    def vstr(self, a, op):
        """musl initialises pairs of words from a 64-bit literal: vldr dN, =x and vstr dN, [rn, #k]."""
        d = op >> 12 & 15 | op >> 18 & 16
        b = a - 4
        while b in self.code and b > a - 160:
            prev = self.code[b]
            if branch(b, prev) is not None or service(prev) is not None:
                break
            if prev & 0x0f3f0f00 == 0x0d1f0b00 and prev >> 28 == 14 and (prev >> 12 & 15 | prev >> 18 & 16) == d:
                at = b + 8 + (4 * (prev & 255) if prev >> 23 & 1 else -4 * (prev & 255))
                k = 4 * (op & 255) if op >> 23 & 1 else -4 * (op & 255)
                rn, out = op >> 16 & 15, []
                for i in (0, 4):
                    v = self.constant("U", self.constants[at + i])
                    if rn == SP:
                        out += v + [self.stack_word((k + i) // 4, self.write("U"))]
                    else:
                        out += self.get(rn) + self.addk(k + i) + self.t("CHECKW") + v + self.t("STORE") + [("TOP", self["PUT.U.K"])]
                return out
            b -= 4
        raise Untranslatable("floating point")

    def site(self, label):
        """KLR := the number of a return address."""
        if label not in self.sites:
            self.sites.append(label)
        return [("KLR", self["BLANK"]), ("KLR", self[f"SET.{self.sites.index(label)}"])]

    def service(self, a, number, s, after):
        if number == 0:
            return self.site(after) + self.then(self.kernel)
        if number == 1:
            return [("STATE", self["RETURN.SITE"])]
        if number == 2:
            # EMIT inserts one glyph, so every later index is one higher.
            self.go[s] = self.state(after)
            later = [(1, self["GO"]), (1 + self.at["COL"], self["COLUMN"]), (1 + self.at["ROW"], self["LINE"])]
            return [("STATE", self["EMIT"]), *(("STATE", self[n]) for n in ("PLACE", "INK", "RETURN")), *later]
        if number == 3:
            return [("STATE", self["AWAIT"]), ("R0", self["KEY"]), ("R0", self["HIGH0"]), ("TOP", self["EAT"])] + self.then(after)
        if number == 4:
            return [("STATE", self["STOP.HALT"])]
        if number == 5:
            see = self.digits(self.R[TP][0])
            return [("KLR", self.once("SET.TLS", lambda: [otl.context(self.digits("KLR"), [see], [(1, self.write("R0"))])], see=see))] + self.then(after)
        raise Untranslatable("service call")

    # --- assembly
    def steps(self):
        self.jump_tables()
        printing = [self.state(l) for l in self.labels for a, tag in [l if isinstance(l, tuple) else (l, None)]
                    if service(self.code[a]) == 2 and (tag == "then") == (self.code[a] >> 28 < 14)]
        self.define("EMIT", otl.multiple({s: [self.slot, s] for s in printing or self.run[:1]}))
        rules = []
        for label in self.labels:
            records = [(self.at[h] if isinstance(h, str) else h, k) for h, k in self.translate(label)]
            wide = min(max(max((i for i, _ in records), default=0), self.at["T3"]), self.at["TOP"])
            rules.append((self.state(label), wide, records))
        see = [self.top, self.busy, self.dead, self.nowhere]
        blocked = [self.nowhere, self.dead, *(self.blank[n] for n in self.shown.values())]
        for n in self.shown.values():
            see += [*self.digits(n), self.blank[n]]
        tables, chunk, size = [], [], 0
        for rule in [*rules, None]:
            n = 8 + 2 * rule[1] + 4 * len(rule[2]) if rule else 1 << 30
            if chunk and size + n > 55000:
                kinds = {s: i + 1 for i, (s, _, _) in enumerate(chunk)}
                stop = len(chunk) + 1
                tables += otl.classes(list(kinds), {**kinds, **{g: stop for g in blocked}},
                                      {kinds[s]: [((0,) * wide, records)] for s, wide, records in chunk})
                chunk, size = [], 0
            if rule:
                chunk.append(rule)
                size += n + 4
        tables.append(otl.context(self.run, [], [(0, self["GO.J"])]))     # no rule accepts the machine: stop at once
        self.define("STEP", tables, see=see, stop=None)
        self.records = {self.labels[s - self.first_state]: r for s, _, r in rules}
        split = lambda m: [otl.single(dict(part)) for part in chunks(sorted(m.items()), 15000)]
        self.define("GO", split(self.go))
        self.define("TAKE", split(self.take))
        if self.more:
            self.define("MORE", split(self.more))
        self.define("RETURN.SITE", otl.chain_classes(self.run, {0: [
            ((), (), (n + 1,), [(0, self["GO.J"]), *self.jump_to(self.number[l])]) for n, l in enumerate(self.sites)] or [((), (), (999,), [])]},
            ahead={self.base["KLR"] + n: n + 1 for n in range(len(self.sites))}), see=self.digits("KLR"))
        self.tree("RUN", self.run, "STEP", 7, self.printed, fan=8)

    def jump_to(self, i):
        """Records that turn J into the state of indirect target number i."""
        return [(0, self[f"JH.{i >> 7}"]), (0, self[f"JL.{i & 127}"])]

    def jump_tables(self):
        """TARGET: from J to the state of the address in T."""
        n = len(self.indirect)
        self.define("GO.J", otl.single_to(self.run, self.jump))
        for x in range(-(-n // 128)):
            self.define(f"JH.{x}", otl.single({self.jump: self.jx + x}))
        for y in range(min(128, n)):
            self.define(f"JL.{y}", otl.single({self.jx + x: self.first_state + 128 * x + y for x in range(-(-n // 128)) if 128 * x + y < n}))
        by = defaultdict(list)
        for i, a in enumerate(self.indirect):
            if not isinstance(a, tuple):
                by[a >> 8 & 255].append((a, i))
        value = lambda g, i: (g - self.base[f"T{i}"]) % 256
        see = [g for n in ("T0", "T2", "T3") for g in self.digits(n)]
        for x, targets in by.items():
            low, high = {a & 255 for a, _ in targets}, {a >> 16 for a, _ in targets}
            kinds = {**{g: 1 + value(g, 0) for g in self.digits("T0") if value(g, 0) in low},
                     **{g: 300 + value(g, 2) for g in self.digits("T2") if value(g, 2) in high},
                     **{g: 600 for g in self.digits("T3") if value(g, 3) == 0}}
            self.define(f"TARGET.{x}", otl.chain_classes([self.jump], {0: [
                ((), (), (1 + (a & 255), 300 + (a >> 16), 600), self.jump_to(i)) for a, i in targets]}, ahead=kinds), see=see)
        self.define("TARGET", otl.chain_classes([self.jump], {0: [((), (), (1 + x,), [(0, self[f"TARGET.{x}"])]) for x in sorted(by)] or [((), (), (999,), [])]},
                                                ahead={g: 1 + value(g, 1) for g in self.digits("T1")}), see=self.digits("T1"))

    # --- the finished font
    def initial_run(self, start):
        cells = {n: self.digit(n, 0) for n in self.near if n in self.base}
        row, col, out = 0, 0, []
        for c in start.get("screen", b""):              # text that is already on the screen
            if 32 <= c < 127:
                out.append(self.digit(self.outs[row], c))
                col += 1
            elif c == 10:
                out.append(self.digit("CR", col))
                row, col = row + 1, 0
        site = self.sites.index(start["klr"]) if start["klr"] in self.sites else 0
        cells.update(STATE=self.state(start["pc"]), F=self.digit("F", start["flags"]), ROW=self.digit("ROW", row), COL=self.digit("COL", col),
                     KLR=self.digit("KLR", site), WAY=self.way["Q"])
        for r, v in {**start["registers"], TP: start["tls"]}.items():
            cells.update({n: self.digit(n, b) for n, b in zip(self.R[r], lanes(v))})
        word = lambda kind, v: [self.digit(f"{kind}{i}", b) for i, b in enumerate(lanes(v))]
        out += [*(cells[n] for n in self.near), self.fence, self.fence, self.top]
        for v in start["stack"][:start["front"]]:
            out += word("K", v)
        for n, a in enumerate(self.words):
            if n % (PAGE * PAGES) == 0:
                out.append(self.group)
            if n % PAGE == 0:
                out.append(self.page)
            out += word("M", start["memory"][a])
        for v in start["stack"][start["front"]:]:
            out += word("K", v)
        return [*out, self.wall, self.wall]

    def draw(self, names):
        outlines, bearing = {}, {}
        for c in range(32, 127):
            outlines[names[self.shape + c]], bearing[c] = pixels.cell(chr(c), DOT)
            self.advances[self.shape + c], self.bearing[self.shape + c] = CELL, bearing[c]

        def shifted(c, row):
            g, piece = Glyph(), GlyphComponent()
            g.numberOfContours = -1
            piece.glyphName, piece.x, piece.y, piece.flags = names[self.shape + c], 0, -LINE * row, 4
            g.components = [piece]
            return g
        for r, o in enumerate(self.outs):
            for c in range(33, 127):
                g = self.base[o] + c
                outlines[names[g]], self.bearing[g] = shifted(c, r), bearing[c]
            for first, c in ((self.cursor, "_"), (self.failed, "?")):
                outlines[names[first + r]] = shifted(ord(c), r)
                self.advances[first + r], self.bearing[first + r] = CELL, bearing[ord(c)]
        return outlines

    def build(self, path, family, outlines=True):
        rows = {self.base["ROW"] + r: 1 + r for r in range(ROWS)}
        broken = [*self.run, self.jump, *range(self.jx, self.first_state)]
        for name, first, group in (("CURSOR", self.cursor, [self.stops["WAIT"]]), ("ERROR", self.failed, broken)):
            for r in range(ROWS):
                self.define(f"{name}.{r}", otl.single_to(group, first + r))
        finish = [otl.chain_classes(group, {0: [((), (), (1 + r,), [(0, self[f"{name}.{r}"])]) for r in range(ROWS)]}, ahead=rows)
                  for name, group in (("CURSOR", [self.stops["WAIT"]]), ("ERROR", broken))]
        hidden = [g for g in range(1, self.count) if g not in self.bases and g != self.pad]
        top = [(0, None, [otl.multiple({b: self.initial_run(s) for b, s in zip(self.begin, self.starts)})]),
               (0, None, [otl.context(self.run, [], [(0, self["STEP" if self.single else "RUN"])])]),
               (0, self.marks(list(rows)), finish),
               (0, None, [otl.multiple({g: [] for g in part}) for part in chunks(hidden, 8000)])]
        order = [0, *[1] * self.rounds, 2, 3]
        cmap = {**{ord(c): self.void for c in SCRIPTS}, 0xa0: self.key + 32, ord(PAD): self.pad,
                **{ord(c): g for c, g in zip(STARTS, self.begin)}, **{c: self.key + c for c in range(32, 127)}}
        moves = {self.base["CR"] + c: -CELL * c for c in range(1, 128)}
        gpos = otl.layout([(0, None, [otl.adjust(moves)])], [0], ("dist", [0]), extension=9)
        return self.font(path, family, cmap, top, order, self.draw if outlines else lambda names: {}, gpos=gpos, em=EM)

    # --- reading a glyph run back, for tests only
    def find(self, glyphs):
        return next(i for i, g in enumerate(glyphs) if g in self.run or self.kind[g] in self.stops or g == self.jump)

    def decode(self, glyphs, at):
        """({register: value or None}, flags, [stack word, ...], [other word, ...])"""
        value, kind = self.value, self.kind
        cell = dict(zip(self.near, glyphs[at:]))
        regs = {r: sum(value[cell[n]] << 8 * i for i, n in enumerate(names)) if all(kind[cell[n]] == n for n in names) else None
                for r, names in self.R.items()}
        k0, m0, s0 = self.base["K0"], self.base["M0"], self.base["SM0"]
        k, m = [], []
        for g in glyphs[at + len(self.near) + 3:]:
            if k0 <= g < k0 + 1024:
                k.append(g - k0)
            elif m0 <= g < m0 + 1024:
                m.append(g - m0)
            elif s0 <= g < s0 + 1024:
                m.append(g - s0)
        join = lambda c: [c[i] | c[i + 1] - 256 << 8 | c[i + 2] - 512 << 16 | c[i + 3] - 768 << 24 for i in range(0, len(c), 4)]
        return regs, value[cell["F"]], join(k), join(m)

    def screen(self, glyphs):
        """The character grid a reader sees, from final glyph ids."""
        grid, col = {}, 0
        for g in glyphs:
            k, v = self.kind[g], self.value[g]
            if k in self.outs:
                grid[self.outs.index(k), col] = chr(v)
                col += 1
            elif k == "CR":
                col -= v
            elif k in ("CURSOR", "ERROR"):
                grid[v, col] = "\u2588" if k == "CURSOR" else "\u2717"
                col += 1
        rows = 1 + max((r for r, _ in grid), default=-1)
        return "\n".join("".join(grid.get((r, c), " ") for c in range(1 + max((c for q, c in grid if q == r), default=-1))) for r in range(rows))
