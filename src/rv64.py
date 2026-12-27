"""Fail-closed decoder for the RV64IMAC/Zicsr instructions used in the fixtures.

This is a build-time decoder. Register arithmetic, memory, branches and the
control loop of translated code must still run at shaping time in the font.
"""
from dataclasses import dataclass
from alpine import fixture

MASK = (1 << 64) - 1
BASE = 0x80200000
DTB = 0x84000000
REGS = ("zero ra sp gp tp t0 t1 t2 s0 s1 a0 a1 a2 a3 a4 a5 a6 a7 s2 s3 s4 s5 s6 s7"
        " s8 s9 s10 s11 t3 t4 t5 t6").split()
CSR = {0x104:"sie", 0x144:"sip", 0x106:"scounteren", 0x100:"sstatus", 0x105:"stvec"}


def sx(n, bits):
    return (n ^ (1 << (bits-1))) - (1 << (bits-1))


@dataclass(frozen=True)
class Instruction:
    pc: int
    size: int
    raw: int
    op: str
    rd: str = "zero"
    rs: str = "zero"
    rt: str = "zero"
    imm: int = 0

    @property
    def next(self):
        return self.pc + self.size

    @property
    def dest(self):
        return self.pc + self.imm


def decode(pc, v, size):
    def inst(op, rd="zero", rs="zero", rt="zero", imm=0):
        return Instruction(pc, size, v, op, rd, rs, rt, imm)

    def f(i, n=1):
        return (v >> i) & ((1 << n) - 1)

    rd = REGS[f(7,5)]
    if size == 2:
        q, funct = f(0,2), f(13,3)
        r = REGS[8 + f(7,3)]
        t = REGS[8 + f(2,3)]
        k = sx(f(12)<<5 | f(2,5), 6)
        if q == 0 and funct == 0:
            u = f(7,4)<<6 | f(11,2)<<4 | f(5)<<3 | f(6)<<2
            if u:
                return inst("addi", t, "sp", imm=u)
        if q == 0 and funct == 3:
            return inst("ld", t, r, imm=f(5,2)<<6 | f(10,3)<<3)
        if q == 1:
            if funct == 0:
                return inst("addi", rd, rd, imm=k)
            if funct == 1 and rd != "zero":
                return inst("addiw", rd, rd, imm=k)
            if funct == 2:
                return inst("addi", rd, imm=k)
            if funct == 3 and rd == "sp":
                z = f(12)<<9 | f(3,2)<<7 | f(5)<<6 | f(2)<<5 | f(6)<<4
                return inst("addi", rd, rd, imm=sx(z,10))
            if funct == 3:
                return inst("lui", rd, imm=k << 12)
            if funct == 4 and f(5,2) == 0 and f(10,3) == 7:
                return inst("subw", r, r, t)
            if funct == 4 and f(5,2) in (0,2) and f(10,3) == 3:
                return inst("sub" if f(5,2)==0 else "or", r, r, t)
            if funct == 5:
                z = (f(12)<<11 | f(8)<<10 | f(9,2)<<8 | f(6)<<7 | f(7)<<6 |
                     f(2)<<5 | f(11)<<4 | f(3,3)<<1)
                return inst("jal", imm=sx(z,12))
            if funct in (6,7):
                z = f(12)<<8 | f(5,2)<<6 | f(2)<<5 | f(10,2)<<3 | f(3,2)<<1
                return inst("beq" if funct == 6 else "bne", rs=r, imm=sx(z,9))
        if q == 2 and f(12,4) == 8:
            if f(2,5):
                return inst("addi", rd, REGS[f(2,5)])
            return inst("jalr", rs=rd)
        if q == 2 and funct == 3 and rd != "zero":
            return inst("ld", rd, "sp", imm=f(2,3)<<6 | f(12)<<5 | f(5,2)<<3)
        if q == 2 and funct == 7:
            return inst("sd", rs="sp", rt=REGS[f(2,5)], imm=f(7,3)<<6 | f(10,3)<<3)
        if q == 2 and f(12,4)==9 and f(2,5) and rd!="zero":
            return inst("add", rd, rd, REGS[f(2,5)])
        if q == 0 and funct == 7:
            return inst("sd", rs=r, rt=t, imm=f(5,2)<<6 | f(10,3)<<3)
    elif size == 4:
        op = f(0,7)
        funct = f(12,3)
        rs, rt = REGS[f(15,5)], REGS[f(20,5)]
        imm = sx(f(20,12),12)
        if op in (0x17,0x37):
            return inst("auipc" if op == 0x17 else "lui", rd, imm=sx(f(12,20),20)<<12)
        if op == 0x6f:
            z = f(31)<<20 | f(12,8)<<12 | f(20)<<11 | f(21,10)<<1
            return inst("jal", rd, imm=sx(z,21))
        if op == 0x63:
            z = f(31)<<12 | f(7)<<11 | f(25,6)<<5 | f(8,4)<<1
            branch = {0:"beq", 1:"bne", 4:"blt", 5:"bge", 6:"bltu", 7:"bgeu"}
            return inst(branch[funct], rs=rs, rt=rt, imm=sx(z,13))
        if op == 0x23 and funct == 3:
            return inst("sd", rs=rs, rt=rt, imm=sx(f(25,7)<<5 | f(7,5),12))
        if op == 0x73 and funct in (1,3) and rd == "zero":
            return inst("csrw" if funct==1 else "csrc", CSR[f(20,12)], rs)
        if op == 0x3b and f(25,7) == 32 and funct == 0:
            return inst("subw", rd, rs, rt)
        if op == 0x33 and f(25,7) in (0,32) and funct==0:
            return inst("sub" if f(25,7) else "add",rd,rs,rt)
        if op == 0x1b and funct==1 and f(25,7)==0:
            return inst("slliw",rd,rs,imm=f(20,5))
        op_i = {(0x13,0):"addi", (0x1b,0):"addiw", (0x67,0):"jalr",
                (0x13,3):"sltiu", (0x13,6):"ori", (0x13,7):"andi", (3,4):"lbu",
                (0x13,4):"xori", (3,3):"ld"}
        if (op,funct) in op_i:
            return inst(op_i[(op,funct)], rd, rs, imm=imm)
    raise ValueError(f"Unsupported encoding {pc:#x}: {v:#x}")


def instructions(pc, data):
    buf = bytes.fromhex(data)
    pos = 0
    while pos < len(buf):
        n = 4 if buf[pos]&3 == 3 else 2
        if pos+n > len(buf):
            raise ValueError("Partial RISC-V instruction")
        yield decode(pc+pos, int.from_bytes(buf[pos:pos+n],"little"), n)
        pos += n


def kernel(base=BASE):
    return [ins for span in fixture()["linux"]["ranges"]
            for ins in instructions(base+span["offset"], span["bytes"])]


def functions():
    return {name:list(instructions(meta["address"],meta["bytes"]))
            for name,meta in fixture()["musl"]["functions"].items()}


if __name__ == "__main__":
    for name, code in {"linux":kernel(), **functions()}.items():
        print(name, len(code))
        for op in code:
            print(f"{op.pc:08x} {op.raw:08x} {op.op:6} {op.rd:10} {op.rs:6} {op.rt:6} {op.imm}")
