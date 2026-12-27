"""Direct OpenType layout table writer for large generated rule sets.

Every subtable is written behind an extension record with a 32-bit offset, identical
subtables are stored once, and several lookup indices may share one lookup table. The
result is plain OpenType 1.x: no private table, no private format.
"""
from collections import defaultdict
from struct import pack


def u16(values):
    values = list(values)
    return pack(f">{len(values)}H", *values)


def ranges(glyphs):
    """Sorted, merged [first, last] runs."""
    if isinstance(glyphs, range) and glyphs.step == 1 and glyphs:
        return [[glyphs[0], glyphs[-1]]]
    out = []
    for g in sorted(set(glyphs)):
        if out and out[-1][1] == g - 1:
            out[-1][1] = g
        else:
            out.append([g, g])
    return out


def coverage(glyphs):
    if isinstance(glyphs, range) and glyphs.step == 1 and len(glyphs) > 3:
        return u16([2, 1, glyphs[0], glyphs[-1], 0])
    glyphs = sorted(set(glyphs))
    runs = ranges(glyphs)
    if 3 * len(runs) < len(glyphs):
        body, at = [], 0
        for a, b in runs:
            body += [a, b, at]
            at += b - a + 1
        return u16([2, len(runs), *body])
    return u16([1, len(glyphs), *glyphs])


def classdef(classes):
    """classes: glyph -> class. Class 0 is implicit."""
    items = sorted((g, c) for g, c in classes.items() if c)
    runs = []
    for g, c in items:
        if runs and runs[-1][1] == g - 1 and runs[-1][2] == c:
            runs[-1][1] = g
        else:
            runs.append([g, g, c])
    if not items:
        return u16([2, 0])
    span = items[-1][0] - items[0][0] + 1
    if span < 3 * len(runs):
        array = [0] * span
        for g, c in items:
            array[g - items[0][0]] = c
        return u16([1, items[0][0], span, *array])
    return u16([2, len(runs), *(x for r in runs for x in r)])


class Block:
    """A structure with 16-bit offsets to children, which are appended and shared."""
    def __init__(self):
        self.head, self.fixes = [], []

    def add(self, *words):
        self.head += words
        return self

    def ref(self, child):
        self.fixes.append((len(self.head), child))
        self.head.append(0)
        return self

    def data(self):
        out, seen = bytearray(2 * len(self.head)), {}
        for at, child in self.fixes:
            if child is None:
                continue
            raw = child.data() if isinstance(child, Block) else child
            if raw not in seen:
                seen[raw] = len(out)
                out += raw
            if seen[raw] > 0xffff:
                raise OverflowError("offset beyond 64 KB")
            self.head[at] = seen[raw]
        out[:2 * len(self.head)] = u16(self.head)
        return bytes(out)


# Each function returns (lookup type, bytes).

def single(mapping):
    keys = sorted(mapping)
    deltas = {(mapping[k] - k) & 0xffff for k in keys}
    if len(deltas) == 1:
        return 1, Block().add(1).ref(coverage(keys)).add(deltas.pop()).data()
    b = Block().add(2).ref(coverage(keys)).add(len(keys), *(mapping[k] for k in keys))
    return 1, b.data()


def single_to(glyphs, target):
    """Many glyphs to one."""
    glyphs = sorted(glyphs)
    return 1, Block().add(2).ref(coverage(glyphs)).add(len(glyphs), *[target] * len(glyphs)).data()


def multiple(mapping):
    keys = sorted(mapping)
    b = Block().add(1).ref(coverage(keys)).add(len(keys))
    for k in keys:
        b.ref(u16([len(mapping[k]), *mapping[k]]))
    return 2, b.data()


def ligature(glyphs, target):
    """One ligature."""
    return 4, Block().add(1).ref(coverage(glyphs[:1])).add(1).ref(Block().add(1).ref(u16([target, len(glyphs), *glyphs[1:]]))).data()


def context(first, inputs, records):
    """Coverage-based context. inputs: glyph sets of the 2nd, 3rd... glyph."""
    b = Block().add(3, 1 + len(inputs), len(records)).ref(coverage(first))
    for s in inputs:
        b.ref(coverage(s))
    return 5, b.add(*(x for r in records for x in r)).data()


def classes(first, classmap, rules, most=1 << 16):
    """Class-based context. rules: {class of first glyph: [(classes..., records)]}.

    Rules are tried in order. Returns one or more subtables, each below the offset limit,
    split between rule sets, or inside a set, whichever is needed.
    """
    by_class = defaultdict(list)
    for g in first:
        by_class[classmap.get(g, 0)].append(g)
    cd = classdef(classmap)
    out, batch, size = [], {}, len(cd)

    def flush():
        nonlocal batch, size
        if batch:
            top = max(batch)
            b = Block().add(2).ref(coverage([g for c in batch for g in by_class[c]])).ref(cd).add(top + 1)
            for c in range(top + 1):
                if c in batch:
                    s = Block().add(len(batch[c]))
                    for r in batch[c]:
                        s.ref(r)
                    b.ref(s)
                else:
                    b.ref(None)
            out.append((5, b.data()))
        batch, size = {}, len(cd)

    for c in sorted(rules):
        for seq, records in rules[c]:
            raw = u16([1 + len(seq), len(records), *seq, *(x for r in records for x in r)])
            need = len(raw) + 8 + (2 * (c + 1) if not batch else 0)
            if size + need > min(most, 60000):
                flush()
            batch.setdefault(c, []).append(raw)
            size += need
    flush()
    return out


def chain(first, back=(), inputs=(), ahead=(), records=()):
    """Coverage-based chaining context. `back` is listed nearest glyph first."""
    b = Block().add(3, len(back))
    for s in back:
        b.ref(coverage(s))
    b.add(1 + len(inputs)).ref(coverage(first))
    for s in inputs:
        b.ref(coverage(s))
    b.add(len(ahead))
    for s in ahead:
        b.ref(coverage(s))
    return 6, b.add(len(records), *(x for r in records for x in r)).data()


def chain_classes(first, rules, back=None, ahead=None, inputs=None):
    """Class-based chaining context with one rule set per class of the first glyph.

    rules: {class: [(back classes, input classes, ahead classes, records)]}.
    """
    inputs = inputs or {}
    top = max(rules)
    b = Block().add(2).ref(coverage(first)).ref(classdef(back or {})).ref(classdef(inputs)).ref(classdef(ahead or {})).add(top + 1)
    for c in range(top + 1):
        if c not in rules:
            b.ref(None)
            continue
        s = Block().add(len(rules[c]))
        for bk, inp, ah, records in rules[c]:
            s.ref(u16([len(bk), *bk, 1 + len(inp), *inp, len(ah), *ah, len(records), *(x for r in records for x in r)]))
        b.ref(s)
    return 6, b.data()


def adjust(advances):
    """GPOS single adjustment: glyph -> signed horizontal advance change."""
    keys = sorted(advances)
    return 1, Block().add(2).ref(coverage(keys)).add(4, len(keys), *(advances[k] & 0xffff for k in keys)).data()


def layout(lookups, order, feature, extension=7):
    """Assemble GSUB or GPOS.

    lookups: [(flag, mark set or None, [(type, bytes)])], in reference order.
    order: for each lookup INDEX, the position in `lookups` it uses.
    feature: (tag, [lookup indices]).
    """
    tag, active = feature
    pool, at, area = {}, 0, []
    for _, _, subs in lookups:
        for _, raw in subs:
            if raw not in pool:
                pool[raw] = at
                area.append(raw)
                at += len(raw) + len(raw) % 2
    head = 2 + 2 * len(order)
    tables, starts = bytearray(), []
    for flag, marks, subs in lookups:
        starts.append(head + len(tables))
        tables += bytes(6 + 2 * len(subs) + (2 if marks is not None else 0))
    if starts and starts[-1] > 0xffff:
        raise OverflowError(f"lookup list too large: {starts[-1]}")
    ext_at = head + len(tables)
    ext_count = sum(len(s) for _, _, s in lookups)
    data_at = ext_at + 8 * ext_count
    data_at += -data_at % 4
    ext, n = bytearray(), 0
    for i, (flag, marks, subs) in enumerate(lookups):
        if len({kind for kind, _ in subs}) != 1:
            raise ValueError(f"lookup {i} needs subtables of one type")   # engines reject the whole table
        words = [extension, flag | (0x10 if marks is not None else 0), len(subs)]
        for kind, raw in subs:
            here = ext_at + 8 * n
            words.append(here - starts[i])
            ext += pack(">HHI", 1, kind, data_at + pool[raw] - here)
            n += 1
        if marks is not None:
            words.append(marks)
        if max(words) > 0xffff:
            raise OverflowError("extension record out of reach")
        tables[starts[i] - head:starts[i] - head + 2 * len(words)] = u16(words)
    listing = u16([len(order), *(starts[k] for k in order)]) + bytes(tables) + bytes(ext)
    listing += bytes(data_at - len(listing))
    listing += b"".join(r + b"\0" * (len(r) % 2) for r in area)
    # One feature, enabled for the default script and for Latin.
    langsys = u16([0, 0xffff, 1, 0])
    script = u16([4, 0]) + langsys
    scripts = u16([2]) + b"DFLT" + u16([14]) + b"latn" + u16([14]) + script
    features = u16([1]) + tag.encode() + u16([8]) + u16([0, len(active), *active])
    a = 10
    b = a + len(scripts)
    c = b + len(features)
    if c > 0xffff:
        raise OverflowError("feature list too large")
    return pack(">HHHHH", 1, 0, a, b, c) + scripts + features + listing


def gdef(glyph_classes, mark_sets, attachment=None):
    """GDEF 1.2 with glyph classes, mark filtering sets and optional mark attachment classes."""
    cd = classdef(glyph_classes)
    sets = [coverage(s) for s in mark_sets]
    if attachment:
        at, cd = 14 + len(cd), cd + classdef(attachment)
    head = pack(">HHHHHHH", 1, 2, 14, 0, 0, at if attachment else 0, 14 + len(cd))
    at, offsets, body = 4 + 4 * len(sets), [], b""
    for s in sets:
        offsets.append(at + len(body))
        body += s
    return head + cd + pack(f">HH{len(sets)}I", 1, len(sets), *offsets) + body
