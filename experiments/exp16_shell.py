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

from elftools.elf.elffile import ELFFile
import unicorn
from unicorn import UC_HOOK_MEM_WRITE

import paths  # noqa: F401
from arm_guest import Halted, Reference, Wait, after_linking
from arm_user import BUSYBOX, LDSO_BASE, MUSL
from cost import characters, measure
from engine import RESULTS, ROOT, digest, save_json, version
from gm import Shaper
from gmarm import COLUMNS, ENTER, ORDER, PAGE, ROWS, FontArm
from shell_font import BEHIND, FONT, HEAP, Words, layout, machine, text_for
from shell_survey import SESSIONS, ready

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
    """start: a screen width, or "entry" for the entry point of busybox."""
    return after_linking() if start == "entry" else ready(start)


@lru_cache(1)
def common():
    return layout()


@lru_cache(1)
def template():
    """Everything the windows have in common: all lookups that do not depend on the code."""
    parts, _ = common()
    return FontArm(**{**parts, "code": {}, "starts": [], "jumps": ()}, rounds=ROUNDS, single=True, states=STATES)


FILLER = b"\xff" * 16        # takes the place of a one-glyph word while it is compared. No glyph has such an id


class Follower:
    """Runs the reference in lockstep with the single-step build of the glyph machine."""
    def __init__(self, font, ref, bottom, limit, cut=None):
        """cut: how many of the writable words are on the tape, if not all."""
        self.font, self.ref, self.bottom, self.limit, self.words = font, ref, bottom, limit, font.words[:cut]
        self.steps, self.checked, self.last, self.log, self.done, self.at, self.latches = 0, 0, None, [], None, 0, str
        self.inside = range(font.multiply[0], font.multiply[1] + 19 * 4)     # these routines stand for one umull or smull
        self.near = struct.Struct(f"<{len(font.near) + 3}I")
        self.where = {n: i for i, n in enumerate(font.near)}
        self.mark = {n: struct.pack("<I", getattr(font, n)) for n in ("group", "wall")}
        self.stack_word = lru_cache(None)(lambda v: self.word("K", v))
        # A zero word may be a single glyph. Its id has no zero byte in the lower half, so that a
        # replacement in the raw 32-bit ids can only match whole glyphs.
        self.short_k, *self.short_m = (struct.pack("<I", g) for g in (font.zero_k, font.zero_m, font.picked_m))
        assert all(raw[0] and raw[1] for raw in (self.short_k, *self.short_m))
        self.zero = {k: self.word(k, 0) for k in "KM"}
        # The expected glyphs of all other memory, page by page, kept up to date with the reference's stores.
        memory = ref.memory()
        self.pages = [bytearray(struct.pack("<I", font.page) + b"".join(
            self.word("M", int.from_bytes(memory[a:a + 4], "little")) for a in self.words[i:i + PAGE])) for i in range(0, len(self.words), PAGE)]
        self.place = {a: divmod(n, PAGE) for n, a in enumerate(self.words)}
        self.groups = [range(i, min(i + font.pages, len(self.pages))) for i in range(0, len(self.pages), font.pages)]
        self.lengths = [4 + sum(len(self.pages[i]) for i in g) for g in self.groups]
        self.equal = [None] * len(self.groups)      # the glyphs of each group when they were last found equal to `pages`
        self.stores = []
        ref.uc.hook_add(UC_HOOK_MEM_WRITE, lambda u, kind, addr, size, value, _: self.stores.append((addr, size)))

    def word(self, kind, v):
        return struct.pack("<4I", *(self.font.base[f"{kind}{i}"] + (v >> 8 * i & 255) for i in range(4)))

    # --- what another machine may do differently
    def label(self, state, cell):
        return self.font.labels[state - self.font.first_state]

    def status(self):
        """What the flags cell must show."""
        return self.ref.flags()

    def compare(self, cell):
        """{register: (glyphs, reference)} for all that differ."""
        f, want, bad = self.font, self.ref.registers(), {}
        for r in ORDER:
            got = [cell(n) - f.base[n] for n in f.R[r]]
            if got != [want[r] >> 8 * i & 255 for i in range(4)]:
                bad[f"r{r}"] = [f"{x:x}" for x in got], f"{want[r]:x}"
        if cell("F") - f.base["F"] != self.status():
            bad["flags"] = bin(cell("F") - f.base["F"]), bin(self.status())
        return bad

    def in_front(self, raw, front, memory):
        """The stack words between TOP and the memory."""
        return raw[front:memory]

    def stack(self):
        """The words of the physical stack, from sp up."""
        sp = self.ref.registers()[13]
        return memoryview(self.ref.uc.mem_read(sp, self.bottom - sp)).cast("I").tolist()

    def unseen(self):
        """(address, size) of what the last instruction wrote without a store."""
        return ()

    def advance(self):
        self.ref.step()
        self.steps += 1
        for addr, size in [*self.stores, *self.unseen()]:
            for a in range(addr & ~3, addr + size, 4):
                if a in self.place:
                    page, w = self.place[a]
                    self.pages[page][4 + 16 * w:20 + 16 * w] = self.word("M", int.from_bytes(self.ref.uc.mem_read(a, 4), "little"))
                    self.equal[page // self.font.pages] = None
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

    def memory(self, raw, at, bad):
        """Compare all writable words from position `at` on. Returns the position behind them. A group that has the same
        glyphs as when it was last compared, and no store since then, needs no second look."""
        for g, known in enumerate(self.equal):
            at = at + len(known) if known is not None and raw.startswith(known, at) else self.group(g, raw, at, bad)
        return at

    def group(self, g, raw, at, bad):
        f, size, wrong = self.font, self.lengths[g], {}
        name = lambda v: f"{f.kind.get(v, 'cut off')}:{f.value.get(v, 0):x}"
        glyphs = raw[at:at + size]
        for short in self.short_m:
            glyphs = glyphs.replace(short, FILLER)
        glyphs = glyphs[:size]                      # all words at full length
        end = at + size - (len(FILLER) - 4) * glyphs.count(FILLER)
        glyphs, k = glyphs.replace(FILLER, self.zero["M"]), 4
        if struct.unpack_from("<I", glyphs)[0] not in f.heads:
            wrong[f"head of group {g}"] = name(struct.unpack_from("<I", glyphs)[0])
        for i in self.groups[g]:
            want = self.pages[i]
            page = glyphs[k:k + len(want)]
            k += len(want)
            if page != want and (page := self.plain(page)) != want:
                if page[:4] != want[:4]:
                    wrong[f"page {i}"] = [name(v) for v in memoryview(page[:4]).cast("I")]
                for w in range(PAGE):
                    x, y = page[4 + 16 * w:20 + 16 * w], want[4 + 16 * w:20 + 16 * w]
                    if x != y:
                        wrong[hex(self.words[i * PAGE + w])] = [name(v) for v in memoryview(x).cast("I")], struct.unpack("<4I", y)
        if not wrong:
            self.equal[g] = raw[at:end]
        bad.update(wrong)
        return end

    def __call__(self, index, fetch):
        f, ref = self.font, self.ref
        if self.done:
            return False
        if not f.openings <= index <= f.rounds + f.openings:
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
        label = self.label(state, cell)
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
        bad = self.compare(cell)
        if near[-1] != f.top:
            bad["TOP"] = f.kind[near[-1]]
        front = 4 * self.at + self.near.size
        memory = self.find(raw, "group", front)
        after = self.memory(raw, memory, bad)
        if bad:                                     # then the place of what follows is not certain
            self.fail(f"before {ref.pc:#x}: glyphs, reference = {dict(list(bad.items())[:7])}")
        stack = (self.in_front(raw, front, memory) + raw[after:self.find(raw, "wall", after)]).replace(self.short_k, self.zero["K"])
        true = self.stack()
        if stack != b"".join(map(self.stack_word, true)):
            words = [stack[i:i + 16] for i in range(0, len(stack), 16)]
            bad["stack words"] = len(words), len(true)
            bad.update({f"sp+{4 * i:#x}": ([f"{f.kind[g]}:{f.value[g]:x}" for g in memoryview(x).cast("I")], f"{y:x}")
                        for i, (x, y) in enumerate(zip(words, true)) if x != self.stack_word(y)})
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
        # If the last instruction pops, the engine runs on in place, see Follower. So the font needs what comes next.
        ahead.run(limit=ahead.steps + 8, watch=lambda m: pcs.add(m.pc))
        pcs.add(ahead.pc)
    except (Wait, Halted) as e:
        last = "WAIT" if isinstance(e, Wait) else "HALT"
    parts, info = common()
    bottom = info["bottom"]
    inside = range(parts["multiply"][0], parts["multiply"][1] + 19 * 4)
    sp = state["registers"][13]
    stack = list(struct.unpack_from(f"<{(bottom - sp) // 4}I", state["memory"], sp))
    begin = dict(pc=state["pc"], registers=dict(enumerate(state["registers"])), flags=state["flags"], tls=state["tls"], klr=state["klr"],
                 stack=stack, front=max(0, len(stack) - BEHIND), memory=Words(state["memory"], [(0, 1 << 32)]))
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


def searches():
    """Windows of musl's strstr alone. It reads needles of 2, 3 and 4 bytes as halves and words at any
    address, and no command is sure to bring every alignment."""
    symbols = ELFFile(MUSL.open("rb")).get_section_by_name(".dynsym")
    base, back, out = ready(), common()[0]["kernel"], []
    for n in (2, 3, 4):
        for shift in range(4):
            hay, needle = HEAP[1] - 512 + shift, HEAP[1] - 256 + (3 * shift + n) % 4
            memory, registers = bytearray(base["memory"]), list(base["registers"])
            memory[hay:hay + 17], memory[needle:needle + n + 1] = b"ababacabcdxabcde\0", b"bcde\0"[4 - n:]
            registers[0], registers[1], registers[14] = hay, needle, back
            state = dict(base, memory=bytes(memory), registers=registers, pc=LDSO_BASE + symbols.get_symbol_by_name("strstr")[0]["st_value"])
            m = Reference(b"", state)
            assert m.run(watch=lambda m: m.pc == back) == "watch" and m.registers()[0] == hay + 16 - n
            out.append(("", 0, pack(state), m.steps - state["steps"] - 1))
    return out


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
    result = "wrong"
    if ok and why != "step limit":
        # A session that is too long shows no cursor and no mark, but everything up to there must be right.
        result = "equal" if shown == want else "cut short" if want.startswith(shown) else "wrong"
    return dict(start=start, keys=keys, ok=ok, instructions=ref.steps - base, reference=why, result=result, screen=shown, want=want,
                seconds=round(time.time() - begin, 2))


def wrapped(job):
    """What the reference prints on a screen of another width: the same text, broken elsewhere."""
    columns, keys = job
    m = Reference(guest(keys), ready(columns))
    assert m.run() == "waiting for a key"
    text = bytes(m.screen).decode()
    assert max(map(len, text.split("\n"))) <= columns, (columns, keys)
    return text.replace("\n", "")


def attempt(job):
    try:
        return window(job)
    except AssertionError as e:
        return str(e)


SURVEYED = [k.replace("\n", ENTER) for k in SESSIONS]      # these also decided what the font contains
FOLLOWED = [                                                # these did not, and are followed step by step
    "a=5; b=7; echo $((a*b+3)) $((a-b)) $((a<b))`",
    "printf '%05d|%-6s|%c\\n' 42 abc xyz`",
    "x=foobar; echo ${x%bar} ${x#foo} ${x/o/0} ${#x}`",
    "case hello in h*o) echo matched;; *) echo other;; esac`",
    "g() { local t=in; echo $t; }; t=out; g; echo $t`",
    "unknowncmd`echo $?`",
    "until false; do echo once; break; done`",
    "echo $((987654321/12345)) $((1000000007%97)) $((-17/5)) $((-17%5))`",
    "umask 022; umask; ulimit -n`",                         # once stopped at a variable that no surveyed session had used
    "printf '%5.2s|%-5d|%05x|%o|%c|%%\\n' abc 42 255 8 z`",
]
UNSEEN = [*FOLLOWED,
    "echo The quick brown fox jumps over the lazy dog`",
    "for w in red green blue; do echo \"color: $w\"; done`",
    "i=10; while [ $i -gt 0 ]; do i=$((i-3)); echo $i; done`",
    "fact() { if [ $1 -le 1 ]; then r=1; else fact $(($1-1)); r=$((r*$1)); fi; }`fact 6; echo $r`",
    "name=World; echo \"Hello, $name!\"; echo 'single $name'`",
    "test 3 -lt 5 && echo yes; [ a = b ] || echo no`",
    "set -- one two three; shift; echo $1 $#; echo \"$@\"`",
    "v=1; v=$((v+1)); v=$((v+1)); echo v=$v`export V=9; echo $V`",
    "echo $((1000000*3)) $((123456789 % 1000)) $((0xff & 0x0f)) $((1<<20))`",
    "echo a b c | cat`",
    "echo \"two  spaces\" ; echo end`",
    "if [ -z \"\" ]; then echo empty; elif true; then echo t; fi`",
    "type ls; command -v echo; type type`",
    "printf \"%x %o %d\\n\" 255 8 -42`",
    "i=1; s=0; while [ $i -le 9 ]; do s=$((s+i*i)); i=$((i+1)); done; echo $s`",
    "exit`",
]
# The first list of commands that nobody had prepared for. On its first run 29 of 30 passed. The printf with a
# precision stopped, because only instructions seen to need it could read a half at an odd address.
UNSEEN += [
    "echo $((0x1F + 010)) $((7 > 3 ? 11 : 22)) $((~5 & 0xf))`",
    "s=ab; while [ ${#s} -lt 9 ]; do s=$s-$s; done; echo $s ${#s}`",
    "for i in 3 1 2; do case $i in 1) echo one;; 2) echo two;; *) echo many;; esac; done`",
    "if test -n \"$HOME\"; then echo home is $HOME; fi`",
    "h() { return 3; }; h; echo status $?`",
    "n=0; until [ $n -ge 4 ]; do n=$((n+1)); [ $n = 2 ] && continue; echo n=$n; done`",
    "printf '%s=%d\\n' one 1 two 2 three 3`",
    "x='a b'; set -- $x; echo $#; set -- \"$x\"; echo $#`",
    "echo ${UNDEFINED:-fallback} ${HOME:+set}`",
    "readonly R=1; echo $R; R=2`echo still here`",
    "eval 'y=42; echo $y'`",
    "true && false || echo both`",
    "echo 'quoted $HOME' \"$HOME\" \\$HOME`",
    "a=1; b=2; a=$b b=$a; echo $a $b`",
    "kill -l 9`",
    "test -d /; echo $?; test -f /nofile; echo $?`",
    "echo {a,b} [x] \\* '*'`",
    "shift 5; echo $?`",
    "printf '%8.3s|%-8s|%+d %u\\n' abcdef left 5 6`",
    "i=0; while :; do i=$((i+1)); [ $i -eq 5 ] && break; done; echo $i`",
    "ulimit -a`",
    "env`echo $?`",
    "echo $((5/0))`echo next`",
    "jobs; echo $0 $- $#`",
    "cd /nonexistent; echo $?; cd; pwd`",
    "w=one:two:three; echo ${w%%:*} ${w##*:} ${w#*:}`",
    "f() { echo \"$# $2\"; }; f 'a b' c; f`",
    "echo line1; echo line2 >/dev/null; echo line3`",
    "while read l; do echo got $l; [ $l = end ] && break; done`x`y`end`",
    "unset HOME; echo [$HOME]; HOME=/tmp; echo ~`",
]
# The second list, written down before any font was tried on it. If one fails, report it. Do not tune the
# font on this list: write a new one instead.
HELD_OUT = [
    "echo $(( (3+4)*2 - 10/3 )) $((5%3)) $((1<2)) $((4^1))`",
    "a=10; a=$((a/3)); echo $a; a=$((a*a)); echo $a`",
    "for f in a b c d e; do printf '%s-' $f; done; echo`",
    "sum() { t=0; for n in \"$@\"; do t=$((t+n)); done; echo $t; }`sum 1 2 3 4`",
    "p=/usr/local/bin/tool.sh; echo ${p##*/} ${p%.*} ${p%/*}`",
    "echo hello > /dev/null; echo $?`",
    "[ 5 -gt 3 ] && [ 2 -lt 4 ] && echo ok || echo bad`",
    "case 42 in [0-9]) echo digit;; [0-9][0-9]) echo two digits;; esac`",
    "x=1; if [ $x = 1 ]; then x=2; else x=3; fi; echo $x`",
    "set -- a b c; for i; do echo arg $i; done`",
    "set -- a b c d; while [ $# -gt 0 ]; do echo $1; shift 2; done`",
    "echo \"tab\\there\"; echo -e \"tab\\there\"; echo -n no newline; echo`",
    "alias greet='echo hi there'`greet`",
    "t=$HOME; HOME=/root; cd; pwd; HOME=$t`",
    "printf '%03d %x %X %c%c\\n' 7 255 255 o k`",
    "printf '[%s]\\n' \"a b\" c`",
    "v=abc; v=${v}def; echo ${v} ${#v} ${v#a}`",
    "! true; echo $?; ! false; echo $?`",
    "(echo sub); echo main`",
    "echo $(echo nested)`",
    "trap 'echo leaving' EXIT; exit`",
    "readonly K=5; echo $((K*2))`",
    "z=; echo ${z:-empty} ${z-unset} ${z:+full}`",
    "until [ ${n:-0} -ge 3 ]; do n=$((${n:-0}+1)); echo $n; done`",
    "cat /etc/passwd`",
    "type printf; type nosuch; type if`",
    "fib() { [ $1 -lt 2 ] && r=$1 && return; local a=$1; fib $((a-1)); local x=$r; fib $((a-2)); r=$((r+x)); }`fib 5; echo $r`",
    "echo '#not a comment' # a comment`",
    "for x in 1 2; do for y in a b; do echo $x$y; done; done`",
    "exit 3`",
]
STOPS = ["printf '%e\\n' 1.5`echo after`"]                    # needs floating point, which the font does not have
LONG = "echo The quick brown fox jumps over the lazy dog and does not stop running at the edge`"
WIDTHS = [(32, LONG), (48, "help`"), (64, LONG), (112, "echo " + "0123456789" * 21 + "`")]       # screens of other widths
PADDING = 32000                                             # what the web page supplies


def main():
    begin = time.time()
    font = machine()
    template()
    keys = ["", *UNSEEN, *HELD_OUT, *SURVEYED]
    assert len(set(keys)) == len(keys), "a session counts once, and in one group"
    jobs = [(80, k, PADDING) for k in keys] + [(n, k, PADDING) for n, k in WIDTHS]
    jobs += [("entry", "", PADDING), ("entry", "echo started from the entry point`", PADDING)]
    with pool() as workers:
        for k in {k for _, k in WIDTHS} - {"help`"}:                # help breaks its lines with tabs, which depend on the column
            assert len(set(workers.map(wrapped, [(n, k) for n in COLUMNS]))) == 1, k
        whole = list(workers.map(session, jobs))
        for r in whole:
            if r["result"] != "equal":
                print(r["result"].upper(), r["start"], repr(r["keys"]), r["reference"], f"{r['instructions']:,} instructions", flush=True)
        count = lambda result, only=None: sum(r["result"] == result and (only is None or r["keys"] in only) for r in whole)
        print(f"{len(whole)} sessions: {count('equal')} equal, {count('cut short')} cut short, {count('wrong')} wrong. "
              f"{len(HELD_OUT)} held out: {count('equal', HELD_OUT)} equal, {count('wrong', HELD_OUT)} wrong. {time.time() - begin:.0f} s", flush=True)
        records = list(workers.map(record, [(80, k, SPAN, 10_000_000) for k in FOLLOWED] + [(32, LONG, SPAN, 10_000_000), ("entry", "", SPAN, 10_000_000)]))
        windows = [w for r in records for w in r[0]] + searches()
        steps, states, seen = 0, 0, set()
        for r in workers.map(window, windows):
            steps, states, seen = steps + r[0], states + r[1], seen | r[2]
    assert steps == sum(w[3] for w in windows) >= sum(r[1] for r in records)
    stopped = [session((80, k, PADDING)) for k in STOPS]
    for r in stopped:           # a visible mark, and nothing wrong in front of it
        assert r["ok"] and r["screen"][-1] == "\u2717" and r["want"].startswith(r["screen"][:-1]), r["screen"]
    print(f"{steps:,} instructions followed, {states:,} states equal in every register and word, {len(seen):,} distinct, {time.time() - begin:.0f} s", flush=True)
    rows = []
    for (start, keys, _), r, (ok, operations, _, ms) in zip(jobs, whole, measure(FONT, [text_for(k, 500000, s) for s, k, _ in jobs])):
        assert ok
        rows.append(dict(keys=keys, start="entry point of busybox" if start == "entry" else "prompt", columns=80 if start == "entry" else start,
                         surveyed=keys in SURVEYED, held_out=keys in HELD_OUT, followed=(start, keys) in (("entry", ""), (32, LONG)) or keys in FOLLOWED,
                         instructions=r["instructions"], operations=operations, characters=characters(operations), fits_firefox=characters(operations) <= PADDING,
                         milliseconds=ms, ends=r["reference"], result=r["result"], screen=r["screen"]))
    done = [r for r in rows if r["result"] == "equal" and r["fits_firefox"]]
    held_out_done = sum(r["held_out"] for r in done)
    print(f"{len(done)} of {len(rows)} also fit into the work budget of the page, {held_out_done} of {len(HELD_OUT)} held out, {time.time() - begin:.0f} s", flush=True)
    parts, info = common()
    save_json(RESULTS / "exp16_shell.json", dict(
        font_sha256=digest(FONT), font_bytes=FONT.stat().st_size, guest={f.name: digest(f) for f in (BUSYBOX, MUSL)}, library=version,
        reference=f"Unicorn {unicorn.__version__}", translated_instructions=len(parts["code"]) - len(font.trapped),
        instructions_that_stop_the_machine=len(font.trapped), unresolved_jumps=len(info["unresolved"]),
        instructions_followed=steps, states_compared=states, distinct_instructions=len(seen),
        screens=len(rows), equal=count("equal"), cut_short=count("cut short"), wrong=count("wrong"), equal_within_page_budget=len(done),
        held_out=dict(screens=len(HELD_OUT), equal=count("equal", HELD_OUT), cut_short=count("cut short", HELD_OUT), wrong=count("wrong", HELD_OUT),
                      equal_within_page_budget=held_out_done),
        visible_stops=[dict(keys=r["keys"], screen=r["screen"]) for r in stopped], sessions=rows))
    assert not count("wrong")


if __name__ == "__main__":
    if not sys.argv[1:]:
        main()
        sys.exit()
    # Exploration: exp16_shell.py KEYS [first window [number of windows]]
    begin = time.time()
    first, count = (int(x) for x in [*sys.argv[2:], "0", "1000"][:2]) if len(sys.argv) != 3 else (int(sys.argv[2]), 1000)
    template()
    print(f"template {time.time() - begin:.1f} s", flush=True)
    jobs, total, why = record((80, sys.argv[1], SPAN, 10_000_000))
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
