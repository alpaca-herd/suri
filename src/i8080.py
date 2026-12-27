"""Intel 8080 reference CPU. Independent oracle for the font machine, never part of it.

Checked against the public 8080 test programs, see exp15_cpm.py --cpu-tests.
"""

PAIRS = ("BC", "DE", "HL", "SP")
NAMES = "BCDEHLMA"
S, Z, AC, P, CY = 0x80, 0x40, 0x10, 0x04, 0x01
PARITY = [P if bin(v).count("1") % 2 == 0 else 0 for v in range(256)]
SZP = [(v & S) | (0 if v else Z) | PARITY[v] for v in range(256)]


class Halt(Exception):
    pass


class CPU:
    __slots__ = ("m", "r", "f", "sp", "pc", "steps", "ports", "watch")

    def __init__(self, memory=None, ports=None):
        self.m = memory if memory is not None else bytearray(65536)
        self.r = [0] * 8  # B C D E H L (unused) A
        self.f, self.sp, self.pc, self.steps = 2, 0, 0, 0
        self.ports, self.watch = ports, None

    # Register numbering is the instruction encoding, 6 means memory at HL.
    def hl(self):
        return self.r[4] << 8 | self.r[5]

    def load(self, a):
        a &= 0xffff
        if self.watch:
            self.watch(a, False)
        return self.m[a]

    def store(self, a, v):
        a &= 0xffff
        if self.watch:
            self.watch(a, True)
        self.m[a] = v & 255

    def get(self, i):
        return self.load(self.hl()) if i == 6 else self.r[i]

    def put(self, i, v):
        if i == 6:
            self.store(self.hl(), v)
        else:
            self.r[i] = v & 255

    def pair(self, i):
        return self.sp if i == 3 else self.r[2 * i] << 8 | self.r[2 * i + 1]

    def set_pair(self, i, v):
        v &= 0xffff
        if i == 3:
            self.sp = v
        else:
            self.r[2 * i], self.r[2 * i + 1] = v >> 8, v & 255

    def push(self, v):
        self.store(self.sp - 1, v >> 8)
        self.store(self.sp - 2, v & 255)
        self.sp = (self.sp - 2) & 0xffff

    def pop(self):
        v = self.load(self.sp) | self.load(self.sp + 1) << 8
        self.sp = (self.sp + 2) & 0xffff
        return v

    def add(self, v, carry):
        a = self.r[7]
        t = a + v + carry
        self.f = 2 | SZP[t & 255] | (AC if (a & 15) + (v & 15) + carry > 15 else 0) | (CY if t > 255 else 0)
        return t & 255

    def sub(self, v, borrow):
        # AC is the carry out of bit 3 of a + ~v + !borrow, as the hardware computes it.
        a = self.r[7]
        t = a - v - borrow
        self.f = 2 | SZP[t & 255] | (AC if (a & 15) + (~v & 15) + 1 - borrow > 15 else 0) | (CY if t < 0 else 0)
        return t & 255

    def alu(self, op, v):
        if op == 0:
            self.r[7] = self.add(v, 0)
        elif op == 1:
            self.r[7] = self.add(v, self.f & CY)
        elif op == 2:
            self.r[7] = self.sub(v, 0)
        elif op == 3:
            self.r[7] = self.sub(v, self.f & CY)
        elif op == 4:
            ac = AC if (self.r[7] | v) & 8 else 0
            self.r[7] &= v
            self.f = 2 | SZP[self.r[7]] | ac
        elif op == 5:
            self.r[7] ^= v
            self.f = 2 | SZP[self.r[7]]
        elif op == 6:
            self.r[7] |= v
            self.f = 2 | SZP[self.r[7]]
        else:
            self.sub(v, 0)

    def condition(self, c):
        return bool(self.f & (Z, CY, P, S)[c >> 1]) == bool(c & 1)

    def step(self):
        m, r = self.m, self.r
        op = m[self.pc]
        n8 = m[(self.pc + 1) & 0xffff]
        n16 = n8 | m[(self.pc + 2) & 0xffff] << 8
        pc = self.pc + 1
        x, y, z = op >> 6, op >> 3 & 7, op & 7
        self.steps += 1
        if x == 1:
            if op == 0x76:
                raise Halt
            self.put(y, self.get(z))
        elif x == 2:
            self.alu(y, self.get(z))
        elif x == 0:
            if z == 1:
                if y & 1:
                    t = self.hl() + self.pair(y >> 1)
                    self.f = self.f & ~CY | (CY if t > 0xffff else 0)
                    self.set_pair(2, t)
                else:
                    self.set_pair(y >> 1, n16)
                    pc += 2
            elif z == 2:
                if y < 4:
                    a = self.pair(y >> 1)
                    if y & 1:
                        r[7] = self.load(a)
                    else:
                        self.store(a, r[7])
                else:
                    pc += 2
                    if y == 4:
                        self.store(n16, r[5])
                        self.store(n16 + 1, r[4])
                    elif y == 5:
                        r[5], r[4] = self.load(n16), self.load(n16 + 1)
                    elif y == 6:
                        self.store(n16, r[7])
                    else:
                        r[7] = self.load(n16)
            elif z == 3:
                self.set_pair(y >> 1, self.pair(y >> 1) + (-1 if y & 1 else 1))
            elif z in (4, 5):
                v = (self.get(y) + (1 if z == 4 else -1)) & 255
                ac = (v & 15) == 0 if z == 4 else (v & 15) != 15
                self.f = self.f & CY | 2 | SZP[v] | (AC if ac else 0)
                self.put(y, v)
            elif z == 6:
                self.put(y, n8)
                pc += 1
            elif z == 7:
                a, c = r[7], self.f & CY
                if y < 4:
                    if y == 0:
                        c = a >> 7
                        a = a << 1 | c
                    elif y == 1:
                        c = a & 1
                        a = a >> 1 | c << 7
                    elif y == 2:
                        a, c = a << 1 | c, a >> 7
                    else:
                        a, c = a >> 1 | c << 7, a & 1
                    r[7] = a & 255
                    self.f = self.f & ~CY | c
                elif y == 4:
                    fix, carry = 0, c
                    if a & 15 > 9 or self.f & AC:
                        fix = 6
                    if a >> 4 > 9 or a >> 4 == 9 and a & 15 > 9 or c:
                        fix, carry = fix | 0x60, CY
                    r[7] = self.add(fix, 0)
                    self.f = self.f & ~CY | carry
                elif y == 5:
                    r[7] = ~a & 255
                elif y == 6:
                    self.f |= CY
                else:
                    self.f ^= CY
        else:
            if z == 0:
                if self.condition(y):
                    pc = self.pop()
            elif z == 1:
                if y & 1 == 0:
                    v = self.pop()
                    if y == 6:
                        r[7], self.f = v >> 8, v & 0xd7 | 2
                    else:
                        self.set_pair(y >> 1, v)
                elif y in (1, 3):
                    pc = self.pop()
                elif y == 5:
                    pc = self.hl()
                else:
                    self.sp = self.hl()
            elif z == 2:
                pc = n16 if self.condition(y) else pc + 2
            elif z == 3:
                if y < 2:
                    pc = n16
                elif y == 2:
                    self.ports.write(self, n8, r[7])
                    pc += 1
                elif y == 3:
                    r[7] = self.ports.read(self, n8)
                    pc += 1
                elif y == 4:
                    v = self.load(self.sp) | self.load(self.sp + 1) << 8
                    self.store(self.sp, r[5])
                    self.store(self.sp + 1, r[4])
                    r[4], r[5] = v >> 8, v & 255
                elif y == 5:
                    r[2], r[3], r[4], r[5] = r[4], r[5], r[2], r[3]
            elif z == 4:
                pc += 2
                if self.condition(y):
                    self.push(pc)
                    pc = n16
            elif z == 5:
                if y & 1 == 0:
                    self.push(r[7] << 8 | self.f if y == 6 else self.pair(y >> 1))
                else:
                    self.push(pc + 2)
                    pc = n16
            elif z == 6:
                self.alu(y, n8)
                pc += 1
            else:
                self.push(pc)
                pc = 8 * y
        self.pc = pc & 0xffff
