"""Build Alpine.ttf: the official Alpine busybox and musl, running as a process inside a font."""
from bisect import bisect_right
from collections import Counter
from functools import lru_cache
import struct

from arm_flow import Flow, referenced
from arm_guest import KERNEL, after_linking, kernel
from arm_user import BUSYBOX, EXE_BASE, LDSO_BASE, MUSL, Image
from engine import FONTS
from gmarm import COLUMNS, PAD, STARTS, FontArm
from shell_survey import ready, survey

FONT = FONTS / "Alpine.ttf"
CREDITS = dict(
    copyright="BusyBox is copyrighted by many authors between 1998-2015. "
    "musl: Copyright (c) 2005-2020 Rich Felker, et al. Everything else: Copyright (c) 2026 professor-lee.",
    licenseDescription="This font contains BusyBox 1.38.0-r9 of Alpine Linux 3.25.1 (armhf), translated to glyph substitution rules. "
    "As a whole it is under the GNU General Public License, version 2 only. It comes with no warranty. "
    "Source code: https://busybox.net/downloads/busybox-1.38.0.tar.bz2 with the build recipe and patches of "
    "https://gitlab.alpinelinux.org/alpine/aports/-/tree/670c4c332e98ff2e88db95867c088c82161d1cf5/main/busybox. "
    "It also contains musl 1.2.6-r7 under the MIT License.",
    licenseInfoURL="https://www.gnu.org/licenses/old-licenses/gpl-2.0.html")
BUILTINS = 0x107aac, 43     # ash's table of (name, function), found by its strings
STACK = 0x3e0000            # lowest address the stack may reach
BEHIND = 60                 # the oldest stack words lie behind all other memory: commands do not use them
HEAP = 0x300000, 0x30b000   # where the kernel stand-in puts memory that the shell asks for. All of it can be used
MOST = 8192                 # a larger constant object is left out. There is one: the packed help text


class Words:
    """Little-endian words of an address space, limited to some ranges."""
    def __init__(self, memory, spans):
        self.memory, self.spans = memory, spans

    def inside(self, a):
        for lo, hi in self.spans:
            if lo <= a < hi:
                return True
        return False

    def __getitem__(self, a):
        if not self.inside(a):
            raise KeyError(hex(a))
        return struct.unpack_from("<I", self.memory, a)[0]


@lru_cache(None)
def images():
    return Image(BUSYBOX, EXE_BASE), Image(MUSL, LDSO_BASE)


def span(image, *names):
    return [(a, a + n) for a, n in (image.sections[s] for s in names if s in image.sections)]


def constants(image, code, word):
    """256-byte pages of the read-only objects that `code`, or a pointer table of the image, refers to.

    Nothing records where an object ends. It is taken to reach up to the next one that anything in
    the image refers to. What this misses stops the machine visibly, it never gives a wrong value."""
    (lo, hi), = span(image, ".rodata")
    (first, end), = span(image, ".text")
    table = {word(a) for b, e in span(image, ".data.rel.ro", ".got", ".data") for a in range(b, e - 3, 4)}
    known = lambda addresses: {v for v in addresses | table if lo <= v < hi}
    edges = sorted(known(referenced(range(first, end, 4), word)) | {hi})
    pages = set()
    for v in known(referenced(code, word)):
        size = edges[bisect_right(edges, v)] - v
        pages.update(range(v >> 8, (v + (size if size <= MOST else 1) - 1 >> 8) + 1))
    return pages


@lru_cache(None)
def layout():
    linked, prompts = after_linking(), {n: ready(n) for n in COLUMNS}
    prompt = prompts[80]
    exe, libc = images()
    memory = linked["memory"]
    code_bytes, names = kernel()
    text = Words(memory, [*span(exe, ".text", ".plt"), *span(libc, ".text", ".plt"), (KERNEL, KERNEL + len(code_bytes))])
    runs = survey()
    seen = set().union(*(set(r["pcs"]) for r in runs))
    targets = set().union(*(r["targets"] for r in runs))
    odd = set().union(*(r["odd"] for r in runs))
    whole = lambda a: struct.unpack_from("<I", memory, a)[0]
    table = [whole(BUILTINS[0] + 8 * i + 4) for i in range(BUILTINS[1])]
    routines = names["multiply"], names["multiply_signed"]
    # Pointers that both programs keep in variables, or musl in constants. Not those in busybox's constants: they lead to every applet.
    table += [whole(a) for lo, hi in [*span(exe, ".data", ".init_array", ".fini_array"), *span(libc, ".data", ".data.rel.ro", ".init_array", ".fini_array")] for a in range(lo, hi - 3, 4)]
    entries = seen | targets | set(routines) | {a for a in table if text.inside(a)}
    flow = Flow(text.__getitem__, text.inside, lambda a, size=1: int.from_bytes(memory[a:a + size], "little"),
                Words(memory, [*span(exe, ".rodata"), *span(libc, ".rodata")]).inside).closure(entries)
    code = flow.code
    # The compiler turns the loads of four neighbouring bytes into one word load and a byte reversal. Its address can be odd.
    odd |= {d for a, op in code.items() if op & 0x0fff0ff0 == 0x06bf0f30 for d in flow.setters(a, op & 15)
            if code.get(d, 0) & 0x0c500000 == 0x04100000}
    bottom = linked["registers"][13]        # everything above belongs to the kernel's initial stack block
    heat, writes, reads = Counter(), set(), set()
    for r in runs:
        sps, pcs = r["sps"], r["pcs"]
        for i, a, size in zip(*[iter(r["access"])] * 3):
            w = a & ~3
            if STACK <= w < bottom:
                continue
            if size >> 8:
                writes.add(w)
                heat[w] += 4
            elif text.inside(w) and code[pcs[i]] >> 16 & 15 == 15:
                continue                    # a literal, known at build time
            else:
                reads.add(w)
            heat[w] += 1
    writes |= {a for a in range(0x100000, STACK, 4) if memory[a:a + 4] != prompt["memory"][a:a + 4]}
    # Not only what the survey touched: all variables of both programs, and all constants their code refers to.
    writes |= {a for image in (exe, libc) for lo, hi in span(image, ".data", ".bss") for a in range(lo & ~3, hi, 4)}
    writes |= set(range(*HEAP, 4))
    writes |= set(range(names["state"], names["state"] + 16, 4))         # the kernel's variables, one of them is the width
    pages = {w >> 8 for w in writes if w < STACK}
    ram = {a for p in pages for a in range(p << 8, (p << 8) + 256, 4) if a in writes or not text.inside(a)}
    limits = [(s[0], s[0] + s[2]) for image in (exe, libc) for s in image.segments]
    constant = {q for w in reads if w < STACK for q in ((w >> 8) - 1, w >> 8, (w >> 8) + 1)}
    constant |= {p for lo, hi in span(exe, ".data.rel.ro", ".got") for p in range(lo >> 8, (hi >> 8) + 1)}
    constant |= constants(exe, code, whole) | constants(libc, code, whole)
    rom = {a: whole(a) for p in constant for a in range(p << 8, (p << 8) + 256, 4)
           if a not in ram and (a in reads or not text.inside(a) and any(lo <= a < hi for lo, hi in limits))}
    ram |= {w for w in writes if w >= STACK}
    rom.update({w: whole(w) for w in reads if w not in ram})
    words = sorted(ram, key=lambda w: (-heat[w], w))
    pointers = {v for v in [*rom.values(), *(struct.unpack_from("<I", prompt["memory"], a)[0] for a in words)] if v in code}
    starts = []
    for s in (*prompts.values(), linked):
        sp = s["registers"][13]
        stack = list(struct.unpack_from(f"<{(bottom - sp) // 4}I", s["memory"], sp))
        starts.append(dict(pc=s["pc"], registers=dict(enumerate(s["registers"])), flags=s["flags"], tls=s["tls"], klr=s["klr"],
                           screen=s["screen"], stack=stack, front=max(0, len(stack) - BEHIND), memory=Words(s["memory"], [(0, 1 << 32)])))
    return dict(code=code, starts=starts, rom=rom, words=words, jumps=targets | flow.returns | flow.targets | pointers | entries & set(table), kernel=KERNEL,
                multiply=routines, constants=text, bottom=bottom, unaligned=odd), dict(bottom=bottom, unresolved=flow.unresolved, flow=flow)


@lru_cache(None)
def machine():
    font = FontArm(**layout()[0])
    font.credits = CREDITS
    return font


def text_for(keys, padding, start=80):
    """Keys as typed, with ENTER for the Enter key, then inert characters that raise the work budget."""
    return STARTS[start] + keys + PAD * padding


if __name__ == "__main__":
    import time
    t = time.time()
    parts, info = layout()
    print(f"instructions {len(parts['code']):,}, constants {len(parts['rom']):,} words, memory {len(parts['words']):,} words, "
          f"indirect targets {len(parts['jumps']):,}, unresolved jumps {sorted(map(hex, info['unresolved']))} ({time.time() - t:.1f} s)")
    f = machine()
    why = Counter(f.trapped.values())
    print(f"blocks {len(f.lead):,}, states {len(f.labels):,}, glyphs {f.count:,}, sites {len(f.sites)}; "
          f"{len(f.trapped)} instructions not translated: {dict(why)} ({time.time() - t:.1f} s)")
    print(f.build(FONT, "Alpine"), f"{FONT.stat().st_size:,} bytes ({time.time() - t:.1f} s)")
