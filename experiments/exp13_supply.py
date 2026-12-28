"""How much work will real, unmodified engines do in ONE shaping call?

Exact failure boundaries are predicted from the published charging rules, then checked on
both sides of the boundary, in the stock system library and in two stock browsers.
"""
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
import itertools
import json
import os
import queue
import subprocess
import sys
import threading

from fontTools.feaLib.builder import addOpenTypeFeaturesFromString
from fontTools.fontBuilder import FontBuilder
from fontTools.ttLib.tables._g_l_y_f import Glyph

import paths  # noqa: F401
from boot_fdt import FONT as BOOT, HEADERS
from engine import SMALL, RESULTS, ROOT, Engine, digest, save_json, version

SPAN = SMALL / "Span.ttf"
METER = SMALL / "Meter.ttf"
STEPS = 207245  # every dynamic instruction of exp11, one by one
CHARS = 32760   # MAX_SHAPING_LENGTH in Firefox's gfxFont.cpp
FULL = 524287   # longest text whose 4096-fold still fits a signed 32-bit int


def build(path, cmap, advance, marks, rules):
    fb = FontBuilder(1000, isTTF=True)
    fb.setupGlyphOrder(list(advance))
    fb.setupCharacterMap({ord(c): g for c, g in cmap.items()})
    fb.setupGlyf({g: Glyph() for g in advance})
    fb.setupHorizontalMetrics({g: (a, 0) for g, a in advance.items()})
    fb.setupHorizontalHeader(ascent=800, descent=-200)
    fb.setupNameTable({"familyName": path.stem, "styleName": "Regular"})
    fb.setupOS2(sTypoAscender=800, usWinAscent=800, usWinDescent=200)
    fb.setupPost()
    base = " ".join(g for g in advance if g not in marks and g != ".notdef")
    addOpenTypeFeaturesFromString(fb.font, f"""
languagesystem DFLT dflt; languagesystem latn dflt;
table GDEF {{ GlyphClassDef [{base}], , [{" ".join(marks)}], ; }} GDEF;
{rules}""")
    fb.font["head"].created = fb.font["head"].modified = 3850000000
    fb.font.recalcTimestamp = False
    fb.font.save(path)


def build_fonts():
    # S turns wide only if the engine sees E in the same shaping call, at any distance.
    build(SPAN, {"S": "S", "E": "E", ".": "fill"},
          {".notdef": 0, "S": 500, "hit": 2000, "E": 250, "fill": 0}, ["fill"], """
lookup Hit { sub S by hit; } Hit;
feature calt { lookupflag IgnoreMarks; sub S' lookup Hit E; } calt;""")
    # The loop of exp3, then a commit that also checks for leftover work. HarfBuzz fails the
    # shape when the budget goes below zero, but at exactly zero it silently skips the rest
    # of a rule and carries on, so "the engine did not fail" is not enough.
    build(METER, {"Q": "Q", "a": "A", ".": "dot"},
          {".notdef": 0, "Q": 500, "I": 500, "dot": 500, "A": 0, "done": 2000}, ["A"], """
lookup Burn { lookupflag IgnoreMarks; sub Q dot dot by I; } Burn;
lookup Grow { lookupflag IgnoreMarks; sub I by Q A; } Grow;
lookup Step { lookupflag IgnoreMarks; sub Q' lookup Burn lookup Grow; } Step;
lookup Loop { lookupflag IgnoreMarks; sub Q' lookup Step; } Loop;
lookup Done { sub Q by done; } Done;
lookup Commit { lookupflag IgnoreMarks; ignore sub Q' dot; sub Q' lookup Done; } Commit;
feature calt { lookup Loop; lookup Commit; } calt;""")


def loop_text(n, tail=0):
    """n two-dot steps. `tail` marks lengthen the text without giving it more to do."""
    return "Q" + "." * (2 * n) + "a" * tail


def loop_cost(n, tail, rule):
    """Closed form for the loop, matched 134 times by exp7, plus the commit lookup.

    n*(n+8) is cursor movement and nested calls, which every version charges. Newer
    versions also charge for ignored glyphs and for each pass over the buffer.
    """
    cost = 4 + n * (n + 8) + 1
    if rule == "15.2.0":
        cost += (1 + 2 * n + tail) // 16 + sum(j // 32 for j in range(n)) + (n + tail) // 32
        cost += (1 + n + tail) // 16 + (n + tail) // 32
    return cost


# Budget from the text length. "browser" is HarfBuzz 316e8022, pinned by Chrome 159.0.8154.112,
# and the copy in Firefox 162.0.1. Their charging points are identical.
BUDGET = {"15.2.0": lambda length: min(0x3fffffff, max(524288, 65536 * length)),
          "browser": lambda length: max(65536, 4096 * length)}


def largest(rule, total=None, tail=0):
    """Most steps that fit, for a fixed tail or for a fixed total text length."""
    def fits(n):
        t = total - 1 - 2 * n if total else tail
        return t >= 0 and loop_cost(n, t, rule) <= BUDGET[rule](1 + 2 * n + t)
    lo, hi = 0, 1
    while fits(hi):
        lo, hi = hi, hi * 2
    while hi - lo > 1:
        mid = (lo + hi) // 2
        lo, hi = (mid, hi) if fits(mid) else (lo, mid)
    return lo


def stock(case):
    n, tail = case
    with Engine(METER) as font:
        r = font.shape(loop_text(n, tail))
    good = r.ok and r.names == ("done", *["A"] * (n + tail))
    return dict(steps=n, tail=tail, characters=1 + 2 * n + tail, ok=good)


def library():
    cases = []
    for tail in (0, 100000):
        top = largest("15.2.0", tail=tail)
        cases += [(top, tail), (top + 1, tail)]
    with ProcessPoolExecutor(2) as pool:
        rows = list(pool.map(stock, cases))
    for row in rows:
        print("system library", version, row, flush=True)
    assert [r["ok"] for r in rows] == [True, False] * 2
    return dict(version=version, ceiling=0x3fffffff, rows=rows)


def clock(ticks, chars, spare=0):
    """Exactly `chars` homogeneous clock characters worth `ticks` steps, or up to `spare` more."""
    for extra in range(spare + 1):
        save = ticks + extra - chars
        for eights in range(save % 6, chars + 1, 6):
            sevens = (save - 7 * eights) // 6
            if sevens < 0:
                break
            if eights + sevens <= chars:
                text = "_" * eights + "-" * sevens + "." * (chars - eights - sevens)
                assert sum({"_": 8, "-": 7, ".": 1}[c] for c in text) == ticks + extra and len(text) == chars
                return text
    raise ValueError((ticks, chars))


def boot_text(ticks, length, bulk):
    return ("!" if bulk else "@") + "7" + clock(ticks, length - 83, 6 if bulk else 0) + ":" + HEADERS[0].hex().upper()


class Browser:
    """A long-lived driver process. Requests are independent and may overlap."""
    def __init__(self, name):
        self.name = name
        env = dict(os.environ)
        env.setdefault("PLAYWRIGHT_BROWSERS_PATH", str(ROOT / ".cache/pw"))
        self.proc = subprocess.Popen(["node", "tests/limits.mjs", name], cwd=ROOT, text=True, env=env,
                                     stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        self.version = json.loads(self.proc.stdout.readline())["version"]
        self.ids, self.lock, self.waiting = itertools.count(), threading.Lock(), {}
        threading.Thread(target=self.listen, daemon=True).start()

    def listen(self):
        for line in self.proc.stdout:
            row = json.loads(line)
            self.waiting.pop(row["id"]).put(row)

    def width(self, font, text, shot=None, timeout=60):
        with self.lock:
            key, box = next(self.ids), queue.Queue()
            self.waiting[key] = box
            self.proc.stdin.write(json.dumps(dict(id=key, font=font.name, text=text, shot=shot,
                                                  timeout=1000 * timeout)) + "\n")
            self.proc.stdin.flush()
        row = box.get(timeout=timeout + 15)
        if "error" in row or row["fonts"] != ["loaded"]:
            raise RuntimeError((self.name, row))
        return round(row["width"], 1), row["seconds"]

    def close(self):
        self.proc.stdin.close()
        try:
            self.proc.wait(20)
        except subprocess.TimeoutExpired:
            self.proc.terminate()  # lets the driver close its own browser


def boundary(pool, works, bad, good):
    """Smallest working length. Two probes at a time, each an independent page."""
    assert not works(bad) and works(good)
    while good - bad > 1:
        step = max(1, (good - bad) // 3)
        probes = sorted({bad + step, min(good - 1, bad + 2 * step)})
        for at, ok in zip(probes, list(pool.map(works, probes))):
            if ok:
                good = at
                break
            bad = at
    return good


def browser(name):
    b = Browser(name)
    try:
        return measure(b, name)
    finally:
        b.close()


def measure(b, name):
    out = dict(version=b.version)

    def note(key, value):
        out[key] = value
        print(name, key, json.dumps(value), flush=True)

    def loop(n, total=None, timeout=120):
        tail = total - 1 - 2 * n if total else 0
        px, sec = b.width(METER, loop_text(n, tail), timeout=timeout)
        return dict(steps=n, characters=1 + 2 * n + tail, ok=px == 64, width=px, seconds=sec)

    def span(length):
        px, _ = b.width(SPAN, "S" + "." * (length - 2) + "E", timeout=120)
        assert px in (72, 24), (length, px)
        return dict(characters=length, joined=px == 72)

    def boot(ticks, length, bulk, shot=None):
        px, _ = b.width(BOOT, boot_text(ticks, length, bulk), shot, timeout=120)
        return px == 240

    with ThreadPoolExecutor(2) as pool, ThreadPoolExecutor(2) as slow:
        big = []
        if name == "chrome":  # the largest budget this browser can express
            top = largest("browser", total=FULL)
            big = [slow.submit(loop, n, FULL, 600) for n in (top, top + 1)]
        top = largest("browser")
        note("loop", list(pool.map(loop, [top - 1, top, top + 1])))
        assert [r["ok"] for r in out["loop"]] == [True, True, False], out["loop"]
        sizes = [1000, CHARS, CHARS + 1, 100000, FULL]
        if name == "chrome":
            sizes += [524296, 800000, 1048575, 1048576]
        note("span", list(pool.map(span, sizes)))
        need = boundary(pool, lambda n: boot(STEPS, n, False), 25993, 29692)
        note("exp11_every_instruction", dict(steps=STEPS, characters=need, operations=[4096 * (need - 1), 4096 * need]))
        few = boundary(pool, lambda n: boot(252, n, True), 118, 335)
        note("exp11_bss_as_range", dict(steps=252, characters=few, operations=[4096 * (few - 1), 4096 * few]))
        shot = f"{name}-boundary.png"
        assert boot(STEPS, need, False, shot)
        out["screen"] = screen(shot)
        if big:
            note("largest_budget", [j.result() for j in big])
            assert [r["ok"] for r in out["largest_budget"]] == [True, False], out["largest_budget"]
    return out


def screen(shot):
    sys.path.insert(0, str(ROOT / "tests"))
    from verify_pixels import read
    got = read(ROOT / ".cache/limits" / shot, 12, 32)
    assert got == "FDT 00009A61", got
    return got


def main():
    build_fonts()
    with ThreadPoolExecutor() as pool:
        lib = pool.submit(library)
        jobs = {n: pool.submit(browser, n) for n in ("chrome", "firefox")}
        browsers = {n: j.result() for n, j in jobs.items()}
        save_json(RESULTS / "exp13_supply.json", dict(
            fonts={f.name: digest(f) for f in (METER, SPAN, BOOT)}, library=lib.result(), browsers=browsers))


if __name__ == "__main__":
    main()
