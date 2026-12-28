"""Check CPM.ttf against the reference CPU, instruction by instruction.

A second build of the font runs one instruction per top-level lookup, with the same rules.
While the packaged HarfBuzz shapes one line of text, a read-only callback looks at the glyph
run between lookups. All registers, all mapped memory and the program counter must equal the
state of the independent 8080 after the same number of instructions.

Sessions are cut into windows that start from a reference state and must end in the next
one, so they can run side by side and still cover every instruction. The shipped build is
then run from a cold start to the prompt, and its screen is compared.
"""
from concurrent.futures import ProcessPoolExecutor
from hashlib import sha256
from operator import itemgetter
import os
import sys
import time

import paths  # noqa: F401
import cpm
from cost import characters, measure
from cpm_font import FONT, SURVEY, layout, machine, text_for
from engine import RESULTS, ROOT, digest, save_json, version
from gm import COLUMNS, Shaper
from gm8080 import Font8080

SPAN = 8000
WORKERS = min(6, os.cpu_count() or 1)


def expected_screen(raw):
    """The same terminal rules as the font: CR, LF and backspace move, the rest prints."""
    grid, row, col = {}, 0, 0
    for c in raw:
        c &= 127
        if c == 13:
            col = 0
        elif c == 10:
            row += 1
        elif c == 8:
            col -= 1
        elif 32 <= c < 127:
            grid[row, col] = chr(c)
            col += 1
    grid[row, col] = "\u2588"
    rows = 1 + max(r for r, _ in grid)
    return "\n".join("".join(grid.get((r, c), " ") for c in range(1 + max((c for q, c in grid if q == r), default=-1)))
                     for r in range(rows))


def cursor(raw):
    lines = expected_screen(raw).split("\n")
    return len(lines) - 1, lines[-1].index("\u2588")


def guest(keys):
    return keys.replace("!", "\r").encode()


class Follower:
    """Runs the reference CPU in lockstep with the single-step build of the glyph machine."""
    def __init__(self, font, cpu):
        self.font, self.cpu = font, cpu
        self.checked, self.last, self.log, self.stopped = 0, None, [], None
        self.addresses, self.cells, self.marks = font.memory()
        self.fetch, self.zero = itemgetter(*self.addresses), font.digit("M", 0)

    def __call__(self, index, glyphs):
        f, cpu = self.font, self.cpu
        if not 1 <= index <= f.rounds + 1 or self.stopped:
            return
        at = f.find(glyphs)
        if glyphs[at] not in f.run:
            self.stopped = f.kind[glyphs[at]]
            return
        label = f.labels[glyphs[at] - f.first_state]
        if isinstance(label, tuple):   # second half of a conditional call or return
            self.last = label
            return
        if self.last is not None:
            cpu.step()
        self.log.append(label)
        if label != cpu.pc:
            raise AssertionError(f"instruction {self.checked}: glyphs at {label:#06x}, CPU at {cpu.pc:#06x}, "
                                 f"path {[hex(x) for x in self.log[-6:]]}")
        self.last = label
        reg, tape, zero = f.registers(glyphs, at), glyphs[at:], self.zero
        want = dict(zip("BCDEHL", cpu.r[:6]), A=cpu.r[7], F=cpu.f, SH=cpu.sp >> 8, SL=cpu.sp & 255)
        bad = {k: (hex(reg[k]), hex(v)) for k, v in want.items() if reg[k] != v}
        got, mem = [g - zero for g in self.cells(tape)], list(self.fetch(cpu.m))
        if got != mem:   # also catches a cell that is not an ordinary memory glyph
            bad.update({hex(a): (hex(x), hex(y)) for a, x, y in zip(self.addresses, got, mem) if x != y})
        if bad or set(self.marks(tape)) != {f.page}:
            raise AssertionError(f"instruction {self.checked} before {cpu.pc:#06x}, after "
                                 f"{hex(self.log[-2]) if self.log[1:] else None}: glyphs, CPU = {bad}")
        self.checked += 1


def rounds_for(keys, skip, span):
    """Glyph rounds that cover `span` instructions: taken conditional calls and returns use two."""
    cpu = cpm.machine(guest(keys))
    rounds = 0
    try:
        for i in range(skip + span):
            op = cpu.m[cpu.pc]
            two = op >= 0xc0 and op & 7 in (0, 4) and cpu.condition(op >> 3 & 7)
            cpu.step()
            if i >= skip:
                rounds += 1 + two
    except cpm.Wait:
        return rounds + 1, i - skip, True   # one more round to reach the stop
    return rounds, span, False


def window(job):
    """Follow `SPAN` instructions of a session, starting `skip` instructions in."""
    keys, skip = job
    cpu = cpm.machine(guest(keys))
    for _ in range(skip):
        cpu.step()
    ports, parts = cpu.ports, layout()
    if skip:
        row, col = cursor(ports.screen)
        resume = dict(zip("BCDEHL", cpu.r[:6]), A=cpu.r[7], F=cpu.f, SH=cpu.sp >> 8, SL=cpu.sp & 255, ROW=row, COL=col,
                      ST=ports.status, TK=ports.latch[cpm.TRACK], SC=ports.latch[cpm.SECT],
                      DL=ports.latch[cpm.DMA_LO], DH=ports.latch[cpm.DMA_HI])
        parts.update(start=cpu.pc, resume=resume, initial={a: cpu.m[a] for a in parts["initial"]})
    rounds, count, last = rounds_for(keys, skip, SPAN)
    font = Font8080(**parts, rounds=rounds, single=True)
    path = ROOT / f".cache/single-{os.getpid()}.ttf"
    font.build(path, "CPM single step")
    follow, shaper = Follower(font, cpu), Shaper(path)
    try:
        ok, _, _ = shaper.shape(text_for(keys[ports.at:], 60), watch=follow)
    finally:
        shaper.close()
        path.unlink()
    # The state before each instruction, and the one after the last.
    assert ok and follow.checked == count + 1, (job, ok, follow.checked, count)
    if last:
        assert follow.stopped == "WAIT", (job, follow.stopped)
        try:
            follow.cpu.step()
            raise AssertionError((job, "the font waits for a key, the reference does not"))
        except cpm.Wait:
            pass
    return keys, count, set(follow.log)


def session(keys, padding=3000, columns=80):
    """The shipped build, start to finish. Compare what is on the screen."""
    font, cpu = machine(), cpm.machine(guest(keys), columns=columns)
    why = cpm.run(cpu)
    shaper = Shaper(FONT)
    start = time.time()
    try:
        ok, glyphs, _ = shaper.shape(text_for(keys, padding, columns))
    finally:
        shaper.close()
    shown, want = font.screen(glyphs), expected_screen(cpu.ports.screen)
    assert max(map(len, want.split("\n"))) <= columns + 1        # the cursor may stand behind the last column
    # The last IN found no key, so it does not count as executed.
    return dict(keys=keys, ok=ok, instructions=cpu.steps - 1, reference=why, same=shown == want, screen=shown, want=want,
                seconds=round(time.time() - start, 2))


# These also shaped the memory layout. An editable element handles backspace itself, so control
# characters never reach the font.
SURVEYED = [k.decode().replace("\r", "!") for k in SURVEY if b"\x08" not in k]
UNSEEN = ["", "TYPE RIGHTS.TXT!", "dir *.txt!type how.txt!", "DIR ????????.T*!", "ERA *.*!N!", "REN A.TXT=README.TXT!",
          "USER 16!", "A:!DIR HOW.*!", "THIS LINE IS NOT A COMMAND BUT IT IS QUITE LONG, 0123456789 0123456789 0123456789!",
          "DIR!TYPE README.TXT!USER 1!DIR!USER 0!TYPE HOW.TXT!"]


# Screens of other widths. The two keys that wrap must show the same text everywhere, broken elsewhere.
WIDTHS = [(n, k) for n in COLUMNS for k in ("DIR!TYPE HOW.TXT!", UNSEEN[8])]


def main(sessions):
    start = time.time()
    with ProcessPoolExecutor(WORKERS) as pool:
        texts = {}
        for (n, k), r in zip(WIDTHS, pool.map(session, [k for _, k in WIDTHS], [3000] * len(WIDTHS), [n for n, _ in WIDTHS])):
            assert r["ok"] and r["same"], (n, r["screen"], r["want"])
            texts.setdefault(k, set()).add(r["screen"].replace("\n", "").replace("\u2588", "").rstrip())
        assert all(len(t) == 1 for t in texts.values()), texts
        whole = list(pool.map(session, sessions, chunksize=2))
        for r in whole:
            if not (r["ok"] and r["same"] and r["reference"] == "waiting for a key"):
                print(r["screen"] + "\n--- expected\n" + r["want"], flush=True)
                raise AssertionError({k: v for k, v in r.items() if k not in ("screen", "want")})
        # Every session begins with the same cold boot. Follow it once, then only what differs.
        # Sessions that shaped the layout are compared by their final screen.
        boot = whole[sessions.index("")]["instructions"]
        followed = [r for r in whole if r["keys"] and r["keys"] not in SURVEYED]
        jobs = [("", skip) for skip in range(0, boot, SPAN)]
        jobs += [(r["keys"], skip) for r in followed for skip in range(boot, r["instructions"], SPAN)]
        checked, seen = 0, set()
        for _, count, log in pool.map(window, jobs):
            checked += count
            seen |= log
    want = boot + sum(r["instructions"] - boot for r in followed)
    assert checked == want, (checked, want)
    costs = measure(FONT, [text_for(r["keys"], 8000) for r in whole])
    rows = []
    for r, (ok, operations, _, ms) in zip(whole, costs):
        assert ok
        rows.append(dict(keys=r["keys"], surveyed=r["keys"] in SURVEYED, instructions=r["instructions"], operations=operations,
                         characters=characters(operations), milliseconds=ms, screen=r["screen"]))
    print(f"{checked:,} instructions followed, equal in every register and byte; {len(seen):,} distinct; "
          f"{len(rows)} screens equal, and {len(WIDTHS)} at {len(COLUMNS)} widths; {time.time() - start:.0f} s")
    return dict(font_sha256=digest(FONT), font_bytes=FONT.stat().st_size, system_sha256=sha256(cpm.system()).hexdigest(),
                library=version, reference="src/i8080.py", instructions_followed=checked, distinct_instructions=len(seen),
                translated_instructions=len(machine().addresses), boot_instructions=boot, widths=list(COLUMNS), screens_at_other_widths=len(WIDTHS), sessions=rows)


if __name__ == "__main__":
    if sys.argv[1:]:
        for keys in sys.argv[1:]:
            r = session(keys, 3000)
            print({k: v for k, v in r.items() if k not in ("screen", "want")})
            print(r["screen"] if r["same"] else r["screen"] + "\n--- expected\n" + r["want"])
    else:
        save_json(RESULTS / "exp15_cpm.json", main([*UNSEEN, *SURVEYED]))
