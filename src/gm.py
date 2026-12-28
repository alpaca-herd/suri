"""A byte-cell computer built from ordinary OpenType glyph substitutions.

The glyph run is [screen output][STATE][registers][BUS and latches][memory pages][typed keys].
One glyph is one byte. Which register a byte belongs to is part of its glyph id, so a rule
can find it at any distance by ignoring every other mark. In shipping browsers ignoring
glyphs is free. Only moving the cursor and nesting lookups count against the work budget.

STATE names the next guest instruction. The STEP lookup holds one rule per instruction: the
list of small, shared lookups that carry it out. A tree of nested lookups repeats STEP until
STATE stops being runnable. Nothing outside the shaper takes part.
"""
from ctypes import CDLL, CFUNCTYPE, byref, c_char_p, c_int, c_uint, c_void_p, create_string_buffer, string_at

from fontTools.fontBuilder import FontBuilder
from fontTools.ttLib import newTable
from fontTools.ttLib.tables._g_l_y_f import Glyph

import engine
import otl

WIDTH = 256


# One start character per screen width, in columns. They belong to no script and are drawn as nothing.
COLUMNS = {80: "\u00a7", 32: "\u00a1", 40: "\u00a2", 48: "\u00a3", 56: "\u00a4", 64: "\u00a5", 72: "\u00a6", 96: "\u00b0", 112: "\u00b1"}


class Machine:
    credits = {}                    # copyright, licenseDescription, ... for the name table
    """Glyph ids, cells and shared micro-operations. Guest specifics live in subclasses."""

    def __init__(self, tops):
        self.count = 1  # glyph 0 is .notdef
        self.kind, self.value, self.base, self.blank = {}, {}, {}, {}
        self.tops, self.tables, self.index, self.sets, self.set_index = tops, [], {}, [], {}
        self.bases, self.advances, self.bearing = set(), {}, {}
        # Speed, not meaning, depends on two things. HarfBuzz fetches two visible glyphs before
        # it tries the rules of a larger set. A search that finds fewer runs to the end of the
        # text, so a pair of fences follows the registers and a pair of walls the memory.
        # And it skips base glyphs faster than marks, so memory cells at rest are bases.
        self.fence, self.wall = self.glyphs("FENCE"), self.glyphs("WALL")
        self.resting = {self.glyphs("PAD")}
        self.pad = min(self.resting)

    # --- glyphs
    def glyphs(self, name, n=1):
        first = self.count
        self.count += n
        if self.count > 0xffff:
            raise OverflowError("out of glyph ids")
        for i in range(n):
            self.kind[first + i], self.value[first + i] = name, i
        return first

    def cell_types(self, names, sizes=None):
        """256 consecutive glyphs per type, and one consecutive block of blanks."""
        sizes = sizes or {}
        for n in names:
            self.base[n] = self.glyphs(n, sizes.get(n, WIDTH))
        first = self.glyphs("blank", len(names))
        for i, n in enumerate(names):
            self.blank[n] = first + i
        self.types = list(names)
        self.sizes = {n: sizes.get(n, WIDTH) for n in names}

    def digits(self, name):
        return range(self.base[name], self.base[name] + self.sizes[name])

    def digit(self, name, v):
        return self.base[name] + v

    def valued(self, *names, offset=1):
        """Class map: the byte value plus offset. Flag variants of a value count as that value."""
        return {g: (g - self.base[n]) % WIDTH + offset for n in names for g in self.digits(n)}

    # --- lookups
    def marks(self, glyphs):
        key = tuple(map(tuple, otl.ranges(glyphs)))
        if key not in self.set_index:
            self.set_index[key] = len(self.sets)
            self.sets.append([g for a, b in key for g in range(a, b + 1)])
        return self.set_index[key]

    def declare(self, name):
        """Reserve an index, so that lookups can refer to each other in any order."""
        if name not in self.index:
            self.index[name] = self.tops + len(self.tables)
            self.tables.append(None)
        return self.index[name]

    def define(self, name, *subtables, see=None, stop="fence"):
        """see: the glyphs that stay visible to this lookup. None means every glyph.
        stop: which boundary glyph ends a search: "fence", "wall" or None."""
        i = self.declare(name) - self.tops
        if self.tables[i] is not None:
            raise ValueError("defined twice: " + name)
        flat = [s for sub in subtables for s in (sub if isinstance(sub, list) else [sub])]
        if see is not None and stop:
            see = [*see, self.fence if stop == "fence" else self.wall]
        self.tables[i] = (0 if see is None else 2, None if see is None else self.marks(see), flat)
        return self.index[name]

    def __getitem__(self, name):
        return self.declare(name)

    def basics(self, cells):
        """BLANK empties a cell of any type, SET.v fills an empty one."""
        self.cells = cells
        self.any_cell = [g for t in self.types for g in [*self.digits(t), self.blank[t]]]
        self.define("BLANK", otl.single({g: self.blank[t] for t in self.types for g in self.digits(t)}))
        for v in range(WIDTH):
            self.define(f"SET.{v}", otl.single({self.blank[t]: self.base[t] + v for t in self.types
                                                if v < min(self.sizes[t], WIDTH)}))
        wrap = [t for t in cells if self.sizes[t] == WIDTH]
        self.define("INC", otl.single({self.base[t] + v: self.base[t] + (v + 1) % 256 for t in wrap for v in range(256)}))
        self.define("DEC", otl.single({self.base[t] + v: self.base[t] + (v - 1) % 256 for t in wrap for v in range(256)}))

    def put(self, v):
        """Records that store constant v at sequence index 0."""
        return [(0, self["BLANK"]), (0, self[f"SET.{v}"])]

    def copy(self, source, ahead, first=None, name=None, func=None, values=range(256), stop="fence"):
        """A lookup: this cell := func(nearest visible cell of type `source`)."""
        tag = name or f"COPY.{'>' if ahead else '<'}{'+'.join(source)}"
        if tag in self.index and self.tables[self.index[tag] - self.tops] is not None:
            return self.index[tag]
        func = func or (lambda v: v)
        see = [g for s in source for g in self.digits(s)]
        rules = [((), (), (v + 1,), self.put(func(v))) if ahead else ((v + 1,), (), (), self.put(func(v)))
                 for v in values]
        side = {"ahead" if ahead else "back": self.valued(*source)}
        return self.define(tag, otl.chain_classes(first or self.any_cell, {0: rules}, **side), see=see, stop=stop)

    def send(self, source, to):
        """A lookup at `source`, to the left of `to`: copy the value there.

        The rule set is chosen by the value itself. Looking back from `to` instead would
        repeat the search for each of 256 rules."""
        tag = f"SEND.{source}>{to}"
        if tag in self.index and self.tables[self.index[tag] - self.tops] is not None:
            return self.index[tag]
        return self.define(tag, otl.classes(self.digits(source), self.valued(source), {
            v + 1: [((0,), [(1, k) for _, k in self.put(v)])] for v in range(256)}),
            see=[*self.digits(to), self.blank[to]])

    def tree(self, name, run, body, levels, printed=(), fan=60):
        """Nested repetition: fan**levels calls of `body` while the first glyph is runnable.

        Printing inserts a glyph where STATE was. The remaining calls then start from that
        glyph and find STATE behind it. HarfBuzz follows at most 64 positions per rule, so a
        top-level repeat ends after some 60 characters and the next one goes on."""
        inner = body
        for k in range(1, levels + 1):
            tag = name if k == levels else f"{name}.{k}"
            subs = [otl.context(run, [], [(0, self[inner])] * fan)]
            if printed:
                subs.append(otl.context(printed, [run], [(1, self[inner])] * fan))
            self.define(tag, *subs, see=run)
            inner = tag
        return self.index[name]

    # --- font file
    def gdef(self):
        return otl.gdef({g: 1 if g in self.bases or g in self.resting else 3 for g in range(1, self.count)}, self.sets)

    def font(self, path, family, cmap, top, order, draw, gpos=None, feature="calt", em=1024):
        """top: subtables of the lookups applied in turn. order: which of them each index uses."""
        missing = [n for n, i in self.index.items() if self.tables[i - self.tops] is None]
        if missing:
            raise ValueError(f"undefined lookups: {missing[:8]}")
        assert len(order) == self.tops
        lookups = [*top, *self.tables]
        full = [*order, *range(len(top), len(lookups))]
        names = [".notdef", *(f"g{i}" for i in range(1, self.count))]
        fb = FontBuilder(em, isTTF=True)
        fb.setupGlyphOrder(names)
        fb.setupCharacterMap({c: names[g] for c, g in cmap.items()})
        outlines = draw(names)
        fb.setupGlyf({n: outlines.get(n) or Glyph() for n in names})
        fb.setupHorizontalMetrics({n: (self.advances.get(i, 0), self.bearing.get(i, 0)) for i, n in enumerate(names)})
        up, down = em * 4 // 5, em // 5
        fb.setupHorizontalHeader(ascent=up, descent=-down)
        fb.setupNameTable({"familyName": family, "styleName": "Regular", **self.credits})
        fb.setupOS2(sTypoAscender=up, sTypoDescender=-down, sTypoLineGap=0, usWinAscent=up, usWinDescent=down)
        fb.setupPost(keepGlyphNames=False)
        head = fb.font["head"]
        head.created = head.modified = 3850000000
        fb.font.recalcTimestamp = False
        for tag, data in (("GDEF", self.gdef()),
                          ("GSUB", otl.layout(lookups, full, (feature, list(range(self.tops))))),
                          ("GPOS", gpos)):
            if data:
                table = newTable(tag)
                table.data = data
                table.compile = lambda _, d=data: d
                fb.font[tag] = table
        fb.font.save(path)
        return dict(glyphs=self.count, lookups=len(lookups), indices=len(full), sets=len(self.sets))


helper = engine.ROOT / ".cache/ids.so"            # built by tests/setup.sh. It is only faster
pick = CDLL(helper).ids if helper.exists() else None
if pick:
    pick.argtypes, pick.restype = [c_void_p, c_uint, c_void_p], None
MESSAGE = CFUNCTYPE(c_int, c_void_p, c_void_p, c_char_p, c_void_p)
set_message = engine.bind("buffer_set_message_func", None, c_void_p, MESSAGE, c_void_p, c_void_p)


class Shaper:
    """The packaged HarfBuzz through its public API. Watching is read-only."""

    def __init__(self, path):
        blob = engine.blob_new(bytes(path))
        face = engine.face_new(blob, 0)
        self.font = engine.font_new(face)
        engine.font_ot(self.font)
        engine.face_free(face)
        engine.blob_free(blob)

    def close(self):
        engine.font_free(self.font)

    @staticmethod
    def raw(buf):
        """The glyph ids as 32-bit words. hb_glyph_info_t is five such words, the glyph id first."""
        n = c_uint()
        info = engine.infos(buf, byref(n))
        if not n.value:
            return b""
        if pick:
            out = create_string_buffer(4 * n.value)
            pick(info, n.value, out)
            return out.raw
        return memoryview(string_at(info, 20 * n.value)).cast("I")[::5].tobytes()

    @classmethod
    def ids(cls, buf):
        return memoryview(cls.raw(buf)).cast("I").tolist()

    def shape(self, text, watch=None, feature=b"calt", on=True, lazy=False):
        """Shape once. If given, watch(index, glyph ids) runs before each top-level lookup. If it returns False, it has seen
        enough, and the engine skips that lookup and all others.
        lazy: it gets a function that fetches the ids as bytes instead."""
        buf = engine.buffer_new()
        failure, enough = [], False

        def message(b, f, text, data):
            nonlocal enough
            if text.startswith(b"start lookup "):
                try:
                    enough = enough or watch(int(text.split()[2]), (lambda: self.raw(b)) if lazy else self.ids(b)) is False
                except Exception as e:  # must not cross the C frames
                    failure.append(e)
                    enough = True
                return not enough
            return 1
        callback = MESSAGE(message)
        try:
            raw = text.encode()
            engine.add_utf8(buf, raw, len(raw), 0, len(raw))
            engine.guess(buf)
            if watch:
                set_message(buf, callback, None, None)
            feat = engine.Feature(int.from_bytes(feature, "big"), int(on), 0, 0xffffffff)
            ok = bool(engine.shape_full(self.font, buf, byref(feat), 1, engine.shapers))
            ok = ok and bool(engine.success(buf))
            if failure:
                raise failure[0]
            n = c_uint()
            glyphs = self.ids(buf)
            pos = engine.positions(buf, byref(n))
            return ok, glyphs, sum(pos[i].advance for i in range(n.value))
        finally:
            engine.buffer_free(buf)
