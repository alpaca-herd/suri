"""Static control flow of ARM machine code, read from the instruction words themselves."""
SP, LR, PC = 13, 14, 15


def branch(a, op):
    """Target of b and bl, else None."""
    if op >> 28 < 15 and op & 0x0e000000 == 0x0a000000:
        return (a + 8 + ((op & 0xffffff) - (op >> 23 & 1) * 0x1000000 << 2)) & 0xffffffff
    return None


def is_call(op):
    return op >> 28 < 15 and (op & 0x0f000000 == 0x0b000000 or op & 0x0ffffff0 == 0x012fff30)


def writes_pc(op):
    """An indirect jump: bx, pop {pc}, ldr pc, or arithmetic on pc."""
    if op >> 28 == 15:
        return False
    if op & 0x0ffffff0 == 0x012fff10:
        return True
    if op & 0x0e108000 == 0x08108000:
        return True
    if op & 0x0c10f000 == 0x0410f000 and not (op >> 25 & 1 and op >> 4 & 1):
        return True
    if op & 0x0c00f000 == 0x0000f000:
        special = op & 0x01900000 == 0x01000000          # bx, clz, mrs and friends
        multiply = op & 0x02000090 == 0x90               # multiplies and extra loads
        test = op >> 21 & 15 in (8, 9, 10, 11)
        return not (special or multiply or test)
    return False


def service(op):
    """SVC number or None."""
    return op & 0xffffff if op >> 28 < 15 and op & 0x0f000000 == 0x0f000000 else None


def stops(op):
    """Control never reaches the next instruction."""
    if op >> 28 != 14:
        return False
    if op & 0x0f000000 == 0x0a000000:
        return True
    return writes_pc(op) or service(op) in (1, 4)


def writes(op):
    """Bit mask of the registers an instruction may change. A call keeps r4 to r11."""
    kind, load = op >> 25 & 7, op >> 20 & 1
    low, high = 1 << (op >> 12 & 15), 1 << (op >> 16 & 15)
    if is_call(op):
        return 0x500f
    if op >> 28 == 15 or kind == 5:
        return 0
    moved = 0 if op >> 24 & 1 and not op >> 21 & 1 else high            # the base of a transfer with writeback
    if kind == 4:
        return (op & 0xffff) * load | (high if op >> 21 & 1 else 0)
    if kind == 2 or kind == 3 and not op >> 4 & 1:
        return low * load | moved
    if kind == 0 and op & 0x90 == 0x90 and op & 0x60:                   # halves, signed bytes, pairs
        return (low if load else 3 * low if op & 0x60 == 0x40 else 0) | moved
    if kind in (3, 6, 7) or op & 0x02000090 == 0x90:                    # media, coprocessor, multiplies
        return low | high | 1
    return 0 if op & 0x01900000 == 0x01100000 else low                  # comparisons change flags only


def immediate(op):
    """The rotated 8-bit constant of a data-processing instruction."""
    rot = (op >> 8 & 15) * 2
    v = op & 255
    return (v >> rot | v << 32 - rot) & 0xffffffff if rot else v


def defined(word, a, reg, reach=400):
    """Address of the nearest earlier `add reg, pc, rX` or `ldr reg, [pc, #k]`, in address order."""
    for b in range(a - 4, a - 4 * reach, -4):
        op = word(b)
        if op >> 12 & 15 == reg and (op & 0x0fff0ff0 == 0x008f0000 or op & 0x0f7f0000 == 0x051f0000):
            return b, op
    return None, 0


def literal(a, op):
    k = op & 0xfff
    return a + 8 + (k if op >> 23 & 1 else -k)


def referenced(code, word, reach=120):
    """Every address that `code` may form as literal + pc, whichever of the earlier loads supplies the literal."""
    out, loads, uses = set(), {}, []
    for a in code:
        op = word(a)
        if op & 0x0f7f0000 == 0x051f0000:
            loads[a] = op
        elif op & 0x0fff0ff0 in (0x008f0000, 0x079f0000):               # add rX, pc, rY and ldr rX, [pc, rY]
            uses.append((a, op & 15))
    for a, reg in uses:
        for b in range(a - 4, a - 4 * reach, -4):
            if b in loads and loads[b] >> 12 & 15 == reg:
                out.add((a + 8 + word(literal(b, loads[b]))) & 0xffffffff)
    return out


class Flow:
    """Control flow of a program, followed from its entry points.

    word(a): an instruction. inside(a): a is code. data(a, size=1): initialised memory after dynamic
    linking. fixed(a): that memory is read-only. After closure(): code {address: instruction}, call
    return addresses, targets of tables and pointers, and the jumps whose targets are unknown."""
    def __init__(self, word, inside, data, fixed, end=0x400000):
        self.word, self.inside, self.data, self.fixed, self.end = word, inside, data, fixed, end     # end: of the memory
        self.code, self.returns, self.targets, self.unresolved = {}, set(), set(), set()
        self.tables = {}                                                # {target: [table jumps that lead there]}

    def reaching(self, a, sets, window=8000):
        """Instructions for which sets(op) holds and that may be the last such one before control arrives at a."""
        word, inside, into = self.word, self.inside, {}
        for x in range(a - window, a + window, 4):
            if inside(x) and not is_call(op := word(x)) and (t := branch(x, op)) is not None:
                into.setdefault(t, []).append(x)
        found, seen, work = set(), set(), [a]
        while work:
            x = work.pop()
            before = [x - 4] if inside(x - 4) and not stops(word(x - 4)) else []
            for p in [*before, *into.get(x, ()), *self.tables.get(x, ())]:
                if p not in seen:
                    seen.add(p)
                    hit = sets(word(p))
                    if hit:
                        found.add(p)
                    if not hit or word(p) >> 28 != 14:
                        work.append(p)
        return found

    def setters(self, a, reg):
        return self.reaching(a, lambda op: writes(op) >> reg & 1)

    def held(self, a, reg, depth=4):
        """Addresses that reg may hold when control arrives at a, as far as they come from
        `ldr rX, =offset` and `add reg, pc, rX`, perhaps by way of other registers or stack slots."""
        word, out = self.word, set()
        for d in self.setters(a, reg):
            op = word(d)
            if op & 0x0fff0ff0 == 0x008f0000:                           # add reg, pc, rX
                for c in self.setters(d, op & 15):
                    if (load := word(c)) & 0x0f7f0000 == 0x051f0000:
                        out.add((d + 8 + word(literal(c, load))) & 0xffffffff)
            elif depth and op & 0x0fef0ff0 == 0x01a00000:               # mov reg, rX
                out |= self.held(d, op & 15, depth - 1)
            elif depth and op & 0x0f7f0000 in (0x051d0000, 0x051b0000):   # ldr reg, [sp or fp, #k]: find str rX, [same]
                for c in self.reaching(d, lambda w: w & 0x0fff0fff == op & 0x0fef0fff):
                    out |= self.held(c, word(c) >> 12 & 15, depth - 1)
        return out

    def switch(self, a, op):
        """Targets of `add pc, pc, rN, lsl #2`: offsets kept in read-only data, or the unrolled loop
        of the compiler's division routine. An empty answer means unknown, never a guess."""
        word, index = self.word, op & 15

        def bound(reg, start):
            return next((immediate(w) for b in range(start - 4, start - 60, -4) for w in [word(b)] if w & 0x0fff0000 == 0x03500000 | reg << 16), None)

        def through(reg, size, signed, n):
            top, tables = 1 << 8 * size, [t for t in self.held(b, reg) if self.fixed(t)]
            offsets = {self.data(t + size * i, size) for t in tables for i in range(n + 1)} if n is not None else ()
            return sorted(a + 8 + 4 * (v - top if signed and v >= top // 2 else v) for v in offsets)
        recent = [word(a - 4 * i) & 0x0fffffff for i in range(1, 5)]
        if 0x00800080 | index << 16 | index << 12 | index in recent and 0x0270001f | index << 16 | index << 12 in recent:
            return [a + 8 + 12 * i for i in range(32)]                  # rsbs rN, rN, #31; add rN, rN, rN, lsl #1
        b = next((b for b in range(a - 4, a - 60, -4) if writes(word(b)) >> index & 1), a)      # sets the index
        w = word(b)
        table, i = w >> 16 & 15, w & 15
        if w & 0x0ff00ff0 in (0x07d00000, 0x019000d0):                  # ldrb or ldrsb rN, [rT, rI]
            return through(table, 1, w & 0x0ff00ff0 == 0x019000d0, bound(i, b))
        if w & 0x0ff00ff0 in (0x019000b0, 0x019000f0):                  # ldrh or ldrsh rN, [rT, rI] with rI = 2 * rJ
            single = next((v & 15 for c in range(b - 4, b - 20, -4) for v in [word(c)]
                           if v & 0x0ff0fff0 == 0x00800000 | i << 12 and v >> 16 & 15 == v & 15), None)
            return through(table, 2, w & 0x0ff00ff0 == 0x019000f0, bound(single, b) if single is not None else None)
        return []

    def closure(self, entries):
        code, word, inside, work = self.code, self.word, self.inside, list(entries)

        def reach(t):
            if inside(t) and not t & 3:
                self.targets.add(t)
                work.append(t)
        while work:
            a = work.pop()
            while a not in code and inside(a):
                op = code[a] = word(a)
                target = branch(a, op)
                if target is not None:
                    work.append(target)
                if is_call(op):
                    self.returns.add(a + 4)
                if op & 0x0ffffff0 == 0x008ff100:                       # add pc, pc, rN, lsl #2
                    self.unresolved.add(a)
                elif op & 0x0ffff000 == 0x05bcf000:                     # ldr pc, [r12, #k]! ends a linkage stub
                    first, second = word(a - 8), word(a - 4)
                    if first & 0x0ffff000 == 0x028fc000 and second & 0x0ffff000 == 0x028cc000:
                        reach(self.data(a + immediate(first) + immediate(second) + (op & 0xfff), 4))
                elif op & 0x0ff00ff0 == 0x07900000 and op >> 16 & 15 == PC:   # ldr rX, [pc, rY]: a pointer from the global table
                    b, load = defined(word, a, op & 15, 40)
                    if b is not None and load & 0x0f7f0000 == 0x051f0000:
                        at = (a + 8 + word(literal(b, load))) & 0xffffffff
                        if at < self.end:
                            reach(self.data(at, 4))
                if stops(op):
                    break
                a += 4
            if not work:        # Functions whose address the code takes, perhaps to call them later.
                for t in referenced(code, word) - self.targets:
                    reach(t)
            if not work:        # Table jumps come last: one may only be understood when another one leads to it.
                for a in sorted(self.unresolved):
                    for t in self.switch(a, word(a)):
                        self.unresolved.discard(a)
                        self.tables.setdefault(t, []).append(a)
                        reach(t)
        return self
