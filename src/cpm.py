"""CP/M 2.2 as a guest: the original CCP and BDOS, a small BIOS and one small disk.

CCP and BDOS are the unmodified bytes of the 1979 Digital Research distribution, found in
the CPM.SYS file of the Unofficial CP/M Web Site's cpm22-b.zip. They already sit at their
final address, DC00h. The BIOS below is ours: every CP/M machine has its own.
"""
from hashlib import sha256
import urllib.request
from zipfile import ZipFile

from alpine import CACHE, require_digest
from asm8080 import assemble
from i8080 import CPU, Halt

ARCHIVE = CACHE / "os/cpm/cpm22-b.zip"
URL = "http://www.cpm.z80.de/download/cpm22-b.zip"
SHA256 = "88735cca77e786505f53a63746ddbc5ca221eda79fd822fde5dc9f00a5bfba6f"
CCP, BDOS, BIOS = 0xdc00, 0xe400, 0xf200
SECTOR, SPT, BLOCK, BLOCKS, ENTRIES = 128, 32, 1024, 64, 32
# Ports of the virtual hardware. Everything else about the machine is plain 8080 code.
CONSOLE, KEYBOARD, TRACK, SECT, DMA_LO, DMA_HI, DISK, SYSLOAD = 1, 2, 0x10, 0x11, 0x12, 0x13, 0x14, 0x15

BIOS_SOURCE = f"""
CCP     EQU {CCP}
BDOS    EQU {BDOS}+6
        ORG {BIOS}
        JMP BOOT
WBOOTE: JMP WBOOT
        JMP CONST
        JMP CONIN
        JMP CONOUT
        JMP NONE        ; LIST
        JMP NONE        ; PUNCH
        JMP READER
        JMP HOME
        JMP SELDSK
        JMP SETTRK
        JMP SETSEC
        JMP SETDMA
        JMP READ
        JMP WRITE
        JMP NONE        ; LISTST
        JMP SECTRAN

BOOT:   LXI SP,80H
        LXI H,HELLO
SAY:    MOV A,M
        ORA A
        JZ COLD
        OUT {CONSOLE}
        INX H
        JMP SAY
COLD:   XRA A
        STA 3           ; IOBYTE
        STA 4           ; drive A, user 0
        JMP GO
WBOOT:  LXI SP,80H
        OUT {SYSLOAD}   ; the controller restores CCP and BDOS from its boot area
GO:     MVI A,0C3H
        STA 0
        LXI H,WBOOTE
        SHLD 1
        STA 5
        LXI H,BDOS
        SHLD 6
        LXI B,80H
        CALL SETDMA
        LDA 4
        MOV C,A
        JMP CCP

CONST:  XRA A           ; the typist waits for a prompt, so never a pending key
        RET
CONIN:  IN {KEYBOARD}
        RET
CONOUT: PUSH H          ; a line that is too long goes on in the next row
        LXI H,COLUMN
        MOV A,C
        CPI 32
        JC CTRL
        LDA WIDTH
        CMP M
        JNZ FITS
        MVI A,13
        OUT {CONSOLE}
        MVI A,10
        OUT {CONSOLE}
        MVI M,0
FITS:   INR M
        JMP SHOWC
CTRL:   CPI 13
        JNZ SHOWC
        MVI M,0
SHOWC:  MOV A,C
        OUT {CONSOLE}
        POP H
        RET
COLUMN: DB 0
WIDTH:  DB 80
READER: MVI A,1AH
        RET
NONE:   XRA A
        RET
HOME:   LXI B,0
SETTRK: MOV A,C
        OUT {TRACK}
        RET
SETSEC: MOV A,C
        OUT {SECT}
        RET
SETDMA: MOV A,C
        OUT {DMA_LO}
        MOV A,B
        OUT {DMA_HI}
        RET
SELDSK: LXI H,0
        MOV A,C
        ORA A
        RNZ             ; only drive A exists
        LXI H,DPH
        RET
SECTRAN: MOV L,C
        MOV H,B
        RET
READ:   XRA A
        OUT {DISK}
        IN {DISK}
        RET
WRITE:  MVI A,1
        OUT {DISK}
        IN {DISK}
        RET

HELLO:  DB 13,10
        DB '62K CP/M VERS 2.2'
        DB 0
DPB:    DW {SPT}
        DB 3,7,0
        DW {BLOCKS - 1},{ENTRIES - 1}
        DB 80H,0
        DW 0,0
DPH:    DW 0,0,0,0
        DW DIRBUF,DPB,0,ALV
ALV:    DS {BLOCKS // 8}
DIRBUF: DS 128
"""


def system():
    if not ARCHIVE.exists():
        ARCHIVE.parent.mkdir(parents=True, exist_ok=True)
        with urllib.request.urlopen(URL, timeout=60) as response:
            ARCHIVE.write_bytes(response.read())
    require_digest(sha256(ARCHIVE.read_bytes()).hexdigest(), SHA256)
    with ZipFile(ARCHIVE) as files:
        raw = files.read("CPM.SYS")[:BIOS - CCP]
    assert raw[:3] == b"\xc3\x5c\xdf" and raw[0x806:0x809] == b"\xc3\x11\xe4" and b"DIGITAL RESEARCH" in raw[:0x40]
    return raw


def bios():
    start, code, symbols = assemble(BIOS_SOURCE)
    assert start == BIOS
    return code, symbols


def disk(files):
    """A 64 KB drive: 32 directory entries in block 0, then 1 KB blocks."""
    image = bytearray(b"\xe5" * BLOCK * BLOCKS)
    block, entry = 1, 0
    for name, data in files:
        stem, _, ext = name.upper().partition(".")
        records = -(-len(data) // SECTOR)
        data = data.ljust(records * SECTOR, b"\x1a")
        for extent in range(max(1, -(-records // 128))):
            part = data[extent * 16384:(extent + 1) * 16384]
            used = -(-len(part) // BLOCK)
            slots = range(block, block + used)
            if block + used > BLOCKS or entry == ENTRIES:
                raise ValueError("disk full")
            for i, b in enumerate(slots):
                chunk = part[i * BLOCK:(i + 1) * BLOCK]
                image[b * BLOCK:b * BLOCK + len(chunk)] = chunk
            image[entry * 32:entry * 32 + 32] = (
                bytes([0]) + stem.ljust(8).encode() + ext.ljust(3).encode()
                + bytes([extent, 0, 0, -(-len(part) // SECTOR)]) + bytes(slots).ljust(16, b"\0"))
            block, entry = block + used, entry + 1
    return image


TEXTS = {
    "README.TXT": """CP/M 2.2 RUNNING INSIDE A FONT.
NO SCRIPT RUNS ON THIS PAGE.
TRY: DIR, TYPE HOW.TXT, USER 1
""",
    "HOW.TXT": """ONE GLYPH IS ONE BYTE.
ONE SUBSTITUTION RULE IS ONE 8080 INSTRUCTION.
THE SCREEN IS WHAT REMAINS WHEN THE TEXT ENGINE IS DONE.
""",
    "RIGHTS.TXT": """CP/M (C) 1979 DIGITAL RESEARCH.
REDISTRIBUTED UNDER THE RIGHT GRANTED BY DRDOS, INC. ON 7 JULY 2022.
""",
}


def files():
    """Text only: the font translates the system itself, not programs loaded into the TPA."""
    return [(n, t.replace("\n", "\r\n").encode()) for n, t in TEXTS.items()]


class Wait(Exception):
    """The guest wants a key that nobody has typed yet. This is how every session ends."""


class Ports:
    def __init__(self, keys, image):
        self.keys, self.at, self.image = keys, 0, image
        self.screen = bytearray()
        self.latch = {TRACK: 0, SECT: 0, DMA_LO: 0, DMA_HI: 0}
        self.status, self.transfers = 0, []

    def write(self, cpu, port, value):
        if port == CONSOLE:
            self.screen.append(value)
        elif port in self.latch:
            self.latch[port] = value
        elif port == DISK:
            at = (self.latch[TRACK] * SPT + self.latch[SECT]) * SECTOR
            dma = self.latch[DMA_HI] << 8 | self.latch[DMA_LO]
            self.status = 1 if value or at >= len(self.image) else 0  # the drive is write protected
            if not self.status:
                self.transfers.append((at // SECTOR, dma))
                for i in range(SECTOR):
                    cpu.store(dma + i, self.image[at + i])
        elif port == SYSLOAD:
            for i, b in enumerate(system()):
                cpu.m[CCP + i] = b
        else:
            raise ValueError(f"OUT {port:#x} at {cpu.pc:#x}")

    def read(self, cpu, port):
        if port == KEYBOARD:
            if self.at == len(self.keys):
                raise Wait
            self.at += 1
            return self.keys[self.at - 1]
        if port == DISK:
            return self.status
        raise ValueError(f"IN {port:#x} at {cpu.pc:#x}")


def machine(keys, image=None, columns=80):
    cpu = CPU(ports=Ports(keys, image if image is not None else disk(files())))
    raw, (code, symbols) = system(), bios()
    cpu.m[CCP:CCP + len(raw)] = raw
    cpu.m[BIOS:BIOS + len(code)] = code
    cpu.m[symbols["WIDTH"]] = columns
    cpu.pc = BIOS
    return cpu


def run(cpu, limit=5_000_000):
    try:
        while cpu.steps < limit:
            cpu.step()
    except Wait:
        return "waiting for a key"
    except Halt:
        return "halted"
    return "step limit"


if __name__ == "__main__":
    from collections import Counter
    print("system", sha256(system()).hexdigest(), "BIOS", len(bios()[0]), "bytes")
    base = 0
    for keys in (b"", b"DIR\r", b"TYPE README.TXT\r", b"TYPE HOW.TXT\r", b"NOSUCH\r", b"DIR\rTYPE README.TXT\r"):
        cpu = machine(keys)
        touched, written, reads, writes = set(), set(), 0, 0
        pcs = set()
        count = Counter()

        def watch(a, store):
            touched.add(a)
            count[store] += 1
            if store:
                written.add(a)
        cpu.watch = watch
        why = None
        try:
            while cpu.steps < 3_000_000:
                pcs.add(cpu.pc)
                cpu.step()
        except Wait:
            why = "waiting"
        if not keys:
            base = cpu.steps
        print(f"\n== {keys!r}: {why}, {cpu.steps:,} instructions ({cpu.steps - base:,} after the prompt), "
              f"{len(pcs):,} distinct, {count[False]:,} loads {count[True]:,} stores, "
              f"{len(touched):,} bytes touched, {len(written):,} written, {len(cpu.ports.transfers)} sectors")
        print(cpu.ports.screen.decode("latin1").replace("\r", ""))
