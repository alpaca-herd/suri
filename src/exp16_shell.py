"""Check Alpine.ttf against the reference machine, instruction by instruction.

A second build of the font runs one instruction per top-level lookup, with the same rules. While
the packaged HarfBuzz shapes one line of text, a read-only callback looks at the glyph run
between lookups. All registers, the flags, the whole stack and all other writable memory must
equal the state of an independent ARM emulator after the same number of instructions.

Sessions are cut into windows that start from a reference state and must end in the next one, so
they can run side by side and still cover every instruction. The shipped build is then run
without interruption, and its screen is compared.
"""
from concurrent.futures import ProcessPoolExecutor
from functools import lru_cache
import multiprocessing
import os
import struct
import sys
import time
import zlib

from unicorn import UC_HOOK_MEM_WRITE

from arm_guest import Halted, Reference, Wait, after_linking
from engine import ROOT
from gm import Shaper
from gmarm import ENTER, ORDER, PAGE, PAGES, ROWS, FontArm
from shell_font import FONT, Words, layout, machine, text_for
from shell_survey import ready

SPAN = 4000
ROUNDS = 2 * SPAN + 400
STATES = 9000                               # room for the distinct instructions of one window
WORKERS = max(1, min(6, (os.cpu_count() or 2) - 2))


def pool():
    """Forked workers inherit what the parent has already computed."""
    return ProcessPoolExecutor(WORKERS, mp_context=multiprocessing.get_context("fork"))


def expected_screen(raw, waiting=True):
    """The same terminal rules as the font: newline moves down, the rest prints. The cursor
    shows only while the shell waits for a key."""
    grid, row, col = {}, 0, 0
    for c in raw:
        if c == 10:
            row, col = min(row + 1, ROWS - 1), 0
        elif 32 <= c < 127:
            grid[row, col] = chr(c)
            col += 1
    if waiting:
        grid[row, col] = "\u2588"
    rows = 1 + max(r for r, _ in grid)
    return "\n".join("".join(grid.get((r, c), " ") for c in range(1 + max((c for q, c in grid if q == r), default=-1)))
                     for r in range(rows))


def guest(keys):
    return keys.replace(ENTER, "\n").encode()


def origin(start):
    return ready() if start == 0 else after_linking()


@lru_cache(1)
def common():
    return layout()


@lru_cache(1)
def template():
    """Everything the windows have in common: all lookups that do not depend on the code."""
    parts, _ = common()
    return FontArm(**{**parts, "code": {}, "starts": [], "jumps": ()}, rounds=ROUNDS, single=True, states=STATES)


class Follower:
    """Runs the reference in lockstep with the single-step build of the glyph machine."""
    def __init__(self, font, ref, bottom, limit):
        self.font, self.ref, self.bottom, self.limit = font, ref, bottom, limit
        self.steps, self.checked, self.last, self.log, self.done, self.at, self.latches = 0, 0, None, [], None, 0, ""
        self.inside = range(font.multiply[0], font.multiply[1] + 19 * 4)     # these routines stand for one umull or smull
        self.near = struct.Struct(f"<{len(font.near) + 3}I")
        self.where = {n: i for i, n in enumerate(font.near)}
        self.mark = {n: struct.pack("<I", getattr(font, n)) for n in ("group", "wall")}
        self.stack_word = lru_cache(None)(lambda v: self.word("K", v))
        # The expected glyphs of all other memory, page by page, kept up to date with the reference's stores.
        memory = ref.memory()
        self.pages = [bytearray(struct.pack("<I", font.page) + b"".join(
            self.word("M", int.from_bytes(memory[a:a + 4], "little")) for a in font.words[i:i + PAGE])) for i in range(0, len(font.words), PAGE)]
        self.place = {a: divmod(n, PAGE) for n, a in enumerate(font.words)}
        self.spans, at = [], 0
        for i, page in enumerate(self.pages):
            at += 4 * (i % PAGES == 0)
            self.spans.append((at, at + len(page)))
            at += len(page)
        self.size, self.stores = at, []
        ref.uc.hook_add(UC_HOOK_MEM_WRITE, lambda u, kind, addr, size, value, _: self.stores.append((addr, size)))

    def word(self, kind, v):
        return struct.pack("<4I", *(self.font.base[f"{kind}{i}"] + (v >> 8 * i & 255) for i in range(4)))

    def advance(self):
        self.ref.step()
        self.steps += 1
        for addr, size in self.stores:
            for a in range(addr & ~3, addr + size, 4):
                if a in self.place:
                    page, w = self.place[a]
                    self.pages[page][4 + 16 * w:20 + 16 * w] = self.word("M", int.from_bytes(self.ref.uc.mem_read(a, 4), "little"))
        self.stores.clear()

    def find(self, raw, glyph, start):
        """Position of a glyph id, on a glyph boundary."""
        at = raw.index(self.mark[glyph], start)
        while at % 4:
            at = raw.index(self.mark[glyph], at + 1)
        return at

    def plain(self, page):
        """A page without the marks that the last access left behind."""
        f, m0, s0 = self.font, self.font.base["M0"], self.font.base["SM0"]
        ids = struct.unpack(f"<{len(page) // 4}I", page)
        return struct.pack(f"<{len(ids)}I", *(f.page if g == f.dirty else g - s0 + m0 if s0 <= g < s0 + 1024 else g for g in ids))

    def __call__(self, index, fetch):
        f, ref = self.font, self.ref
        if self.done or not 1 <= index <= f.rounds + 1:
            return
        raw = fetch()
        while (state := struct.unpack_from("<I", raw, 4 * self.at)[0]) not in f.run and state != f.jump and f.kind[state] not in f.stops:
            self.at += 1            # printed text grows in front of STATE
        near = self.near.unpack_from(raw, 4 * self.at)
        cell = lambda n: near[self.where[n]]
        self.latches = lambda: " ".join(f"{f.kind[g]}:{f.value[g]:x}" for g in [*map(cell, (*f.T, *f.U, *f.Q, "WAY")), near[-1]])
        if state not in f.run:
            self.done = f.kind[state]
            return
        label = f.labels[state - f.first_state]
        if isinstance(label, tuple) or label in self.inside:
            self.last = label
            return
        if self.last is not None:
            self.advance()
            # Popping removes glyphs, and then the engine applies the same lookup once more in
            # place. The next instruction has run as well, so the reference catches up.
            for _ in range(8):
                if label == ref.pc:
                    break
                self.advance()
        self.log.append(label)
        if label != ref.pc:
            self.fail(f"glyphs at {label:#x}, reference at {ref.pc:#x} after catching up")
        self.last = label
        want, bad = ref.registers(), {}
        for r in ORDER:
            got = [near[self.where[n]] - f.base[n] for n in f.R[r]]
            if got != [want[r] >> 8 * i & 255 for i in range(4)]:
                bad[f"r{r}"] = [f"{x:x}" for x in got], f"{want[r]:x}"
        if cell("F") - f.base["F"] != ref.flags():
            bad["flags"] = bin(cell("F") - f.base["F"]), bin(ref.flags())
        if near[-1] != f.top:
            bad["TOP"] = f.kind[near[-1]]
        front = 4 * self.at + self.near.size
        memory = self.find(raw, "group", front)
        after = memory + self.size
        stack = raw[front:memory] + raw[after:self.find(raw, "wall", after)]
        true = memoryview(ref.uc.mem_read(want[13], self.bottom - want[13])).cast("I").tolist()
        if stack != b"".join(map(self.stack_word, true)):
            words = [stack[i:i + 16] for i in range(0, len(stack), 16)]
            bad["stack words"] = len(words), len(true)
            bad.update({f"sp+{4 * i:#x}": ([f"{f.kind[g]}:{f.value[g]:x}" for g in struct.unpack("<4I", x)], f"{y:x}")
                        for i, (x, y) in enumerate(zip(words, true)) if x != self.stack_word(y)})
        for i, (a, b) in enumerate(self.spans):
            page = raw[memory + a:memory + b]
            if page != self.pages[i] and (page := self.plain(page)) != self.pages[i]:
                for w in range(PAGE):
                    x, y = page[4 + 16 * w:20 + 16 * w], self.pages[i][4 + 16 * w:20 + 16 * w]
                    if x != y:
                        bad[hex(f.words[i * PAGE + w])] = [f"{f.kind[g]}:{f.value[g]:x}" for g in struct.unpack("<4I", x)], struct.unpack("<4I", y)
        if bad:
            self.fail(f"before {ref.pc:#x}: glyphs, reference = {dict(list(bad.items())[:7])}")
        self.checked += 1
        if self.steps >= self.limit:
            self.done = "limit"

    def fail(self, why):
        raise AssertionError(f"instruction {self.steps}, path {[hex(x) for x in self.log[-5:]]}: {why}; {self.latches()}")

    def finish(self):
        """The incremental picture of memory must equal the reference's memory itself."""
        memory = self.ref.memory()
        for a, (page, w) in self.place.items():
            assert self.pages[page][4 + 16 * w:20 + 16 * w] == self.word("M", int.from_bytes(memory[a:a + 4], "little")), hex(a)


def pack(state):
    return {**state, "memory": zlib.compress(state["memory"], 1)}


def unpack(state):
    return {**state, "memory": zlib.decompress(state["memory"])}


def record(job):
    """Run the reference alone. Returns its state after every `span` instructions."""
    start, keys, span, limit = job
    ref, states = Reference(guest(keys), origin(start)), []
    base = ref.steps
    while True:
        states.append(pack(ref.snapshot()))
        why = ref.run(limit=min(ref.steps + span, base + limit))
        if why != "step limit" or ref.steps - base >= limit:
            return [(keys, i * span, s, min(span, ref.steps - base - i * span)) for i, s in enumerate(states)], ref.steps - base, why


def window(job):
    """Follow one window. Returns (instructions, compared states, addresses seen)."""
    keys, skip, state, span = job
    state = unpack(state)
    ahead, pcs = Reference(guest(keys), state), set()
    ahead.run(limit=ahead.steps + span, watch=lambda m: pcs.add(m.pc))
    pcs.add(ahead.pc)
    try:
        ahead.step()
        last = "limit"
    except (Wait, Halted) as e:
        last = "WAIT" if isinstance(e, Wait) else "HALT"
    parts, info = common()
    bottom = info["bottom"]
    inside = range(parts["multiply"][0], parts["multiply"][1] + 19 * 4)
    sp = state["registers"][13]
    stack = list(struct.unpack_from(f"<{(bottom - sp) // 4}I", state["memory"], sp))
    begin = dict(pc=state["pc"], registers=dict(enumerate(state["registers"])), flags=state["flags"], tls=state["tls"], klr=state["klr"],
                 stack=stack, front=max(0, len(stack) - 230), memory=Words(state["memory"], [(0, 1 << 32)]))
    code = {a: op for a, op in parts["code"].items() if a in pcs or a in inside or a == parts["kernel"]}
    font = template().with_code(code, [begin], parts["jumps"])
    path = ROOT / f".cache/single-{os.getpid()}.ttf"
    font.build(path, "Alpine single step", outlines=False)
    ref = Reference(guest(keys), state)
    follow, shaper = Follower(font, ref, bottom, span), Shaper(path)
    try:
        ok, _, _ = shaper.shape(text_for(keys[state["at"]:], 3000), watch=follow, lazy=True)
    except AssertionError as e:
        raise AssertionError(f"{keys!r} from {skip}: {e}") from None
    finally:
        shaper.close()
        path.unlink()
    if not ok or follow.steps < span or follow.done not in (last, "limit"):
        raise AssertionError(f"{keys!r} from {skip}: stopped by {follow.done} after {follow.steps} of {span}, path {[hex(x) for x in follow.log[-3:]]}, "
                             f"{follow.latches()}, not translated {({hex(k): v for k, v in font.trapped.items() if k in pcs})}")
    follow.finish()
    return span, follow.checked, set(follow.log)


def session(job):
    """The shipped build, start to finish. Compare what is on the screen."""
    start, keys, padding = job
    font, ref = machine(), Reference(guest(keys), origin(start))
    base = ref.steps
    why = ref.run()
    shaper, begin = Shaper(FONT), time.time()
    try:
        ok, glyphs, _ = shaper.shape(text_for(keys, padding, start))
    finally:
        shaper.close()
    shown, want = font.screen(glyphs), expected_screen(ref.screen, why == "waiting for a key")
    return dict(start=start, keys=keys, ok=ok, instructions=ref.steps - base, reference=why, same=shown == want, screen=shown, want=want,
                seconds=round(time.time() - begin, 2))


def attempt(job):
    try:
        return window(job)
    except AssertionError as e:
        return str(e)


if __name__ == "__main__":
    # Exploration: exp16_shell.py KEYS [first window [number of windows]]
    begin = time.time()
    first, count = (int(x) for x in [*sys.argv[2:], "0", "1000"][:2]) if len(sys.argv) != 3 else (int(sys.argv[2]), 1000)
    template()
    print(f"template {time.time() - begin:.1f} s", flush=True)
    jobs, total, why = record((0, sys.argv[1], SPAN, 10_000_000))
    jobs = jobs[first:first + count]
    print(f"{total:,} instructions, {why}, {len(jobs)} windows, {time.time() - begin:.1f} s", flush=True)
    steps, states, seen = 0, 0, set()
    with pool() as workers:
        for job, r in zip(jobs, workers.map(attempt, jobs)):
            if isinstance(r, str):
                print("FAILED", r[:1100], flush=True)
            else:
                steps, states, seen = steps + r[0], states + r[1], seen | r[2]
    print(f"{steps:,} instructions followed, {states:,} states equal in every register and word, {len(seen):,} distinct, {time.time() - begin:.0f} s")
