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


def pc_relative(word, a, reg):
    """Value of a register set by `ldr rX, =offset` and `add reg, pc, rX`, or None."""
    b, op = defined(word, a, reg)
    if b is None or op & 0x0fff0ff0 != 0x008f0000:
        return None
    c, load = defined(word, b, op & 15)
    if c is None or load & 0x0f7f0000 != 0x051f0000:
        return None
    return (b + 8 + word(literal(c, load))) & 0xffffffff


def table_base(word, a, reg):
    """Like pc_relative, also when the address waited in a stack slot."""
    for b in range(a - 4, a - 40, -4):
        op = word(b)
        if op & 0x0ffff000 == 0x059d0000 | reg << 12:                   # ldr reg, [sp, #k]
            for c in range(b - 4, b - 6000, -4):
                put = word(c)
                if put & 0x0fff0fff == 0x058d0000 | op & 0xfff:         # str rX, [sp, #k]
                    return pc_relative(word, c, put >> 12 & 15)
            return None
    return pc_relative(word, a, reg)


def switch(word, data, a, op):
    """Targets of `add pc, pc, rN, lsl #2`: a branch table behind it, offsets kept in read-only
    data, or the unrolled loop of the compiler's division routine."""
    index = op & 15
    bound = lambda reg, start: next((immediate(w) for b in range(start - 4, start - 60, -4)
                                     for w in [word(b)] if w & 0x0fff0000 == 0x03500000 | reg << 16), None)
    recent = [word(a - 4 * i) & 0x0fffffff for i in range(1, 5)]
    if 0x00800080 | index << 16 | index << 12 | index in recent and 0x0270001f | index << 16 | index << 12 in recent:
        return [a + 8 + 12 * i for i in range(32)]                      # rsbs rN, rN, #31; add rN, rN, rN, lsl #1
    for b in range(a - 4, a - 28, -4):
        w = word(b)
        if w >> 12 & 15 != index or w & 0x0c000000 == 0x04000000 and not w >> 20 & 1:
            continue
        byte = w & 0x0ff00ff0 == 0x07d00000                             # ldrb rN, [rT, rI]
        signed = w & 0x0ff00ff0 == 0x019000d0                           # ldrsb rN, [rT, rI]
        if w & 0x0ff00ff0 == 0x019000f0:                                # ldrsh rN, [rT, rI] with rI = 2 * rJ
            table, twice = table_base(word, b, w >> 16 & 15), w & 15
            single = next((v & 15 for c in range(b - 4, b - 20, -4) for v in [word(c)]
                           if v & 0x0ff0fff0 == 0x00800000 | twice << 12 and v >> 16 & 15 == v & 15), None)
            n = bound(single, b) if single is not None else None
            if table is None or n is None:
                return []
            offsets = [data(table + 2 * i, 2) for i in range(n + 1)]
            return [a + 8 + 4 * (v - 65536 if v > 32767 else v) for v in offsets]
        if byte or signed:
            table, n = table_base(word, b, w >> 16 & 15), bound(w & 15, b)
            if table is None or n is None:
                return []
            offsets = [data(table + i) for i in range(n + 1)]
            return [a + 8 + 4 * (v - 256 if signed and v > 127 else v) for v in offsets]
        break
    n = bound(index, a)
    return [a + 8 + 4 * i for i in range(n + 1)] if n is not None and n < 256 else []


def closure(word, entries, inside, data):
    """({address: instruction}, call return addresses, targets of tables and pointers, unresolved jumps).

    word(a): an instruction. data(a, size=1): initialised memory after dynamic linking."""
    code, returns, targets, unresolved, work = {}, set(), set(), set(), list(entries)

    def reach(t):
        if inside(t) and not t & 3:
            targets.add(t)
            work.append(t)
    while work:
        a = work.pop()
        while a not in code and inside(a):
            op = code[a] = word(a)
            target = branch(a, op)
            if target is not None:
                work.append(target)
            if is_call(op):
                returns.add(a + 4)
            if op & 0x0ffffff0 == 0x008ff100:                           # add pc, pc, rN, lsl #2
                found = switch(word, data, a, op)
                if not found:
                    unresolved.add(a)
                for t in found:
                    reach(t)
            elif op & 0x0ffff000 == 0x05bcf000:                         # ldr pc, [r12, #k]! ends a linkage stub
                first, second = word(a - 8), word(a - 4)
                if first & 0x0ffff000 == 0x028fc000 and second & 0x0ffff000 == 0x028cc000:
                    reach(data(a + immediate(first) + immediate(second) + (op & 0xfff), 4))
            elif op & 0x0ff00ff0 == 0x07900000 and op >> 16 & 15 == PC:  # ldr rX, [pc, rY]: a pointer from the global table
                b, load = defined(word, a, op & 15, 40)
                if b is not None and load & 0x0f7f0000 == 0x051f0000:
                    at = (a + 8 + word(literal(b, load))) & 0xffffffff
                    if at < 0x400000:
                        reach(data(at, 4))
            if stops(op):
                break
            a += 4
    return code, returns, targets, unresolved
