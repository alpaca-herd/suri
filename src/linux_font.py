"""Build Linux.ttf: a Linux kernel, and the official Alpine busybox and musl as its first process, inside a font."""
from bisect import bisect_right
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from functools import lru_cache
from multiprocessing import get_context
import struct
from types import SimpleNamespace
import zlib

from arm_flow import PC, Flow, branch, immediate, is_call, literal, stops
from arm_guest import kernel
from arm_user import BUSYBOX, EXE_BASE, MUSL, Image
from engine import FONTS
from gmarm import COLUMNS, PAD, PAGE, STARTS
from gmlinux import BLOCK, QUIET, SYSTEM, VECTOR, FontLinux
from linux_guest import MEMORY, STACK, cached, ready, small_files, symbols
from linux_survey import survey, upcoming
from shell_font import BUILTINS, Words, constants, span

FONT = FONTS / "Linux.ttf"
CREDITS = dict(
    copyright="Linux: Copyright (c) Linus Torvalds and many others. BusyBox is copyrighted by many authors between 1998-2015. "
    "musl: Copyright (c) 2005-2020 Rich Felker, et al. Everything else: Copyright (c) 2026 professor-lee.",
    licenseDescription="This font contains Linux 7.3.9, compiled for a machine made of glyphs, and BusyBox 1.38.0-r9 of Alpine Linux 3.25.1 (armhf), "
    "translated to glyph substitution rules. As a whole it is under the GNU General Public License, version 2 only. It comes with no warranty. "
    "Source code: https://github.com/alpaca-herd/suri has the source, the changes and the build script of the kernel in third_party/linux, and "
    "https://busybox.net/downloads/busybox-1.38.0.tar.bz2 with the build recipe and patches of "
    "https://gitlab.alpinelinux.org/alpine/aports/-/tree/670c4c332e98ff2e88db95867c088c82161d1cf5/main/busybox is the source of BusyBox. "
    "It also contains musl 1.2.6-r7 under the MIT License.",
    licenseInfoURL="https://www.gnu.org/licenses/old-licenses/gpl-2.0.html")
BEHIND = 100                # the oldest stack words lie behind all other memory: commands do not use them
ROOM = 91_000               # instructions of the kernel. More would need more glyphs than a font can have
FRAME = 32                  # bytes of the kernel's record of one page
ROUTINES = 0x1000000        # where umull and smull go, outside of all memory. 4 KB further for the kernel
PROGRAM_STACK = 0x20000     # bytes, and also aligned to that: the kernel's default for a program that asks for nothing else
DOUBLES = 0x3000            # d0 to d15, in a page that the kernel has given to its balloon
KEPT = 0x10000              # bytes of free memory that the balloon leaves, see KEEP_ORDER in suri.c
TABLES = {"dentry_hashtable": 64, "inode_hashtable": 16}    # which of their words is used depends on names
LINE = 128                  # bytes. What was written once takes its whole neighbourhood along
OBJECT = 64                 # bytes of a variable that the kernel's code names


def system(a):
    """True for the addresses of code that runs in system mode."""
    return a < symbols()[0]["_etext"] or a >= ROUTINES + 0x1000


def loaded(memory, path, seen):
    """Where the kernel put a program. The page cache holds a copy of the file too, but nothing ever runs there."""
    raw, at, found = path.read_bytes(), -1, []
    while (at := memory.find(raw[:4096], at + 1)) >= 0:
        found.append((sum(at <= a < at + len(raw) for a in seen), at))
    return max(found)[1]


def content(word, i):
    """The words of the i-th object of the kernel."""
    objects = symbols()[2]
    end = objects[i + 1] if i + 1 < len(objects) else objects[i] + 256
    return [word(a) for a in range(objects[i] + 3 & ~3, min(end, objects[i] + 1024) - 3, 4)]


def operations(word, ran, read):
    """Functions in tables that a session used: a table is an object of the kernel in which a session read the address of a function
    that then ran. A file system, for example, has one for each kind of file. Also the tables that these refer to."""
    _, functions, objects = symbols()
    known, ran = set(functions), {functions[bisect_right(functions, a) - 1] for a in ran}
    place, first = {a: i for i, a in enumerate(objects)}, objects[0]
    used = {bisect_right(objects, a) - 1 for a in read if first <= a < objects[-1] and word(a) in ran}
    behind = {place[v] for i in used for v in content(word, i) if v in place}
    return {v for i in used | behind for v in content(word, i) if v in known}


def system_calls(code, word):
    """The handlers of all system calls that the code of the programs can make, except for those that begin another process."""
    names, functions, _ = symbols()
    out = set()
    for a, op in code.items():
        if op & 0x0fffffff == 0x0f000000:
            for b in range(a - 4, a - 400, -4):             # the number is in r7
                w = code.get(b)
                if w is None:
                    break
                if w & 0x0ffff000 == 0x03a07000 or w & 0x0f7ff000 == 0x051f7000:
                    out.add(immediate(w) if w & 0x02000000 else word(literal(b, w)))
                    break
    known, useless = set(functions), {names[n] for n in ("sys_ni_syscall", "sys_vfork", "__se_sys_execve", "__se_sys_clone") if n in names}
    return {f for n in out if n < 476 for f in [word(names["sys_call_table"] + 4 * n)] if f in known} - useless


def kernel_code(word, seen, more):
    """Whole functions: those that the sessions ran, those in `more`, and what they call or refer to, the smallest first, while
    there is room. Returns {address: instruction}, table jump targets."""
    names, starts, _ = symbols()
    first, end, known = names["_stext"], names["_etext"], set(starts)
    start = lambda a: starts[bisect_right(starts, a) - 1]

    def table(a, op, lo, hi):
        """Targets of ldr pc, [rT, rI, lsl #2] with a table of addresses. All of them lie in the same function."""
        base = op >> 16 & 15
        for b in range(a - 4, max(lo, a - 160) - 4, -4):
            w = word(b)
            if w >> 12 & 15 == base and w & 0x0fff0000 == 0x028f0000:       # add rT, pc, #k
                t = b + 8 + immediate(w)
            elif w >> 12 & 15 == base and w & 0x0f7f0000 == 0x051f0000:     # ldr rT, =table
                t = word(literal(b, w))
            else:
                continue
            while t < MEMORY and not t & 3 and lo <= word(t) < hi and not word(t) & 3:
                yield word(t)
                t += 4
            return

    @lru_cache(None)
    def body(entry):
        """({address: instruction}, table jump targets, functions that it calls or loads the address of)"""
        i = bisect_right(starts, entry)
        lo, hi, out, work, jumps, near = entry, starts[i] if i < len(starts) else end, {}, [entry, *ran.get(entry, ())], set(), set()
        while work:
            a = work.pop()
            while lo <= a < hi and a not in out:
                op = out[a] = word(a)
                t = branch(a, op)
                if t is not None and not is_call(op):
                    work.append(t)
                if t is not None and first <= t < end:
                    near.add(start(t))
                if op & 0x0f7f0000 == 0x051f0000 and word(literal(a, op)) in known:
                    near.add(word(literal(a, op)))
                if op & 0x0ff00ff0 == 0x07900100 and op >> 12 & 15 == PC:
                    found = list(table(a, op, lo, hi))
                    work += found
                    jumps.update(found)
                if stops(op):
                    break
                a += 4
        return out, jumps, near
    ran = {}
    for a in seen:
        ran.setdefault(start(a), []).append(a)
    code, jumps, taken, front = {}, set(), set(), {*ran, *more}
    level = 0
    while front:
        fits = []
        for f in sorted(front, key=lambda f: (len(body(f)[0]), f)):
            if not level or len(code) + len(body(f)[0]) <= ROOM:
                fits.append(f)
                code.update(body(f)[0])
                jumps |= body(f)[1]
        taken |= front
        front = {g for f in fits for g in body(f)[2]} - taken
        level += 1
    return code, jumps


def routines():
    """The two products of 64 bits, taken from kernel.S. {address: instruction}, [address for each mode and sign]"""
    raw, names = kernel()
    code, entries = {}, []
    for mode in (0, 0x1000):
        for i, name in enumerate(("multiply", "multiply_signed")):
            entries.append(ROUTINES + mode + 0x100 * i)
            for k in range(0, 0x100, 4):
                op, = struct.unpack_from("<I", raw, names[name] - names["entry"] + k)
                code[entries[-1] + k] = op
                if op == 0xef000001:                        # svc #1 ends it
                    break
    return code, entries


def prompts():
    """Snapshots at the first prompt, for every width of the screen."""
    with ProcessPoolExecutor(5, mp_context=get_context("fork")) as pool:            # each of them is a boot, the first time
        return dict(zip(COLUMNS, pool.map(ready, COLUMNS)))


@lru_cache(None)
def layout():
    names, _, objects = symbols()
    states = prompts()
    first = states[80]
    memories = {n: zlib.decompress(s["memory"]) for n, s in states.items()}
    memory = memories[80]
    whole = lambda a: struct.unpack_from("<I", memory, a)[0]
    # The stacks. Everything from `bottom` up holds the arguments of the first program.
    bottom, low = first["entry"], first["registers"][13] & -STACK
    stacks = ((low, low + STACK - 8), (bottom & -PROGRAM_STACK, bottom))
    stacked = lambda a: any(lo <= a < hi for lo, hi in stacks)

    runs = survey()
    seen, targets, odd = (set().union(*(r[k] for r in runs)) for k in ("pcs", "targets", "odd"))
    exe, libc = (Image(path, loaded(memory, path, seen)) for path in (BUSYBOX, MUSL))
    # Code of the programs, as in shell_font.py. Also what the pages that they write to point at: some variables of the shell
    # have a function that is called when they are read or set.
    text = Words(memory, [*span(exe, ".text", ".plt"), *span(libc, ".text", ".plt")])
    own = {a >> 12 for r in runs for i, a, size in zip(*[iter(r["access"])] * 3) if size >> 8 and text.inside(r["pcs"][i]) and not stacked(a)}
    move = exe.base - EXE_BASE
    table = [whole(BUILTINS[0] + move + 8 * i + 4) for i in range(BUILTINS[1])]
    table += [whole(a) for lo, hi in [*span(exe, ".data", ".init_array", ".fini_array"), *span(libc, ".data", ".data.rel.ro", ".init_array", ".fini_array")]
              for a in range(lo, hi - 3, 4)]
    table += [whole(a) for page in own for a in range(page << 12, page + 1 << 12, 4)]
    entries = {a for a in seen | targets | set(table) if text.inside(a) and not a & 3}
    flow = Flow(text.__getitem__, text.inside, lambda a, size=1: int.from_bytes(memory[a:a + size], "little"),
                Words(memory, [*span(exe, ".rodata"), *span(libc, ".rodata")]).inside, end=MEMORY).closure(entries)
    odd |= {d for a, op in flow.code.items() if op & 0x0fff0ff0 == 0x06bf0f30 for d in flow.setters(a, op & 15)
            if flow.code.get(d, 0) & 0x0c500000 == 0x04100000}
    # Code of the kernel
    inside = lambda a: a == VECTOR or names["_stext"] <= a < names["_etext"]
    ran = {a for a in seen if inside(a) and a != VECTOR}
    read = {a & ~3 for r in runs for a, size in zip(r["access"][1::3], r["access"][2::3]) if not size >> 8}
    system_code, switches = kernel_code(whole, ran, operations(whole, ran, read) | system_calls(flow.code, whole))
    products, multiply = routines()
    code = {**flow.code, **system_code, **products, VECTOR: whole(VECTOR)}

    # Data
    heat, writes, reads = Counter(), set(), set()
    for r in runs:
        count = Counter()
        for i, a, size in zip(*[iter(r["access"])] * 3):
            count[a & ~3, size >> 8, r["pcs"][i]] += 1
        for (w, stored, pc), n in count.items():
            if stacked(w) or not stored and code[pc] >> 16 & 15 == 15 and code[pc] & 0x0e500000 == 0x04100000:
                continue                                    # a literal, known at build time
            (writes if stored else reads).add(w)
            heat[w] += n / len(r["pcs"])
    kept = range(whole(names["kept"]), whole(names["kept"]) + KEPT)
    varies = differing(memories)
    usable = lambda a: not stacked(a) and a not in kept and not inside(a) and not text.inside(a) and not low <= a < low + STACK
    ram = {a for w in writes if w not in kept for a in range(w & -LINE, (w & -LINE) + LINE, 4) if usable(a)}
    lines = Counter(a >> 12 for a in {w & -LINE for w in writes if usable(w)})
    ram |= {a for image in (exe, libc) for lo, hi in span(image, ".data", ".bss") for a in range(lo & ~3, hi, 4)}
    assert not any(DOUBLES <= w < DOUBLES + 4096 for w in reads | writes) and not any(memory[DOUBLES:DOUBLES + 4096])
    ram |= set(range(DOUBLES, DOUBLES + 128, 4))
    ram |= {whole(names[table]) + 4 * i for table, n in TABLES.items() for i in range(n)}
    ram |= {a for a in upcoming() if usable(a)}
    ram |= {a for text in small_files() for a in pages_of(memory, text) if usable(a)}
    ram |= set(range(whole(names["mem_map"]) + (kept.start >> 12) * FRAME, whole(names["mem_map"]) + (kept.stop >> 12) * FRAME, 4))
    literals = {whole(literal(a, op)) for a, op in system_code.items() if op & 0x0f7f0000 == 0x051f0000}      # what the kernel's code names
    ram |= {a for v in literals if names["__end_rodata"] <= v < names["_end"] for i in [bisect_right(objects, v)]
            for a in range(v & ~3, min([v + OBJECT, *objects[i:i + 1]]), 4) if usable(a)}
    near = {q for w in (reads | writes) if w not in kept for q in ((w >> 8) - 1, w >> 8, (w >> 8) + 1)}
    near |= {p for lo, hi in span(exe, ".data.rel.ro", ".got") for p in range(lo >> 8, (hi >> 8) + 1)}
    near |= constants(exe, flow.code, whole) | constants(libc, flow.code, whole)
    # Constants that the kernel's code refers to, or an object from which a session read: the names of files in /proc/sys, for example
    texts = literals | {v for i in {bisect_right(objects, a) - 1 for a in read if objects[0] <= a < objects[-1]} for v in content(whole, i)}
    near |= {q for v in texts if names["_etext"] <= v < names["__end_rodata"] for q in (v >> 8, v + 63 >> 8)}
    rom = {a for p in near if p >= 0 for a in range(p << 8, (p << 8) + 256, 4) if a < MEMORY and a not in ram and usable(a)}
    rom |= {w for w in reads if w not in ram and w not in kept}                        # also tables between instructions
    rom |= set(range(names["sys_call_table"], names["sys_call_table"] + 4 * 476, 4))
    rom |= {a for a, op in system_code.items() if op & 0x0f3f0000 in (0x020f0000, 0x000f0000) and op & 0x02000000 and op >> 21 & 15 in (2, 4)      # adr: constants
            for t in [(a + 8 + immediate(op) * (1 if op >> 21 & 15 == 4 else -1)) & -4] for a in range(t, t + 32, 4) if names["_text"] <= a < names["_etext"]} - ram
    ram |= rom & varies
    # The rules reach only so many words. What is left goes to whole pages: those of the programs, then those with the most written lines.
    room = FontLinux.reach() - len(kept) // 4 - BLOCK * PAGE
    for page in sorted(lines, key=lambda p: (p not in own, -lines[p], p)):
        more = ram.union(a for a in range(page << 12, page + 1 << 12, 4) if usable(a))
        if len(more) <= room:
            ram = more
    rom = {a: whole(a) for a in rom - ram}
    words = tape(ram, kept, heat, sorted(rom, key=lambda a: (-heat[a], a)))
    for a in rom.keys() & set(words):
        del rom[a]

    known = set(code)
    pointers = {v for v in [*rom.values(), *(whole(a) for a in words)] if v in known}
    returns = {a + 4 for a, op in system_code.items() if is_call(op)}
    jumps = targets | flow.returns | flow.targets | pointers | returns | switches | entries & set(table) | {VECTOR}
    starts = [begin(states[n], memories[n], stacks) for n in COLUMNS]
    return dict(code=code, starts=starts, rom=rom, words=words, jumps=jumps, multiply=multiply, constants=Words(memory, [(0, MEMORY)]), bottom=bottom,
                unaligned=odd, system=system, kernel_stack=stacks[0], doubles=DOUBLES), dict(bottom=bottom, unresolved=flow.unresolved, flow=flow, kept=kept, stacks=stacks,
                                                                           images=(exe, libc), system_code=system_code)


def pages_of(memory, text):
    """Word addresses of the page that the kernel keeps for a small file. The file may grow in it."""
    at = -1
    while (at := memory.find(text, at + 1)) >= 0:
        if not at & 4095:
            yield from range(at, at + 4096, 4)


def differing(memories):
    """Word addresses whose first value depends on the width of the screen."""
    base, out = None, set()
    for m in memories.values():
        if base is None:
            base = m
            continue
        for page in range(0, len(m), 4096):
            if m[page:page + 4096] != base[page:page + 4096]:
                out.update(a for a in range(page, page + 4096, 4) if m[a:a + 4] != base[a:a + 4])
    return out


def tape(ram, kept, heat, spare):
    """The order of the writable words, the busiest first. The pages that new memory comes from stay in pieces of 256
    bytes, because the machine can clear such a piece at once. So everything is arranged in units of that size."""
    size = BLOCK * PAGE
    single = sorted(ram, key=lambda a: (-heat[a], a))
    single += spare[:-len(single) % size]
    units = [single[i:i + size] for i in range(0, len(single), size)] + [list(range(a, a + 4 * size, 4)) for a in range(kept.start, kept.stop, 4 * size)]
    return [a for u in sorted(units, key=lambda u: -sum(heat[a] for a in u)) for a in u]


def begin(state, memory, stacks):
    """Where a start character begins. The words of the kernel's stack lie on top of the program's."""
    (_, top), (_, bottom) = stacks
    sp, other = state["registers"][13], state["others"][0]
    read = lambda lo, hi: list(struct.unpack_from(f"<{(hi - lo) // 4}I", memory, lo))
    stack = read(sp, top) + read(other, bottom) if state["system"] else read(sp, bottom)
    registers = {**dict(enumerate(state["registers"])), 17: other, 18: state["others"][1]}
    shown = state["screen"][state["screen"].rindex(b"/bin/sh: can't access"):]
    return dict(pc=state["pc"], registers=registers, flags=state["flags"] | QUIET * state["quiet"] | SYSTEM * state["system"], saved=state["saved"],
                tls=state["tls"], klr=None,
                screen=shown, stack=stack, front=max(0, len(stack) - BEHIND), memory=Words(memory, [(0, 1 << 32)]))


@lru_cache(None)
def machine():
    font = FontLinux(**layout()[0])
    font.credits = CREDITS
    return font


@lru_cache(None)
def reader():
    """What tests need to know about the font: how to read a screen back from glyph ids, and which code and memory it has. Kept with the
    font that it belongs to, because machine() takes long."""
    def look():
        parts, info = layout()
        font = machine()
        return dict({k: getattr(font, k) for k in ("kind", "value", "outs", "trapped")}, code=parts["code"], words=set(parts["words"]), constants=set(parts["rom"]),
                    stacks=info["stacks"], indirect={a for a in font.indirect if not isinstance(a, tuple)})
    parts = cached("contents", FONT.read_bytes(), look)
    return SimpleNamespace(**parts, screen=lambda glyphs: FontLinux.screen(SimpleNamespace(**parts), glyphs))


def text_for(keys, padding, start=80):
    """Keys as typed, with ENTER for the Enter key, then inert characters that raise the work budget."""
    return STARTS[start] + keys + PAD * padding


if __name__ == "__main__":
    import time
    t = time.time()
    parts, info = layout()
    words = parts["words"]
    print(f"instructions {len(parts['code']):,}, {len(info['system_code']):,} of them in the kernel; constants {len(parts['rom']):,} words, memory {len(words):,} words; "
          f"indirect targets {len(parts['jumps']):,}, unresolved jumps {sorted(map(hex, info['unresolved']))} ({time.time() - t:.1f} s)")
    f = machine()
    why = Counter(f.trapped.values())
    print(f"states {[len(p) for p in f.parts]}, glyphs {f.count:,}, sites {len(f.sites)}; {len(f.trapped)} instructions not translated: {dict(why)} ({time.time() - t:.1f} s)")
    print(f.build(FONT, "SURI Linux"), f"{FONT.stat().st_size:,} bytes ({time.time() - t:.1f} s)")
    reader()
