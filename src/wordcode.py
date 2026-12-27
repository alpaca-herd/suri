"""Translate word operations to ordinary OpenType lookups.

A bank interleaves the low nibbles of all its registers, then the next
nibbles, and so on. A mark filtering set selects a register or register pair.
The register alphabet has four equivalent encodings per digit: ordinary,
carry out, less, greater. Digit tags only affect the next local operation.
"""

from build import compile_font
from pixels import renderer



def cat(items):
    return " ".join(items)


def cls(items):
    return "[" + cat(items) + "]"


def digit(reg, value, tag="n"):
    return f"d{reg}_{tag}{value:x}"


def slots(reg, tags="nclg", digits=range(16)):
    return [digit(reg, i, t) for t in tags for i in digits]


def field(num, i):
    return num >> (4*i) & 15


def pc_name(address):
    return f"p{address:x}"


def exec_name(address):
    return f"x{address:x}"


def data_block(bank, initial):
    return [digit(r,field(initial.get(r,0),i)) for i in range(16) for r in bank]


def read_word(names, reg):
    prefix = "d"+reg+"_"
    digits = [int(g[-1],16) for g in names if g.startswith(prefix)]
    if len(digits) != 16:
        raise ValueError(f"{reg}: expected 16 nibbles, found {digits!r}")
    return sum(d << (4*i) for i,d in enumerate(digits))


class Translator:
    def __init__(self, banks, code, extra_states=()):
        self.banks = banks
        self.before_clock = set(banks[0])
        self.regs = [r for bank in banks for r in bank]
        assert len(set(self.regs)) == len(self.regs)
        self.code = code
        self.cmap = {}
        self.names = ["fuel","invalid","finish","ready","fault"]
        self.marks = ["fuel"]
        self.labels = {"invalid":"BAD", "fault":"ERR", "ready":"FAIL", "finish":"OK "}
        self.defs = []
        self.lookups = []
        self.pre = []
        self.post = []
        self.dispatch = {}
        self.table = {}
        for reg in self.regs:
            all_digits = slots(reg)
            self.marks.extend(all_digits)
            for subset, values in [
                ("R",all_digits), ("C",slots(reg,"c")), ("LT",slots(reg,"l")),
                ("GT",slots(reg,"g")), ("Sign",slots(reg,digits=range(8,16))),
                ("Nonzero",slots(reg,digits=range(1,16)))]:
                self.define(subset+reg, values)
        self.pc = [pc_name(ins.pc) for ins in code]
        self.executing = [exec_name(ins.pc) for ins in code]
        assert len(self.pc) == len(set(self.pc))
        self.names.extend(self.pc + self.executing)
        self.labels.update({g:"WAIT" for g in self.pc})
        self.labels.update({g:"FAIL" for g in self.executing})
        self.define("PC",self.pc)
        self.names.extend(extra_states)
        self.define("Run",self.executing + list(extra_states))
        self.define("Fuel",["fuel"])

    def define(self, name, values):
        self.defs.append(f"@{name} = {cls(values)};")
        return "@"+name

    def lookup(self, body, filt=None, name=None):
        """Cache identical helper lookups, including their visibility filters."""
        # A failed hot-bank lookahead must stop at the first clock. Otherwise
        # it scans an ever longer tail just to establish that no next digit exists.
        if filt and "fuel" not in filt and any("@R"+reg in filt for reg in self.before_clock):
            filt = (filt[:-1]+" fuel]" if filt.startswith("[") else "["+filt+" fuel]")
        body = tuple(body)
        key = (body, filt)
        if name is None and key in self.table:
            return self.table[key]
        name = name or f"L{len(self.lookups)}"
        lines = [f"lookup {name} {{"]
        if filt:
            lines.append(f"  lookupflag UseMarkFilteringSet {filt};")
        lines.extend("  sub "+line+";" for line in body)
        lines.append(f"}} {name};")
        self.lookups.append("\n".join(lines))
        self.table[key] = name
        return name

    def one(self, src, dst):
        return self.lookup([f"{src} by {dst}"])

    def put(self, reg, value):
        return self.one("@R"+reg, digit(reg, value))

    def map(self, reg, func):
        dst = [func(i) for i in range(16)]
        return self.one("@R"+reg, cls(dst*4))

    def sequence(self, reg, actions, start="@Run"):
        assert len(actions) <= 16
        pattern = cat(f"@R{reg}' lookup {act}" if act else f"@R{reg}'" for act in actions)
        return self.lookup([f"{start}' {pattern}"], "@R"+reg)

    def const(self, reg, val):
        return self.sequence(reg,[self.put(reg, field(val,i)) for i in range(16)])

    def unary(self, reg, imm, func):
        return self.sequence(reg,[self.map(reg, lambda v:digit(reg,func(v,field(imm,i))))
                                  for i in range(16)])

    def adc(self, reg, k, use_carry):
        def adder(n):
            return self.map(reg, lambda v:digit(reg, (v+n)&15, "c" if v+n >= 16 else "n"))
        if not use_carry:
            return adder(k)
        return self.lookup([f"@C{reg} @R{reg}' lookup {adder(k+1)}",
                            f"@R{reg}' lookup {adder(k)}"], "@R"+reg)

    def extend(self, reg):
        return self.lookup([f"@Sign{reg} @R{reg}' lookup {self.put(reg,15)}",
                            f"@R{reg}' lookup {self.put(reg,0)}"], "@R"+reg)

    def add(self, reg, imm, word=False):
        width = 8 if word else 16
        digits = [self.adc(reg, field(imm,i), i>0) for i in range(width)]
        if word:
            digits += [self.extend(reg)]*8
        return self.sequence(reg, digits)

    def earlier(self, x, y):
        bank = next(b for b in self.banks if x in b)
        if y not in bank or x == y:
            raise ValueError(f"Two distinct same-bank operands required: {x} {y}")
        return bank.index(x) < bank.index(y)

    def both(self, x, y):
        return f"[@R{x} @R{y}]"

    def pair(self, x, y, ops):
        """Apply an op at x in each interleaved (x_i,y_i) pair, in digit order."""
        left = self.earlier(x, y)
        items = []
        for act in ops:
            a = f"@R{x}' lookup {act}"
            b = f"@R{y}'"
            items.extend([a,b] if left else [b,a])
        return self.lookup(["@Run' "+cat(items)], self.both(x,y))

    def at_pair(self, x, y, rule):
        """Choose one of sixteen single substitutions on x by the live y digit."""
        body = []
        for i in range(16):
            val = cls(slots(y,digits=[i]))
            a = f"@R{x}' lookup {rule(i)}"
            body.append(a+" "+val if self.earlier(x,y) else val+" "+a)
        return self.lookup(body,self.both(x,y))

    def move(self, x, y):
        select = self.at_pair(x, y, lambda i:self.put(x,i))
        return self.pair(x, y, [select]*16)

    def binary(self, x, y, func):
        select = self.at_pair(x, y, lambda i:self.map(x,lambda v:digit(x,func(v,i))))
        return self.pair(x, y, [select]*16)

    def tag_cmp(self, x, y, signed):
        def stage(sign):
            def result(a,b):
                if sign:
                    a, b = a ^ 8, b ^ 8
                return "g" if a>b else "l" if a<b else "n"
            return self.at_pair(x,y,lambda i:self.map(x,lambda v:digit(x,v,result(v,i))))
        low = stage(False)
        return self.pair(x,y,[low]*15+[stage(True) if signed else low])

    def cmp_branch(self, op, x, y, src, yes, no):
        """Compare actual register values. Test the most significant unequal digit first."""
        body = []
        if y == "zero":
            assert op in ("beq","bne")
            t,f = (yes,no) if op == "beq" else (no,yes)
            zeros = cat([cls(slots(x,digits=[0]))]*16)
            return [self.lookup([f"{src}' lookup {self.one(src,t)} {zeros}"], "@R"+x),
                    self.one(src,f)]
        for n in reversed(range(16)):
            for sign in ("LT", "GT"):
                lt = sign == "LT"
                take = {"blt":lt,"bge":not lt,"bltu":lt,"bgeu":not lt,"beq":False,"bne":True}[op]
                action = self.one(src,yes if take else no)
                body.append(f"{src}' lookup {action} "+f"@R{x} "*n+f"@{sign}{x}")
        equal = op in ("bge","bgeu","beq")
        return [self.tag_cmp(x,y,op in ("bge","blt")), self.lookup(body, "@R"+x),
                self.one(src,yes if equal else no)]

    def subw(self, x, y):
        # x := sign_extend_32(x-y). An individual lookup sees (x_i,y_i)
        # and the borrow bit recorded by the preceding digit pair.
        def diff(borrow):
            def subtract(v,i):
                raw = v-i-borrow
                return digit(x,raw&15,"c" if raw<0 else "n")
            return self.at_pair(x,y,lambda i:self.map(x,lambda v:subtract(v,i)))
        assert self.earlier(x,y)
        first, borrow = diff(0), diff(1)
        follow = self.lookup([f"@C{x} @R{y} @R{x}' lookup {borrow}",
                              f"@R{x}' lookup {first}"],self.both(x,y))
        return [self.pair(x,y,[first]+[follow]*7),
                self.sequence(x,[None]*8+[self.extend(x)]*8)]

    def check(self, reg, val, before, after):
        matches = cat(cls(slots(reg,digits=[field(val,i)])) for i in range(16))
        return self.lookup([f"{before}' lookup {self.one(before,after)} {matches}"], "@R"+reg)

    def emit(self, ins):
        raise NotImplementedError

    def add_clock(self, table):
        rules = []
        for c,n in table.items():
            g = "ticks"+str(n)
            self.cmap[c] = g
            rules.append(g+" by "+cat(["fuel"]*n))
        self.pre.append(self.lookup(rules))

    def display(self):
        pass

    def source(self):
        for ins in self.code:
            self.dispatch[exec_name(ins.pc)] = self.emit(ins)
        self.lookup([f"{p} fuel by {x}" for p,x in zip(self.pc,self.executing)], "@Fuel", "Tick")
        self.lookup([f"{x}' "+" ".join("lookup "+a for a in ops)
                     for x,ops in self.dispatch.items()], name="Execute")
        self.lookup(["@PC' lookup Tick lookup Execute"], name="Cycle")
        self.lookup(["@PC' lookup Cycle"], name="Drive")
        self.display()
        self.post.append(self.one("ready","finish"))
        top = cat(f"lookup {lk};" for lk in [*self.pre,"Drive",*self.post])
        return "\n".join([*self.defs,
            f"table GDEF {{ GlyphClassDef , , {cls(self.marks)}, ; }} GDEF;",
            *self.lookups, f"feature calt {{ {top} }} calt;", ""])

    def build(self, path, family):
        src = self.source()
        compile_font(path, family, self.cmap, self.names+self.marks, src,
                     render=renderer(self.labels))
        return path
