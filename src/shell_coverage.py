"""Which commands leave the part of Alpine that the font contains? Answered by the reference machine
alone: every executed address, indirect jump and data access is compared with the font's tables."""
from unicorn import UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE, UC_MEM_WRITE
import unicorn.arm_const as uc

from arm_flow import branch, service
from arm_guest import Reference
from gmarm import ENTER
from shell_font import STACK, layout, machine
from shell_survey import ready


def missing(keys, limit=3_000_000):
    """[(kind, pc, address)], without repetition, in order of appearance."""
    (parts, info), font = layout(), machine()
    bottom = info["bottom"]
    code, rom, words, jumps = parts["code"], parts["rom"], set(parts["words"]), parts["jumps"]
    text = parts["constants"]
    m = Reference(keys.replace(ENTER, "\n").encode(), ready())
    found, last = {}, [None]

    def access(u, kind, addr, size, value, _):
        w = addr & ~3
        store = kind == UC_MEM_WRITE
        if addr % min(size, 4) and m.pc in code and not font.anywhere(m.pc):
            found.setdefault(("unaligned", hex(m.pc), hex(addr)), m.steps)
        if w in words or STACK <= w < bottom or not store and w in rom:
            return
        if not store and text.inside(w) and code.get(m.pc, 0) >> 16 & 15 == 15:
            return                                              # a literal
        found.setdefault(("store" if store else "load", hex(m.pc), hex(w)), m.steps)
    m.uc.hook_add(UC_HOOK_MEM_READ | UC_HOOK_MEM_WRITE, access)

    def watch(s):
        pc, before = s.pc, last[0]
        if pc not in code:
            found.setdefault(("code", hex(before or 0), hex(pc)), m.steps)
            return True
        if pc in font.trapped:
            found.setdefault((font.trapped[pc], hex(pc), ""), m.steps)
        if before is not None and pc != before + 4 and branch(before, code[before]) is None and service(code[before]) is None and pc not in jumps:
            found.setdefault(("jump", hex(before), hex(pc)), m.steps)
        last[0] = pc
        return False
    why = m.run(m.steps + limit, watch)
    return list(found), why


if __name__ == "__main__":
    import sys
    for keys in sys.argv[1:]:
        got, why = missing(keys)
        print(repr(keys[:60]), why, len(got), "gaps", got[:6])
