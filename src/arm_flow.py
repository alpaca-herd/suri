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


def closure(word, entries, inside):
    """({address: instruction}, call return addresses, jump table targets)."""
    code, returns, tables, work = {}, set(), set(), list(entries)
    while work:
        a = work.pop()
        while a not in code and inside(a):
            op = code[a] = word(a)
            target = branch(a, op)
            if target is not None:
                work.append(target)
            if is_call(op):
                returns.add(a + 4)
            # addls pc, pc, rN, lsl #2 : a table of branches, sized by an earlier cmp rN, #k.
            if op & 0x0ffffff0 == 0x008ff100:
                reg, b = op & 15, a - 4
                while b > a - 40 and word(b) & 0x0ffff000 != 0x03500000 | reg << 16:
                    b -= 4
                limit = word(b)
                if limit & 0x0ffff000 == 0x03500000 | reg << 16 and not limit >> 8 & 15:
                    entries_ = [a + 8 + 4 * i for i in range((limit & 255) + 1)]
                    tables.update(entries_)
                    work += entries_
            if stops(op):
                break
            a += 4
    return code, returns, tables
