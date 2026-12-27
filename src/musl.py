"""AOT compilation of ten real Alpine musl functions to a single editable font.

Only the instructions that occur in those functions are translated. LBU is
restricted to two independent 16-byte windows. All data is supplied at runtime.
"""
from engine import FONTS
from rv64 import functions
from wordcode import Translator, cat, cls, data_block, field, slots, pc_name, exec_name, read_word

FONT = FONTS / "MuslRV.ttf"
ABI = ["a0","a1","a2","a4","a5","ra","tmp"]
ENTRY = {"A":"isalpha", "N":"isalnum", "D":"isdigit", "I":"isascii",
         "H":"isupper", "B":"islower", "U":"toupper", "L":"tolower",
         "C":"strcmp", "M":"memcmp"}
WINDOW = {"a0":0x10000, "a1":0x20000}
RETURN = 0x4000
HEX = "0123456789ABCDEF"
BLOCK = 32
SPECIAL = "@#|;.~"
# Space and non-ASCII input can also be supplied via #HH.
PLAIN = "".join(chr(i) for i in range(33,127) if chr(i) not in SPECIAL)


def byte(v, bank="a0"):
    return f"m{bank}_{v:02x}"


def literal(data):
    return "".join(chr(b) if chr(b) in PLAIN else f"#{b:02X}" for b in data)


def source(key, left, right=b"", length=0):
    prefix = "@"+key+(HEX[length] if key=="M" else "")
    return prefix+literal(left)+("|"+literal(right)+";" if key in "CM" else "")


def state(names):
    return {reg:read_word(names,reg) for reg in ABI}


class Musl(Translator):
    def __init__(self):
        code = functions()
        self.start = {key:code[name][0].pc for key,name in ENTRY.items()}
        inits = ["init"+key for key in ENTRY if key not in "CM"]
        super().__init__([ABI], [i for seq in code.values() for i in seq], [*inits,"isLt","isGe"])
        self.cmap = {c:byte(ord(c)) for c in PLAIN}
        self.cmap.update({"@":"call","#":"hex","|":"sep",";":"end"})
        self.labels.update({"call":"BAD", "hex":"?", "sep":"?", "end":"?"})
        for reg in WINDOW:
            self.memory(reg)

        # Function selection precedes input decoding. No table contains (input,result) pairs.
        starts, init = [], []
        for key,pc in self.start.items():
            for count in range(16 if key=="M" else 1):
                sel = f"start{key}{count:x}"
                self.names.append(sel)
                opcode = byte(ord(key))+(" "+byte(ord(HEX[count])) if key=="M" else "")
                starts.append(f"call {opcode} by {sel}")
                initial = {"ra":RETURN}
                if key in "CM":
                    initial.update(WINDOW)
                    initial["a2"] = count
                    head = pc_name(pc)
                else:
                    head = "init"+key
                init.append(f"{sel} by "+cat([head,*data_block(ABI,initial)]))
        self.pre.append(self.lookup(starts))
        self.pre.append(self.lookup(
            [f"hex {byte(ord(HEX[i//16]))} {byte(ord(HEX[i%16]))} by {byte(i)}" for i in range(256)]))
        # Once the separator is encountered, tag the following bytes as the second bank.
        change = self.one("@ma0","@ma1")
        self.pre.append(self.lookup([f"[sep @ma1] @ma0' lookup {change}"]))
        self.pre.append(self.lookup([f"sep by {byte(0)}",f"end by {byte(0,'a1')}"]))
        self.pre.append(self.lookup(init))
        self.add_clock({".":1,"~":BLOCK})
        setup = []
        for key in ENTRY:
            if key in "CM":
                continue
            before = "init"+key
            calls = self.load(before,"a0","a0",pc_name(self.start[key]), init=True)
            setup.append(f"{before}' "+cat("lookup "+c for c in calls))
        self.pre.append(self.lookup(setup))

    def memory(self, reg):
        orig = [byte(i,reg) for i in range(256)]
        active = ["sel"+g for g in orig]
        self.marks.extend(orig+active)
        self.define("m"+reg,orig)
        self.define("sel"+reg,active)
        for j in range(2):
            for n in range(16):
                self.define(f"mem{reg}_{j}_{n}",[g for i,g in enumerate(active) if field(i,j)==n])

    def load(self, before, dest, reg, after, init=False):
        """Select the actual byte indexed by a live pointer and copy its two nibbles."""
        active,bank = "@sel"+reg, "@m"+reg
        select = self.one(bank,active)
        clear = self.one(active,bank)
        def pick(i):
            return self.lookup(["@Run' "+(bank+"' ")*i+bank+"' lookup "+select], "["+bank+" fuel]")
        if init:
            address = pick(0)
        else:
            high = cat(cls(slots(reg,digits=[field(WINDOW[reg],i)])) for i in range(1,16))
            address = self.lookup(
                [f"{before}' lookup {pick(n)} {cls(slots(reg,digits=[n]))} {high}" for n in range(16)],
                "@R"+reg)
        copy = [self.const(dest,0)]
        for j in range(2):
            rules = []
            for i in range(16):
                out = self.sequence(dest, [None]*j+[self.put(dest,i)])
                rules.append(f"@Run' lookup {out} @mem{reg}_{j}_{i}")
            copy.append(self.lookup(rules, "["+active+" fuel]"))
        copy.append(self.lookup([f"@Run' {active}' lookup {clear}"],active))
        copy.append(self.one(before,after))
        transfer = self.lookup([f"{before}' "+cat("lookup "+c for c in copy)])
        # No matching byte or an out-of-window pointer is an explicit error.
        return [address, self.lookup([f"{before}' lookup {transfer} {active}"],active),
                self.one(before,"fault")]

    def display(self):
        # Keep the complete a0 in the stream. Only its low byte is typeset.
        rows = []
        for value in range(256):
            name = f"result{value:02x}"
            self.labels[name] = f"RET {value:02X}"
            self.names.append(name)
            lo = cls(slots("a0",digits=[value%16]))
            hi = cls(slots("a0",digits=[value//16]))
            rows.append(f"ready' lookup {self.one('ready',name)} {lo} {hi}")
        self.post.append(self.lookup(rows, "@Ra0"))

    def emit(self, ins):
        x = exec_name(ins.pc)
        nxt = pc_name(ins.next)
        op,r,a,b,k = ins.op,ins.rd,ins.rs,ins.rt,ins.imm
        actions = []
        if op == "jal":
            assert r=="zero"
            nxt = pc_name(ins.dest)
        elif op == "jalr":
            assert r=="zero" and a=="ra" and k==0
            return [self.check("ra",RETURN,x,"ready"),self.one(x,"fault")]
        elif op in ("addi","addiw","ori","andi"):
            if a == "zero":
                assert op in ("addi","addiw")
                actions.append(self.const(r,k))
            else:
                if r != a:
                    actions.append(self.move(r,a))
                if op in ("addi","addiw"):
                    actions.append(self.add(r,k,op=="addiw"))
                else:
                    actions.append(self.unary(r,k,int.__or__ if op=="ori" else int.__and__))
        elif op == "sltiu":
            actions.append(self.const("tmp",k))
            actions.extend(self.cmp_branch("bltu",a,"tmp",x,"isLt","isGe"))
            actions.append(self.lookup(
                [f"{s}' lookup {self.const(r,n)} lookup {self.one(s,nxt)}"
                 for n,s in enumerate(("isGe","isLt"))]))
            return actions
        elif op == "lbu":
            assert k==0 and a in WINDOW
            return self.load(x,r,a,nxt)
        elif op == "subw":
            if a!=r:
                actions.append(self.move(r,a))
            actions.extend(self.subw(r,b))
        elif op in ("bne","beq","bgeu"):
            return self.cmp_branch(op,a,b,x,pc_name(ins.dest),nxt)
        else:
            raise ValueError(ins)
        assert nxt in self.pc
        return [*actions,self.one(x,nxt)]


def build(path=FONT):
    return Musl().build(path,"Alpine Libc Lab")


if __name__ == "__main__":
    print(build())
