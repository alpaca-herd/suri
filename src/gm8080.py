"""Intel 8080 machine code, translated to glyph rules. See gm.py for the idea.

Each reachable instruction becomes one STATE glyph and one STEP rule. Everything a rule
does goes through shared lookups: copy a register, add, load a byte, set flags. Memory is
a list of glyph pages ordered by how often the reference CPU used each byte.
"""
from collections import Counter
from operator import itemgetter

from fontTools.ttLib.tables._g_l_y_f import Glyph, GlyphComponent

from gm import COLUMNS, Machine
from i8080 import AC, CY, SZP
import otl
import pixels

NEAR = "STATE A F T U B C D E H L SH SL COL ROW BUS WL WH Q DSK ST TK SC DL DH".split()
AT = {n: i for i, n in enumerate(NEAR)}
REG = "BCDEHLMA"
PAIR = {0: ("B", "C"), 1: ("D", "E"), 2: ("H", "L"), 3: ("SH", "SL"), "W": ("WH", "WL")}
ROWS, CELL, LINE, EM = 40, 384, 640, 640
PAD = "\u00b7"                    # middle dot
# Two letters of two scripts, drawn as nothing. After an edit Chrome reuses old shaping results
# for text around the change, unless the paragraph mixes scripts. Then it shapes all of it.
SCRIPTS = "\u0391\u3042"
PAGE = 58
LONG = {0x01, 0x11, 0x21, 0x31, 0x22, 0x2a, 0x32, 0x3a, 0xc3, 0xcd, *range(0xc2, 0x100, 8), *range(0xc4, 0x100, 8)}
SHORT = {*range(0x06, 0x40, 8), *range(0xc6, 0x100, 8), 0xd3, 0xdb}
INVALID = {0x08, 0x10, 0x18, 0x20, 0x28, 0x30, 0x38, 0xcb, 0xd9, 0xdd, 0xed, 0xfd}


def length(op):
    return 3 if op in LONG else 2 if op in SHORT else 1


def reach(memory, entries, inside):
    """Static traversal from known entry points: address -> instruction bytes."""
    code, work = {}, list(entries)
    while work:
        pc = work.pop()
        while pc not in code and inside(pc):
            op = memory[pc]
            if op in INVALID:
                break
            n = length(op)
            raw = bytes(memory[pc:pc + n])
            code[pc] = raw
            follow = pc + n
            if n == 3 and (op == 0xc3 or op == 0xcd or op & 7 in (2, 4) and op >= 0xc0):
                target = raw[1] | raw[2] << 8
                if op == 0xc3:
                    pc = target
                    continue
                work.append(target)
            elif op & 0xc7 == 0xc7:
                work.append(op & 0x38)
            elif op in (0xc9, 0xe9, 0x76):
                break
            pc = follow
    return code


class Font8080(Machine):
    def __init__(self, *, code, start, rom, locked, pages, initial, ports, variants=({},), rounds=64, single=False,
                 resume=None):
        """code: {address: bytes}. rom: {address: byte}. locked: addresses that only accept
        their fixed content. pages: [[address, ...], ...] in tape order. initial: RAM bytes.
        variants: changes to the initial bytes, one dictionary per start character.
        rounds: top-level repeats of RUN, each good for at least 60 printed characters.
        single: run one instruction per top-level lookup, so that a test can look in between.
        resume: near cell values to start from instead of a cold machine."""
        super().__init__(1 + rounds + 2)
        self.rounds, self.ports, self.pages, self.initial, self.variants = rounds, ports, pages, initial, variants
        self.single, self.resume = single, resume or {}
        self.code, self.rom, self.locked = code, rom, locked
        self.where = {a: (k, i) for k, p in enumerate(pages) for i, a in enumerate(p)}
        assert not set(self.where) & set(rom) and all(len(p) <= PAGE for p in pages)
        registers = [n for n in NEAR if n not in ("STATE", "BUS", "DSK", "T")]
        self.outs = [f"O{r}" for r in range(ROWS)]
        self.cell_types(["T", *registers, "M", "R", "CR", *self.outs],
                        {"T": 1024, "CR": 128, **{o: 128 for o in self.outs}})
        self.bus, self.nowhere = self.glyphs("BUS"), self.glyphs("NOWHERE")
        self.resting.update([*self.digits("M"), self.blank["M"]])
        self.dsk, self.dskf = self.glyphs("DSK"), self.glyphs("DSKF")
        self.page, self.chosen = self.glyphs("P"), self.glyphs("PX")
        self.key, self.eaten = self.glyphs("KEY", 128), self.glyphs("EATEN")
        self.begin, self.slot, self.back = [self.glyphs("BEGIN") for _ in variants], self.glyphs("SLOT"), self.glyphs("BACK")
        self.shape = self.glyphs("SHAPE", 128)
        self.stops = {n: self.glyphs(n) for n in ("WAIT", "HALT", "FAULT", "BADPC", "BADDISK")}
        self.cursor, self.failed = self.glyphs("CURSOR", ROWS), self.glyphs("ERROR", ROWS)
        # Conditional calls and returns test in one state and act in a second one.
        self.addresses = sorted(code)
        second = [a for a in self.addresses if code[a][0] >= 0xc0 and code[a][0] & 7 in (0, 4)]
        self.labels = [*self.addresses, *(("then", a) for a in second)]
        self.number = {a: t for t, a in enumerate(self.labels)}
        self.first_state = self.glyphs("S", len(self.labels))
        self.jump0, self.jumps = self.glyphs("J"), self.glyphs("JX", 128)
        self.run = range(self.first_state, self.first_state + len(self.labels))
        self.start = start
        self.go, self.take = {}, {}
        self.basics(registers)
        self.micro_operations()
        self.memory_operations()
        self.console()
        self.disk()
        self.steps()

    def state(self, label):
        return self.first_state + self.number[label] if label in self.number else self.stops["BADPC"]

    # --- shared lookups
    def micro_operations(self):
        T, U, F = self.base["T"], self.valued("U"), self.digits("F")
        plain = range(256)
        variant = lambda v, cy, ac: T + 256 * (2 * bool(cy) + bool(ac)) + v
        for v in plain:
            for c in (0, 1):
                self.define(f"ADC.{v}.{c}", otl.single({
                    T + a: variant((a + v + c) & 255, a + v + c > 255, (a & 15) + (v & 15) + c > 15) for a in plain}))
            self.define(f"AND.{v}", otl.single({T + a: variant(a & v, 0, (a | v) & 8) for a in plain}))
            self.define(f"XOR.{v}", otl.single({T + a: variant(a ^ v, 0, 0) for a in plain}))
            self.define(f"OR.{v}", otl.single({T + a: variant(a | v, 0, 0) for a in plain}))
        t, seeU, seeUF = self.digits("T"), self.digits("U"), [*self.digits("U"), *F]
        carry = {g: 1 + ((g - self.base["F"]) & 1) for g in F}
        for name, op in (("ADD", lambda v: f"ADC.{v}.0"), ("SUB", lambda v: f"ADC.{v ^ 255}.1"),
                         ("ANA", lambda v: f"AND.{v}"), ("XRA", lambda v: f"XOR.{v}"), ("ORA", lambda v: f"OR.{v}")):
            self.define("T" + name, otl.chain_classes(t, {0: [((), (), (v + 1,), [(0, self[op(v)])]) for v in plain]},
                                                      ahead=U), see=seeU)
        for name, op in (("ADC", lambda v, c: f"ADC.{v}.{c}"), ("SBB", lambda v, c: f"ADC.{v ^ 255}.{1 - c}")):
            self.define("T" + name, otl.chain_classes(
                t, {0: [((c + 1,), (), (v + 1,), [(0, self[op(v, c)])]) for c in (0, 1) for v in plain]},
                back=carry, ahead=U), see=seeUF)
        # Flags, computed at F from the marked value in T.
        def flags(name, value, keep=False):
            kinds = {}
            see = {}
            for g in t:
                v, x = (g - T) % 256, (g - T) // 256
                f = value(v, x >> 1, x & 1)
                see[g] = kinds.setdefault(f, len(kinds) + 1)
            rules = {c: [((), (), (k,), self.put(f & ~CY | c if keep else f)) for f, k in kinds.items()]
                     for c in ((0, 1) if keep else (0,))}
            self.define(name, otl.chain_classes(F, rules, ahead=see,
                                                inputs={g: (g - self.base["F"]) & 1 for g in F} if keep else None), see=t)
        flags("FADD", lambda v, cy, ac: 2 | SZP[v] | (AC if ac else 0) | (CY if cy else 0))
        flags("FSUB", lambda v, cy, ac: 2 | SZP[v] | (AC if ac else 0) | (0 if cy else CY))
        flags("FINC", lambda v, cy, ac: 2 | SZP[v] | (AC if ac else 0), keep=True)
        f0 = self.base["F"]
        self.define("SETCY", otl.single({f0 + v: f0 + (v | 1) for v in plain}))
        self.define("CLRCY", otl.single({f0 + v: f0 + (v & 254) for v in plain}))
        self.define("CMC", otl.single({f0 + v: f0 + (v ^ 1) for v in plain}))
        self.define("FCY", otl.chain_classes(F, {0: [((), (), (1,), [(0, self["CLRCY"])]), ((), (), (2,), [(0, self["SETCY"])])]},
                                             ahead={g: 1 + ((g - T) >= 512) for g in t}), see=t)
        a0 = self.base["A"]
        self.define("CMA", otl.single({a0 + v: a0 + (v ^ 255) for v in plain}))
        self.define("RLC", otl.single({T + v: variant((v << 1 | v >> 7) & 255, v >> 7, 0) for v in plain}))
        self.define("RRC", otl.single({T + v: variant(v >> 1 | (v & 1) << 7, v & 1, 0) for v in plain}))
        for name, op in (("RAL", lambda v, c: variant((v << 1 | c) & 255, v >> 7, 0)),
                         ("RAR", lambda v, c: variant(v >> 1 | c << 7, v & 1, 0))):
            for c in (0, 1):
                self.define(f"{name}.{c}", otl.single({T + v: op(v, c) for v in plain}))
            self.define(name, otl.chain_classes(t, {0: [((c + 1,), (), (), [(0, self[f"{name}.{c}"])]) for c in (0, 1)]},
                                                back=carry), see=F)

        def daa(a, cy, ac):
            fix, out = (6 if a & 15 > 9 or ac else 0), cy
            if a >> 4 > 9 or a >> 4 == 9 and a & 15 > 9 or cy:
                fix, out = fix | 0x60, 1
            return variant((a + fix) & 255, out, (a & 15) + (fix & 15) > 15)
        for k in range(4):
            self.define(f"DAA.{k}", otl.single({T + v: daa(v, k & 1, k >> 1) for v in plain}))
        self.define("DAA", otl.chain_classes(t, {0: [((k + 1,), (), (), [(0, self[f"DAA.{k}"])]) for k in range(4)]},
                                             back={f0 + v: 1 + (v & 1) + 2 * (v >> 4 & 1) for v in plain}), see=F)
        self.copy(["R", "Q"], True, first=[*F, self.blank["F"]], name="FPOP", func=lambda v: v & 0xd7 | 2, stop="wall")
        # 16-bit counting: touch the high byte only when the low byte wraps.
        for hi, lo in PAIR.values():
            ahead = AT[lo] > AT[hi]
            for name, v, op in (("INCZ", 0, "INC"), ("DECZ", 0, "DEC")):
                side = dict(ahead=[[self.digit(lo, v)]]) if ahead else dict(back=[[self.digit(lo, v)]])
                self.define(f"{name}.{lo}", otl.chain(self.digits(hi), records=[(0, self[op])], **side), see=self.digits(lo))
        # Control flow.
        for c, bit in enumerate((0x40, 0x01, 0x04, 0x80)):
            for want in (0, 1):
                self.define(f"IF.{2 * c + want}", otl.chain_classes(
                    self.run, {0: [((), (), (1 + v,), [(0, self["TAKE" if v == want else "GO"])]) for v in (0, 1)]},
                    ahead={f0 + v: 1 + bool(v & bit) for v in plain}), see=F)

    def memory_operations(self):
        P, any_glyph = self.page, range(1, self.count)
        m0, r0, q0 = self.base["M"], self.base["R"], self.base["Q"]
        self.define("SELECT", otl.single({m0 + v: r0 + v for v in range(256)}))
        self.define("RELEASE.1", otl.single({r0 + v: m0 + v for v in range(256)}),
                    otl.single({q0 + v: self.blank["Q"] for v in range(256)}))
        found = [*self.digits("R"), *self.digits("Q")]
        self.define("RELEASE", otl.context([self.bus], [found], [(1, self["RELEASE.1"])]), see=found, stop="wall")
        for i in range(max(map(len, self.pages))):
            self.define(f"SELECT.{i}", otl.context([P], [any_glyph] * (i + 1), [(i + 1, self["SELECT"])]))
        # The address low byte picks the rule set. An unmapped address turns WL into NOWHERE,
        # which no STEP rule accepts, so the machine stops instead of guessing.
        wl = self.digits("WL")
        self.define("LOST.WL", otl.single({g: self.nowhere for g in wl}))
        kinds = {**self.valued("WL", "WH"), **{g: 300 for g in [*self.digits("Q"), self.blank["Q"]]}, P: 301}
        load, store = {v + 1: [] for v in range(256)}, {v + 1: [] for v in range(256)}
        for k, page in enumerate(self.pages):
            for i, a in enumerate(page):
                pick = self[f"SELECT.{i}"]
                load[a % 256 + 1].append(((a // 256 + 1, 300, *[301] * (k + 1)), [(3 + k, pick)]))
                store[a % 256 + 1].append(((), (a // 256 + 1, *[301] * (k + 1)), (), [(2 + k, pick)]))
        for a, v in sorted(self.rom.items()):
            load[a % 256 + 1].append(((a // 256 + 1, 300), [(2, self["BLANK"]), (2, self[f"SET.{v}"])]))
        for a in sorted(self.locked):
            store[a % 256 + 1].append(((self.rom[a] + 1,), (a // 256 + 1,), (), []))
        for v in range(256):
            load[v + 1].append(((), [(0, self["LOST.WL"])]))
            store[v + 1].append(((), (), (), [(0, self["LOST.WL"])]))
        self.define("LOAD", otl.classes(wl, kinds, load), see=list(kinds), stop=None)
        see = {g: c for g, c in kinds.items() if c != 300}
        t = self.valued("T")
        self.define("STORE", otl.chain_classes(wl, store, inputs=see, back=t), see=[*see, *t], stop=None)
        # The selected cell takes the value of T and is an ordinary cell again.
        self.define("CLEAR", otl.single({r0 + v: self.blank["M"] for v in range(256)}))
        self.define("PUT", otl.classes(self.digits("T"), t, {v + 1: [((0,), [(1, self["CLEAR"]), (1, self[f"SET.{v}"])])]
                                                             for v in range(256)}), see=self.digits("R"), stop="wall")

    def console(self):
        t = self.digits("T")
        kind = {}
        for g in t:
            v = (g - self.base["T"]) % 256
            kind[g] = 1 if 32 <= v < 127 else {13: 2, 8: 3, 10: 4}.get(v, 5)
        self.define("COLUMN", otl.chain_classes(self.digits("COL"), {0: [
            ((1,), (), (), [(0, self["INC"])]), ((2,), (), (), self.put(0)), ((3,), (), (), [(0, self["DEC"])])]}, back=kind), see=t)
        r0 = self.base["ROW"]
        self.define("NEXTROW", otl.single({r0 + r: r0 + min(r + 1, ROWS - 1) for r in range(ROWS)}))
        self.define("LINE", otl.chain_classes(self.digits("ROW"), {0: [((4,), (), (), [(0, self["NEXTROW"])])]}, back=kind), see=t)
        self.define("EMIT", otl.multiple({s: [self.slot, s] for s in self.run}))
        self.define("PRINT", otl.chain_classes(self.run, {0: [((), (), (k,), [(0, self["EMIT"])]) for k in (1, 2, 3)]}, ahead=kind), see=t)
        for r, o in enumerate(self.outs):
            self.define(f"SLOT.{r}", otl.single({self.slot: self.blank[o]}))
        self.define("SLOT.CR", otl.single({self.slot: self.blank["CR"]}))
        self.define("SLOT.BS", otl.single({self.slot: self.back}))
        rows = {r0 + r: 10 + r for r in range(ROWS)}
        self.define("PLACE", otl.chain_classes([self.slot], {0: [
            *(((), (), (1, 10 + r), [(0, self[f"SLOT.{r}"])]) for r in range(ROWS)),
            ((), (), (2,), [(0, self["SLOT.CR"])]), ((), (), (3,), [(0, self["SLOT.BS"])])]}, ahead={**kind, **rows}), see=[*t, *rows])
        self.copy(["T"], True, first=[self.blank[o] for o in self.outs], name="INK", values=range(32, 127))
        self.copy(["U"], True, first=[self.blank["CR"]], name="RETURN", values=range(128))
        self.bases.update([self.slot, self.back, *self.digits("CR"), self.blank["CR"], *self.cursor_range(), *self.stops.values()])
        for o in self.outs:
            self.bases.update([*self.digits(o), self.blank[o]])
            for c in range(32, 127):
                self.advances[self.base[o] + c] = CELL
        # Keys. The Enter key is typed as "!", as on a CP/M 3 command line.
        keys = range(self.key, self.key + 128)
        code = {self.key + c: (13 if chr(c) == "!" else c) + 1 for c in range(32, 127)}
        self.define("KEY", otl.chain_classes([*self.digits("A"), self.blank["A"]], {0: [
            ((), (), (c,), self.put(c - 1)) for c in sorted(set(code.values()))]}, ahead=code), see=keys, stop=None)
        self.define("EAT.1", otl.single({k: self.eaten for k in keys}))
        self.define("EAT", otl.context([self.bus], [keys], [(1, self["EAT.1"])]), see=keys, stop=None)
        self.define("STOP.WAIT", otl.single({s: self.stops["WAIT"] for s in self.run}))
        self.define("AWAIT", otl.chain(self.run, ahead=[keys]), otl.chain(self.run, records=[(0, self["STOP.WAIT"])]), see=keys, stop=None)

    def cursor_range(self):
        return [*range(self.cursor, self.cursor + ROWS), *range(self.failed, self.failed + ROWS)]

    def disk(self):
        """A sector read fills three marked pages. The drive's content is part of the font."""
        P, X, any_glyph = self.page, self.chosen, range(1, self.count)
        image, buffers, reload = self.ports["disk"], self.ports["buffers"], self.ports["reload"]
        self.define("MARK", otl.single({P: X}))
        self.define("UNMARK", otl.single({X: P}))
        self.define("DSKFAIL", otl.single({self.dsk: self.dskf}))
        kinds = {**self.valued("DL", "DH"), P: 301}
        rules = []
        for address in buffers:
            k, i = self.where[address]
            assert i == 0 and sum(self.pages[k:k + 3], []) == list(range(address, address + 128))
            rules.append(((address % 256 + 1, address // 256 + 1, *[301] * (k + 3)), [(3 + k + j, self["MARK"]) for j in range(3)]))
        rules.append(((), [(0, self["DSKFAIL"])]))
        self.define("DMA", otl.classes([self.dsk], kinds, {0: rules}), see=[self.dsk, *kinds], stop=None)
        self.define("DMAEND", otl.context([self.dsk], [[X]] * 3, [(j, self["UNMARK"]) for j in (1, 2, 3)]), see=[X], stop="wall")
        sizes = [43, 43, 42]
        parts, rules = {}, []
        spt = self.ports["spt"]
        for s in range(len(image) // 128):
            data, names, at = bytes(image[128 * s:128 * s + 128]), [], 0
            for n in sizes:
                piece = data[at:at + n]
                at += n
                if piece not in parts:
                    parts[piece] = f"PART.{len(parts)}"
                    self.define(parts[piece], otl.context([X], [any_glyph] * n, [
                        (i + 1, x) for i, v in enumerate(piece) for x in (self["BLANK"], self[f"SET.{v}"])]))
                names.append(self[parts[piece]])
            rules.append(((1,), (300, s // spt + 1, s % spt + 1, 301, 301, 301), (),
                          [(1, self["BLANK"]), (1, self["SET.0"]), *((4 + j, n) for j, n in enumerate(names))]))
        kinds = {**self.valued("TK", "SC"), **{g: 300 for g in [*self.digits("ST"), self.blank["ST"]]}, X: 301}
        t = self.valued("T")
        self.define("SECTOR", [otl.chain_classes([self.dsk], {0: rules[i:i + 700]}, inputs=kinds, back=t)
                               for i in range(0, len(rules), 700)], see=[self.dsk, *kinds, *t], stop=None)
        self.define("STOP.DISK", otl.single({s: self.stops["BADDISK"] for s in self.run}))
        self.define("DSKCHECK", otl.chain(self.run, ahead=[[self.dskf]], records=[(0, self["STOP.DISK"])]), see=[self.dskf])
        records = []
        for k, page in enumerate(self.pages):
            cells = [(i, reload[a]) for i, a in enumerate(page) if a in reload]
            if cells:
                self.define(f"RELOAD.{k}", otl.context([P], [any_glyph] * len(page), [
                    (i + 1, x) for i, v in cells for x in (self["BLANK"], self[f"SET.{v}"])]))
                records.append((k + 1, self[f"RELOAD.{k}"]))
        self.define("RELOAD", otl.context([self.bus], [[P]] * len(self.pages), records), see=[P], stop="wall")

    # --- translation
    def move(self, to, source):
        if to == source:
            return []
        if source == "R":
            return [(to, self.copy(["R", "Q"], True, stop="wall"))]
        return [(to, self.copy([source], True))] if AT[source] > AT[to] else [(source, self.send(source, to))]

    def const(self, to, v):
        return [(to, self["BLANK"]), (to, self[f"SET.{v & 255}"])]

    def count16(self, pair, step):
        hi, lo = PAIR[pair]
        return ([(lo, self["INC"]), (hi, self[f"INCZ.{lo}"])] if step > 0 else
                [(hi, self[f"DECZ.{lo}"]), (lo, self["DEC"])])

    def point(self, pair):
        hi, lo = PAIR[pair]
        return self.move("WL", lo) + self.move("WH", hi)

    def load(self, to):
        put = [("F", self["FPOP"])] if to == "FLAGS" else self.move(to, "R")
        return [("WL", self["LOAD"]), *put, ("BUS", self["RELEASE"])]

    def store(self, source=None):
        return (self.move("T", source) if source else []) + [("WL", self["STORE"]), ("T", self["PUT"])]

    def push(self, hi, lo):
        """hi, lo: register names or constants."""
        out = self.point(3)
        for v in (hi, lo):
            out += self.count16("W", -1)
            out += self.const("T", v) if isinstance(v, int) else self.move("T", v)
            out += self.store()
        return out + self.move("SL", "WL") + self.move("SH", "WH")

    def pop(self, hi, lo):
        out = self.point(3) + self.load(lo) + self.count16("W", 1) + self.load(hi) + self.count16("W", 1)
        return out + self.move("SL", "WL") + self.move("SH", "WH")

    def alu(self, op):
        """A op U."""
        name = ("ADD", "ADC", "SUB", "SBB", "ANA", "XRA", "ORA", "SUB")[op]
        out = self.move("T", "A") + [("T", self["T" + name]), ("F", self["FSUB" if op in (2, 3, 7) else "FADD"])]
        return out if op == 7 else out + self.move("A", "T")

    def translate(self, label):
        """Micro-program of one state: [(cell, lookup)]. Also fills the successor maps."""
        go, act = self["GO"], None
        then = isinstance(label, tuple)
        pc = label[1] if then else label
        raw = self.code[pc]
        op, follow = raw[0], pc + len(raw)
        n8 = raw[1] if len(raw) > 1 else 0
        n16 = n8 | raw[2] << 8 if len(raw) == 3 else 0
        s, x, y, z = self.state(label), op >> 6, op >> 3 & 7, op & 7
        self.go[s] = self.state(follow)
        end = [("STATE", go)]
        if x == 1:
            if op == 0x76:
                self.go[s] = self.stops["HALT"]
                act = []
            elif z == 6:
                act = self.point(2) + self.load(REG[y])
            elif y == 6:
                act = self.point(2) + self.store(REG[z])
            else:
                act = self.move(REG[y], REG[z])
        elif x == 2:
            act = (self.point(2) + self.load("U") if z == 6 else self.move("U", REG[z])) + self.alu(y)
        elif x == 0:
            if z == 0:
                act = []
            elif z == 1 and not y & 1:
                hi, lo = PAIR[y >> 1]
                act = self.const(hi, n16 >> 8) + self.const(lo, n16)
            elif z == 1:
                hi, lo = PAIR[y >> 1]
                act = (self.move("T", "L") + self.move("U", lo) + [("T", self["TADD"])] + self.move("L", "T") + [("F", self["FCY"])]
                       + self.move("T", "H") + self.move("U", hi) + [("T", self["TADC"])] + self.move("H", "T") + [("F", self["FCY"])])
            elif z == 2 and y < 4:
                act = self.point(y >> 1) + (self.load("A") if y & 1 else self.store("A"))
            elif z == 2:
                act = self.const("WL", n16) + self.const("WH", n16 >> 8)
                if y == 4:
                    act += self.store("L") + self.count16("W", 1) + self.store("H")
                elif y == 5:
                    act += self.load("L") + self.count16("W", 1) + self.load("H")
                else:
                    act += self.load("A") if y & 1 else self.store("A")
            elif z == 3:
                act = self.count16(y >> 1, -1 if y & 1 else 1)
            elif z in (4, 5):
                one = [("T", self["ADC.0.1" if z == 4 else "ADC.255.0"]), ("F", self["FINC"])]
                if y == 6:
                    act = self.point(2) + self.load("T") + one + self.store()
                else:
                    act = self.move("T", REG[y]) + one + self.move(REG[y], "T")
            elif z == 6:
                act = self.point(2) + self.const("T", n8) + self.store() if y == 6 else self.const(REG[y], n8)
            elif y < 4:
                act = self.move("T", "A") + [("T", self[("RLC", "RRC", "RAL", "RAR")[y]]), ("F", self["FCY"])] + self.move("A", "T")
            elif y == 4:
                act = self.move("T", "A") + [("T", self["DAA"]), ("F", self["FADD"])] + self.move("A", "T")
            else:
                act = [("A", self["CMA"])] if y == 5 else [("F", self["SETCY" if y == 6 else "CMC"])]
        elif then or z in (3, 5) and op in (0xc3, 0xcd) or op in (0xc9, 0xe9) or z == 7:
            if op == 0xc3:
                act, self.go[s] = [], self.state(n16)
            elif op == 0xe9:
                act, end = self.move("T", "L") + self.move("U", "H"), self.indirect(s)
            elif op == 0xc9 or z == 0:
                act, end = self.pop("U", "T"), self.indirect(s)
            else:
                act, self.go[s] = self.push(follow >> 8, follow & 255), self.state(op & 0x38 if z == 7 else n16)
        elif z in (0, 2, 4):
            act, end = [], [("STATE", self[f"IF.{y}"])]
            self.take[s] = self.state(n16) if z == 2 else self.state(("then", pc))
        elif z == 1:
            if op == 0xf9:
                act = self.move("SL", "L") + self.move("SH", "H")
            else:
                act = self.pop("A", "FLAGS") if op == 0xf1 else self.pop(*PAIR[y >> 1])
        elif z == 5:
            act = self.push("A", "F") if op == 0xf5 else self.push(*PAIR[y >> 1])
        elif z == 6:
            act = self.const("U", n8) + self.alu(y)
        elif op == 0xe3:
            act = self.point(3)
            for r in "LH":
                act += self.load("U") + self.store(r) + self.move(r, "U") + (self.count16("W", 1) if r == "L" else [])
        elif op == 0xeb:
            act = [m for a, b in ("HD", "LE") for m in self.move("T", a) + self.move(a, b) + self.move(b, "T")]
        elif op in (0xf3, 0xfb):
            act = []
        elif op in (0xd3, 0xdb):
            act, end = self.port(op == 0xd3, n8, end)
        if act is None:
            raise ValueError(f"cannot translate {raw.hex()} at {pc:#x}")
        return act + end

    def indirect(self, s):
        self.go[s] = self.jump0
        return [("STATE", self["GO"]), ("STATE", self["TARGET"])]

    def port(self, out, port, end):
        names = self.ports["names"]
        name = names.get(port)
        if out and name == "CONSOLE":
            return (self.move("T", "A") + [("T", self["AND.127"])] + self.move("U", "COL")
                    + [("COL", self["COLUMN"]), ("ROW", self["LINE"])],
                    # After PRINT the first glyph is the new screen cell, not STATE.
                    [*end, *(("STATE", self[n]) for n in ("PRINT", "PLACE", "INK", "RETURN"))])
        if out and name in ("TK", "SC", "DL", "DH"):
            return self.move(name, "A"), end
        if out and name == "DISK":
            return (self.move("T", "A") + self.const("ST", 1)
                    + [("DSK", self[n]) for n in ("DMA", "SECTOR", "DMAEND")], [("STATE", self["DSKCHECK"]), *end])
        if out and name == "RELOAD":
            return [("BUS", self["RELOAD"])], end
        if not out and name == "KEYBOARD":
            return [("STATE", self["AWAIT"]), ("A", self["KEY"]), ("BUS", self["EAT"])], end
        if not out and name == "DISK":
            return self.move("A", "ST"), end
        raise ValueError(f"port {port:#x}")

    def steps(self):
        rules, sizes = [], []
        for label in self.labels:
            records = [(AT[c], k) for c, k in self.translate(label)]
            wide = max((i for i, _ in records), default=0)
            rules.append((self.state(label), wide, records))
            sizes.append(4 + 2 * wide + 4 * len(records) + 4)
        tables, chunk, size = [], [], 0
        for rule, n in [*zip(rules, sizes), (None, 1 << 20)]:
            if chunk and size + n > 50000:
                kinds = {s: i + 1 for i, (s, _, _) in enumerate(chunk)}
                blocked = len(chunk) + 1   # an unmapped address matches no rule, so the machine stops
                tables += otl.classes(list(kinds), {**kinds, self.nowhere: blocked},
                                      {kinds[s]: [((0,) * wide, records)] for s, wide, records in chunk})
                chunk, size = [], 0
            if rule:
                chunk.append(rule)
                size += n + 2
        self.define("STEP", tables)
        self.micro_count = Counter(len(r) for _, _, r in rules)
        self.define("GO", otl.single(self.go))
        self.define("TAKE", otl.single(self.take))
        x0, s0, n = self.jumps, self.first_state, len(self.labels)
        for x in range(-(-n // 128)):
            self.define(f"JH.{x}", otl.single({self.jump0: x0 + x}))
        for y in range(128):
            self.define(f"JL.{y}", otl.single({x0 + x: s0 + 128 * x + y for x in range(-(-n // 128)) if 128 * x + y < n}))
        self.define("LOST", otl.single({self.jump0: self.stops["BADPC"]}))
        tu = self.valued("T", "U")
        rules = [((a % 256 + 1, a // 256 + 1), [(0, self[f"JH.{self.number[a] >> 7}"]), (0, self[f"JL.{self.number[a] & 127}"])])
                 for a in self.addresses] + [((), [(0, self["LOST"])])]
        self.define("TARGET", otl.classes([self.jump0], tu, {0: rules}), see=[self.jump0, *tu])
        printed = [*self.digits("CR"), self.back, *(g for o in self.outs for g in self.digits(o))]
        self.tree("RUN", self.run, "STEP", 4, printed)

    # --- the finished font
    def initial_run(self, changes):
        near = {n: self.digit(n, 0) for n in NEAR if n in self.base}
        near.update(STATE=self.state(self.start), BUS=self.bus, DSK=self.dsk, F=self.digit("F", 2), Q=self.blank["Q"])
        near.update({n: self.digit(n, v) for n, v in self.resume.items()})
        out = [*(near[n] for n in NEAR), self.fence, self.fence]
        for p in self.pages:
            out += [self.page, *(self.digit("M", changes.get(a, self.initial.get(a, 0))) for a in p)]
        return [*out, self.wall, self.wall]

    def draw(self, names):
        outlines, bearing = {}, {}
        for c in range(32, 127):
            outlines[names[self.shape + c]], bearing[c] = pixels.cell(chr(c))
            self.advances[self.shape + c], self.bearing[self.shape + c] = CELL, bearing[c]

        def shifted(part, row):
            g = Glyph()
            g.numberOfContours = -1
            piece = GlyphComponent()
            piece.glyphName, piece.x, piece.y, piece.flags = names[part], 0, -LINE * row, 0x4
            g.components = [piece]
            return g
        for r, o in enumerate(self.outs):
            for c in range(33, 127):
                g = self.base[o] + c
                outlines[names[g]] = shifted(self.shape + c, r)
                self.bearing[g] = bearing[c]
            for first, c in ((self.cursor, "_"), (self.failed, "?")):
                outlines[names[first + r]] = shifted(self.shape + ord(c), r)
                self.advances[first + r], self.bearing[first + r] = CELL, bearing[ord(c)]
        return outlines

    def build(self, path, family):
        r0 = self.base["ROW"]
        rows = {r0 + r: 1 + r for r in range(ROWS)}
        for name, first in (("CURSOR", self.cursor), ("ERROR", self.failed)):
            for r in range(ROWS):
                sources = [self.stops["WAIT"]] if name == "CURSOR" else [
                    *self.run, self.jump0, *range(self.jumps, self.jumps + 128),
                    *(g for n, g in self.stops.items() if n not in ("WAIT", "HALT"))]
                self.define(f"{name}.{r}", otl.single({g: first + r for g in sources}))
        good, bad = [self.stops["WAIT"]], [*self.run, self.jump0, *range(self.jumps, self.jumps + 128),
                                           *(g for n, g in self.stops.items() if n not in ("WAIT", "HALT"))]
        finish = [otl.chain_classes(group, {0: [((), (), (1 + r,), [(0, self[f"{name}.{r}"])]) for r in range(ROWS)]}, ahead=rows)
                  for name, group in (("CURSOR", good), ("ERROR", bad))]
        # Padding stays, as zero-width glyphs. Deleting it would leave Firefox with one ligature of
        # thousands of characters, which it handles in quadratic time.
        hidden = [g for g in range(1, self.count) if g not in self.bases and g != self.pad]
        top = [(0, None, [otl.multiple({b: self.initial_run(v)}) for b, v in zip(self.begin, self.variants)]),
               (0, None, [otl.context(self.run, [], [(0, self["STEP" if self.single else "RUN"])])]),
               (0, self.marks(list(rows)), finish),
               (0, None, [otl.multiple({g: [] for g in hidden})])]
        order = [0, *[1] * self.rounds, 2, 3]
        void = self.glyphs("VOID")
        self.bases.add(void)
        cmap = {**{ord(c): void for c in SCRIPTS}, 0xa0: self.key + 32, **{ord(c): b for c, b in zip(COLUMNS.values(), self.begin)}, ord(PAD): self.pad, **{c: self.key + c for c in range(32, 127)}}
        moves = {self.base["CR"] + c: max(-CELL * c, -32768) for c in range(1, 128)}
        moves[self.back] = -CELL
        gpos = otl.layout([(0, None, [otl.adjust(moves)])], [0], ("dist", [0]), extension=9)
        return self.font(path, family, cmap, top, order, self.draw, gpos=gpos, em=EM)

    # --- reading a glyph run back, for tests only
    def find(self, glyphs):
        return next(i for i, g in enumerate(glyphs) if g in self.run or self.kind[g] in self.stops)

    def registers(self, glyphs, at):
        return {n: self.value[glyphs[at + i]] % 256 for n, i in AT.items() if n in self.base and self.kind[glyphs[at + i]] == n}

    def memory(self):
        """(addresses in tape order, function that fetches their glyphs, function that fetches the page marks)."""
        cells, marks, i = [], [], len(NEAR) + 2
        for p in self.pages:
            marks.append(i)
            cells += range(i + 1, i + 1 + len(p))
            i += 1 + len(p)
        return [a for p in self.pages for a in p], itemgetter(*cells), itemgetter(*marks)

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
            elif k == "BACK":
                col -= 1
            elif k in ("CURSOR", "ERROR"):
                grid[v, col] = "\u2588" if k == "CURSOR" else "\u2717"
                col += 1
        rows = 1 + max((r for r, _ in grid), default=-1)
        return "\n".join("".join(grid.get((r, c), " ") for c in range(1 + max((c for q, c in grid if q == r), default=-1))) for r in range(rows))
