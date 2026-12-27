"""Build Alpine.ttf: the official Alpine busybox and musl, running as a process inside a font."""
from collections import Counter
from functools import lru_cache
import struct

from arm_flow import closure
from arm_guest import KERNEL, after_linking, kernel
from arm_user import BUSYBOX, EXE_BASE, LDSO_BASE, MUSL, Image
from engine import FONTS
from gmarm import PAD, STARTS, FontArm
from shell_survey import ready, survey

FONT = FONTS / "Alpine.ttf"
BUILTINS = 0x107aac, 43     # ash's table of (name, function), found by its strings
STACK = 0x3e0000            # lowest address the stack may reach
FRONT = 160                 # stack words kept in front of other memory at the prompt


class Words:
    """Little-endian words of an address space, limited to some ranges."""
    def __init__(self, memory, spans):
        self.memory, self.spans = memory, spans

    def inside(self, a):
        return any(lo <= a < hi for lo, hi in self.spans)

    def __getitem__(self, a):
        if not self.inside(a):
            raise KeyError(hex(a))
        return struct.unpack_from("<I", self.memory, a)[0]


@lru_cache(None)
def images():
    return Image(BUSYBOX, EXE_BASE), Image(MUSL, LDSO_BASE)


@lru_cache(None)
def layout():
    linked, prompt = after_linking(), ready()
    exe, libc = images()
    memory = linked["memory"]
    code_bytes, names = kernel()
    span = lambda image, *names: [(a, a + n) for a, n in (image.sections[s] for s in names if s in image.sections)]
    text = Words(memory, [*span(exe, ".text", ".plt"), *span(libc, ".text", ".plt"), (KERNEL, KERNEL + len(code_bytes))])
    runs = survey()
    seen = set().union(*(set(r["pcs"]) for r in runs))
    targets = set().union(*(r["targets"] for r in runs))
    odd = set().union(*(r["odd"] for r in runs))
    whole = lambda a: struct.unpack_from("<I", memory, a)[0]
    table = [whole(BUILTINS[0] + 8 * i + 4) for i in range(BUILTINS[1])]
    routines = names["multiply"], names["multiply_signed"]
    entries = seen | targets | set(routines) | {a for a in table if text.inside(a)}
    code, returns, tables, unresolved = closure(text.__getitem__, entries, text.inside,
                                                lambda a, size=1: int.from_bytes(memory[a:a + size], "little"))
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
    data = [a for a, _ in span(exe, ".data.rel.ro", ".got")]
    # Whole 256-byte pages: neighbours of what the survey touched may be needed by other commands.
    pages = {w >> 8 for w in writes if w < STACK}
    ram = {a for p in pages for a in range(p << 8, (p << 8) + 256, 4) if a in writes or not text.inside(a)}
    limits = [(s[0], s[0] + s[2]) for image in (exe, libc) for s in image.segments]
    constant = {q for w in reads if w < STACK for q in ((w >> 8) - 1, w >> 8, (w >> 8) + 1)}
    constant |= {p for lo, hi in span(exe, ".data.rel.ro", ".got") for p in range(lo >> 8, (hi >> 8) + 1)}
    rom = {a: whole(a) for p in constant for a in range(p << 8, (p << 8) + 256, 4)
           if a not in ram and (a in reads or not text.inside(a) and any(lo <= a < hi for lo, hi in limits))}
    ram |= {w for w in writes if w >= STACK}
    rom.update({w: whole(w) for w in reads if w not in ram})
    words = sorted(ram, key=lambda w: (-heat[w], w))
    pointers = {v for v in [*rom.values(), *(struct.unpack_from("<I", prompt["memory"], a)[0] for a in words)] if v in code}
    starts = []
    for s, front in ((prompt, FRONT), (linked, 0)):
        sp = s["registers"][13]
        stack = list(struct.unpack_from(f"<{(bottom - sp) // 4}I", s["memory"], sp))
        starts.append(dict(pc=s["pc"], registers=dict(enumerate(s["registers"])), flags=s["flags"], tls=s["tls"], klr=s["klr"],
                           screen=s["screen"], stack=stack, front=front, memory=Words(s["memory"], [(0, 1 << 32)])))
    return dict(code=code, starts=starts, rom=rom, words=words, jumps=targets | returns | tables | pointers, kernel=KERNEL,
                multiply=routines, constants=text, unaligned=odd), dict(bottom=bottom, unresolved=unresolved)


@lru_cache(None)
def machine():
    return FontArm(**layout()[0])


def text_for(keys, padding, start=0):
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
