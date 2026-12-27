"""A two-pass assembler for the small amount of 8080 code this project writes itself."""
import re

REG = {r: i for i, r in enumerate("BCDEHLMA")}
RP = {"B": 0, "D": 1, "H": 2, "SP": 3, "PSW": 3}
COND = {c: i for i, c in enumerate(("NZ", "Z", "NC", "C", "PO", "PE", "P", "M"))}
PLAIN = dict(NOP=0, RLC=7, RRC=0xf, RAL=0x17, RAR=0x1f, DAA=0x27, CMA=0x2f, STC=0x37, CMC=0x3f, HLT=0x76,
             RET=0xc9, PCHL=0xe9, XTHL=0xe3, XCHG=0xeb, SPHL=0xf9, DI=0xf3, EI=0xfb)
ALU = {n: i for i, n in enumerate(("ADD", "ADC", "SUB", "SBB", "ANA", "XRA", "ORA", "CMP"))}
ALUI = {n: i for i, n in enumerate(("ADI", "ACI", "SUI", "SBI", "ANI", "XRI", "ORI", "CPI"))}
WORD = {"JMP": 0xc3, "CALL": 0xcd, "LDA": 0x3a, "STA": 0x32, "LHLD": 0x2a, "SHLD": 0x22}


def split(text):
    """Comma-separated operands, respecting quoted strings."""
    return [p.strip() for p in re.findall(r"(?:'[^']*'|[^,'])+", text)] if text else []


def assemble(source, origin=0):
    """Return (origin, bytes, symbols)."""
    symbols, out, start = {}, bytearray(), None

    def value(expr, final):
        def atom(m):
            t = m[0]
            if t[0] == "'":
                return str(ord(t[1]))
            if t == "$":
                return str(pc)
            if t[0].isdigit():
                return str(int(t[:-1], 16) if t[-1] in "Hh" else int(t, 0))
            if t.upper() in symbols:
                return str(symbols[t.upper()])
            if final:
                raise ValueError(f"undefined symbol {t} in {line!r}")
            return "0"
        return eval(re.sub(r"'.'|\$|[0-9][0-9A-Fa-fx]*[Hh]?|[A-Za-z_?@.][\w?@.]*", atom, expr), {"__builtins__": {}})

    for final in (False, True):
        pc, out, start = origin, bytearray(), None
        for line in source.splitlines():
            code = re.sub(r";(?=(?:[^']*'[^']*')*[^']*$).*", "", line).rstrip()
            m = re.match(r"(?:([A-Za-z_?@.][\w?@.]*):)?\s*(?:(\w+)(?:\s+(.*))?)?$", code)
            if not m:
                raise ValueError(f"cannot parse {line!r}")
            label, op, args = m[1], (m[2] or "").upper(), split((m[3] or "").strip())
            if label:
                symbols[label.upper()] = pc
            if not op:
                continue
            if args and args[0].upper().startswith("EQU "):  # NAME EQU value
                symbols[op] = value(args[0][4:], final)
                continue
            up = [a.upper() for a in args]
            byte = lambda i: [value(args[i], final) & 255]
            word = lambda i: list((value(args[i], final) & 0xffff).to_bytes(2, "little"))
            if op == "ORG":
                target = value(args[0], final)
                if start is not None:
                    out += bytes(target - pc)
                pc = target
                continue
            if op == "DB":
                b = [x for a in args for x in (a[1:-1].encode() if a[0] == "'" and len(a) != 3 else [value(a, final) & 255])]
            elif op == "DW":
                b = [x for i in range(len(args)) for x in word(i)]
            elif op == "DS":
                b = [0] * value(args[0], final)
            elif op in PLAIN:
                b = [PLAIN[op]]
            elif op == "MOV":
                b = [0x40 | REG[up[0]] << 3 | REG[up[1]]]
            elif op == "MVI":
                b = [6 | REG[up[0]] << 3] + byte(1)
            elif op == "LXI":
                b = [1 | RP[up[0]] << 4] + word(1)
            elif op in ALU:
                b = [0x80 | ALU[op] << 3 | REG[up[0]]]
            elif op in ALUI:
                b = [0xc6 | ALUI[op] << 3] + byte(0)
            elif op in WORD:
                b = [WORD[op]] + word(0)
            elif op in ("INR", "DCR"):
                b = [(4 if op == "INR" else 5) | REG[up[0]] << 3]
            elif op in ("INX", "DCX", "DAD", "STAX", "LDAX", "PUSH", "POP"):
                b = [dict(INX=3, DCX=0xb, DAD=9, STAX=2, LDAX=0xa, PUSH=0xc5, POP=0xc1)[op] | RP[up[0]] << 4]
            elif op in ("IN", "OUT"):
                b = [0xdb if op == "IN" else 0xd3] + byte(0)
            elif op == "RST":
                b = [0xc7 | value(args[0], final) << 3]
            elif op[0] in "JCR" and op[1:] in COND:
                b = [{"J": 0xc2, "C": 0xc4, "R": 0xc0}[op[0]] | COND[op[1:]] << 3] + ([] if op[0] == "R" else word(0))
            else:
                raise ValueError(f"unknown instruction {line!r}")
            if start is None:
                start = pc
            out += bytes(b)
            pc += len(b)
    return start, bytes(out), symbols
