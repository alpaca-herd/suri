"""Build CPM.ttf: a font that cold-boots the original CP/M 2.2 and runs typed commands."""
from collections import Counter
from functools import lru_cache

import cpm
from engine import FONTS
from gm import COLUMNS
from gm8080 import Font8080, PAD, reach
from i8080 import Halt

FONT = FONTS / "CPM.ttf"
CREDITS = dict(
    copyright="CP/M 2.2: Copyright (c) 1979 Digital Research. Everything else: Copyright (c) 2026 professor-lee.",
    licenseDescription="CP/M 2.2 may be used, distributed, modified and enhanced under the right granted by DRDOS, Inc. on 7 July 2022, "
    "see http://www.cpm.z80.de/license.html. Everything else is under the MIT License.")
SYSTEM = range(cpm.CCP, 0x10000)
# Page zero jump vectors. The BIOS writes them once, and code runs through them.
VECTORS = {0: 0xc3, 1: 3, 2: cpm.BIOS >> 8, 5: 0xc3, 6: 6, 7: cpm.BDOS >> 8}
DIRECTORY, DEFAULT = "DIRBUF", 0x80
SURVEY = [b"DIR\r", b"TYPE README.TXT\r", b"NOSUCH\r", b"USER 3\rDIR\rUSER 0\r", b"DIR *.COM\rDIR X.Y\r", b"ERA NO.SUCH\r",
          b"REN A.B=C.D\r", b"TYPE\r", b"B:\r\r", b"DIR README.TXT\r\rA:\r", b"TYPE READXX\x08\x08ME.TXT\r", b"SAVE 0 Z.Z\r"]


def indirect(memory):
    """Targets reached through tables in the original code."""
    word = lambda a: memory[a] | memory[a + 1] << 8
    out = [cpm.CCP, cpm.CCP + 3, cpm.BDOS + 6, *(cpm.BIOS + 3 * i for i in range(17)), *VECTORS_ENTRY]
    out += [word(cpm.BDOS + 9 + 2 * i) for i in range(4)]            # error handlers
    raw = bytes(memory[cpm.CCP:cpm.BIOS])
    for pattern, entries in ((b"\x5f\x16\x00\x19\x19\x7e\x23\x66\x6f\xe9", 7), (b"\x5f\x16\x00\x19\x19\x5e\x23\x56", 41)):
        at = raw.index(pattern)
        assert raw.count(pattern) == 1 and raw[at - 3] == 0x21      # LXI H,table
        table = raw[at - 2] | raw[at - 1] << 8
        out += [word(table + 2 * i) for i in range(entries)]
    # The BDOS entry plants its common exit as a return address: LXI H,GOBACK / PUSH H.
    entry = range(cpm.BDOS - cpm.CCP + 6, cpm.BDOS - cpm.CCP + 0x40)
    planted, = (raw[i + 1] | raw[i + 2] << 8 for i in entry if raw[i] == 0x21 and raw[i + 3] == 0xe5)
    out.append(planted)
    return [a for a in out if a in SYSTEM or a in VECTORS_ENTRY]


VECTORS_ENTRY = (0, 5)


@lru_cache(None)
def survey():
    """What the reference CPU touches, over a set of sessions."""
    use, written, seen = Counter(), set(), set()
    for keys in SURVEY:
        cpu = cpm.machine(keys)

        def watch(a, store):
            use[a] += 1
            if store:
                written.add(a)
        cpu.watch = watch
        try:
            while cpu.steps < 400_000:
                seen.add(cpu.pc)
                cpu.step()
        except (cpm.Wait, Halt):
            pass
    return use, written, seen


def layout():
    code_bytes, symbols = cpm.bios()
    cpu = cpm.machine(b"")
    memory = cpu.m
    for a, v in VECTORS.items():
        memory[a] = v
    use, written, seen = survey()
    code = reach(memory, indirect(memory), lambda a: a in SYSTEM or a in VECTORS_ENTRY)
    missed = {a for a in seen if a not in code}
    assert not missed, [hex(a) for a in sorted(missed)[:20]]
    occupied = {a + i for a, raw in code.items() for i in range(len(raw))}
    end = cpm.BIOS + len(code_bytes)
    known = set(range(cpm.CCP, end)) | set(range(256))
    assert written <= known, [hex(a) for a in sorted(written - known)[:9]]
    assert not (written - set(VECTORS)) & occupied, "self-modifying code"
    dirbuf = symbols["DIRBUF"]
    buffers = [dirbuf, DEFAULT]
    fixed = {a for b in buffers for a in range(b, b + 128)}
    # Whole data areas, not only the bytes that the survey happened to write: command line
    # buffer, CCP and BDOS variables and stacks. A miss would stop the machine visibly.
    areas = [(8, 0x100), (cpm.CCP + 6, cpm.CCP + 0x8c), (0xe39b, 0xe400), (0xe70a, 0xe747), (0xf1ac, 0xf200)]
    ram = (written | {a for lo, hi in areas for a in range(lo, hi)} | {symbols["WIDTH"]}) - set(VECTORS) - fixed
    assert not ram & occupied, "data area overlaps code"
    ordered = sorted(ram, key=lambda a: (-use[a], a))
    size = 58
    pages = [ordered[i:i + size] for i in range(0, len(ordered), size)]
    for b in buffers:
        pages += [list(range(b, b + 43)), list(range(b + 43, b + 86)), list(range(b + 86, b + 128))]
    in_ram = ram | fixed
    rom = {a: memory[a] for a in (known - in_ram)}
    initial = {a: memory[a] for a in in_ram}
    reload = {a: memory[a] for a in in_ram if cpm.CCP <= a < cpm.BIOS}
    ports = dict(names={cpm.CONSOLE: "CONSOLE", cpm.KEYBOARD: "KEYBOARD", cpm.TRACK: "TK", cpm.SECT: "SC", cpm.DMA_LO: "DL",
                        cpm.DMA_HI: "DH", cpm.DISK: "DISK", cpm.SYSLOAD: "RELOAD"},
                 disk=cpm.disk(cpm.files()), spt=cpm.SPT, buffers=buffers, reload=reload)
    return dict(code=code, start=cpm.BIOS, rom=rom, locked=set(VECTORS), pages=pages, initial=initial, ports=ports,
                variants=[{symbols["WIDTH"]: n} for n in COLUMNS])


@lru_cache(None)
def machine():
    font = Font8080(**layout())
    font.credits = CREDITS
    return font


def text_for(keys, padding, columns=80):
    """Keys as typed, with ! for Enter, then inert characters that raise the work budget."""
    return COLUMNS[columns] + keys + PAD * padding


if __name__ == "__main__":
    import time
    t = time.time()
    f = machine()
    print("instructions", len(f.addresses), "states", len(f.labels), "RAM bytes", len(f.where), "pages", len(f.pages), f"{time.time() - t:.1f}s")
    print(f.build(FONT, "CPM"), FONT.stat().st_size, "bytes", f"{time.time() - t:.1f}s")
