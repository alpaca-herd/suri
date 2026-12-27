"""Stock GSUB from the Alpine kernel entry through the first FDT header probe.

The two GSUB passes share registers. The first executes the real BSS loop
with a small bank. Before the second, 16 seeds expand into the remaining
registers and checked memory words. No host handoff occurs between passes.
"""
import re

from alpine import fixture as alpine_data
from engine import FONTS
from fdt_data import fixture, BOARDS
from linux_entry import Entry, INITIAL_CSR, OFF
from rv64 import BASE, DTB, kernel, instructions, MASK
from wordcode import (Translator, data_block, read_word, pc_name, exec_name,
                      digit, field, cls, cat, slots)

FONT = FONTS / "EarlyBoot.ttf"
FDT = fixture()
START = BASE + OFF["__bss_start"]
END = BASE + OFF["__bss_stop"]
BSS = BASE + 0x112c
PHASE2 = BASE + 0x1136
TARGET = BASE + 0xe35b2a
STACK = BASE + 0x1c03ee0
CHOICES = (0,4,20,24,36)
HEX = "0123456789ABCDEF"
HEADERS = [bytes.fromhex(FDT["devices"][b]["header"]) for b in BOARDS]
COLD = ["t0","sie","sip","scounteren","gp","sstatus"]
HOT = ["a3","a4","limit","s4"]
EXTRA = ["sp","ra","s0","s1","s2","s3","s5","s6","a0","a1","a2","a5","tp","t1",
         "stvec","storeAddr","storeData","jump","tmp"]
# Indirect jumps are selected by the actual runtime address. Unlisted targets trap.
INDIRECT = {0x1164:[0xc079f8], 0xc07a3e:[0xc075d4], 0xc075ee:[0xe335dc],
            0xe35be2:[0xaa0c08], 0xaa0c1e:[0xe35be6],
            0xe34c08:[0xe35b2a], 0xe34c2a:[0xe35b2a],
            0xe34ba2:[0xe34bba,0xe34bce,0xe34bde,0xe34bee,0xe34c20]}


def text_for(header, ticks, hart=0, *, bulk=False, block=8):
    """Densely encode only the homogeneous ticks. The header is supplied verbatim."""
    if len(header) != 40 or not 0 <= hart <= 9 or ticks<0 or block not in (1,7,8):
        raise ValueError("Expected 40 bytes, digit hart, nonnegative ticks, block 1, 7 or 8")
    n, rem = divmod(ticks,block)
    return ("!" if bulk else "@")+str(hart)+{1:".",7:"-",8:"_"}[block]*n+"."*rem+":"+header.hex().upper()


def parts():
    return {seg["name"]:list(instructions(BASE+seg["offset"],seg["bytes"])) for seg in FDT["code"]}


def word(addr):
    return f"w{addr:x}"


def layout():
    """Resolve frame-relative and kernel_map slots, retaining runtime base guards.

    Each function here has one live frame depth. Infer the stack decrement
    from each actual prologue. Duplicate accesses to the same address alias.
    """
    data = {d["name"]:d for d in FDT["data"]}
    kmap = BASE + data["kernel_map"]["offset"]
    assert not any(bytes.fromhex(data["kernel_map"]["bytes"]))
    stack = STACK
    accesses = {}
    for name, code in parts().items():
        if name == "__pi_strlen":
            assert all(i.op not in ("ld","sd") for i in code)
            continue
        sp = next(i for i in code if i.rd=="sp")
        assert sp.op=="addi" and sp.rs=="sp" and sp.imm<0
        top = stack
        stack += sp.imm
        assert stack%16==0
        for i in code:
            if i.op in ("ld","sd"):
                assert i.rs!="s1" or name=="setup_vm"
                base = {"sp":stack,"s0":top,"s1":kmap}[i.rs]
                address = base+i.imm
                assert address%8==0
                if i.rs=="s1":
                    assert kmap<=address<kmap+56
                else:
                    assert stack<=address<top
                accesses[i.pc] = base,address
    return accesses


ACCESS = layout()
MEM = sorted({addr for _,addr in ACCESS.values()})
BANK = HOT+EXTRA+[word(a) for a in MEM]
CODE = kernel()+[i for seq in parts().values() for i in seq]
COUNTS = (END-START)//8
# Equivalence of the optional range operation only holds for this exact loop.
LOOP = [i for i in CODE if BSS<=i.pc<PHASE2]
assert [(i.pc,i.raw) for i in LOOP]==[(BSS,0x6b023),(BSS+4,0x06a1),(BSS+6,0xfee6cde3)]
assert 0<START<END<(1<<63) and START%8==END%8==0
assert FDT["image_sha256"] == alpine_data()["linux"]["image_sha256"]


def state(names):
    head = names[0]
    if head.startswith("p"):
        pc = int(head[1:],16)
    elif head=="finish":
        pc = TARGET
    else:
        raise ValueError("Not a committed state: "+head)
    out = {reg:read_word(names,reg) for reg in BANK+COLD}
    out.update(head=head,pc=pc,remaining=names.count("fuel"))
    if head=="finish":
        out["screen"]="".join(g[-1].upper() for g in names if g.startswith("lcd"))
        assert out["screen"] == f"{out['a0'] & 0xffffffff:08X}"
    return out


class Boot(Entry):
    def __init__(self):
        self.base = BASE
        Translator.__init__(self, [BANK,COLD], CODE, ["passed","bulk"])
        self.labels.update({"finish":"FDT ", "gate":"BAD", "bulk":"FAIL", "passed":"FAIL",
                            "full":"BAD", "fast":"BAD", "tail":"BAD"})
        self.names.append("gate")
        self.cmap = {"@":"full","!":"fast",":":"tail"}
        self.cmap.update({c:f"h{c}" for c in HEX})
        self.marks.extend(["batch","seal"])
        self.define("AllBytes",[f"m{v:02x}" for v in range(256)])
        self.define("Current",[f"sel{v:02x}" for v in range(256)])
        self.marks.extend([f"m{v:02x}" for v in range(256)]+[f"sel{v:02x}" for v in range(256)])
        for j in (0,1):
            for n in range(16):
                self.define(f"bit{j}_{n}",[f"sel{v:02x}" for v in range(256) if field(v,j)==n])
        self.first, self.second = [],[]
        self.initializers()

    def initializers(self):
        select, start, expand = [],[],{}
        for hart in range(10):
            for key in ("full","fast"):
                name = f"{key}{hart}"
                self.names.append(name)
                select.append(f"{key} h{hart} by {name}")
                group = ["gate"] + (["batch"] if key=="fast" else [])
                for j in range(16):
                    seed = f"seed{j}_{hart if j==0 else 0}"
                    group.extend([digit(reg,field(START if reg=="limit" else 0,j)) for reg in HOT])
                    group.append(seed)
                    # These registers are not needed by the entry prologue.
                    initial = {"a0":hart,"a1":DTB}
                    expand[seed] = cat(digit(reg,field(initial.get(reg,0),j)) for reg in BANK[len(HOT):])
                start.append(name+" by "+cat(group))
        self.marks.extend(expand)
        self.first.append(self.lookup(select))
        self.first.append(self.lookup([f"h{HEX[v//16]} h{HEX[v%16]} by m{v:02x}" for v in range(256)]))
        start.append("tail by "+cat([*data_block(COLD,INITIAL_CSR),"seal"]))
        self.first.append(self.lookup(start))
        self.add_clock({".":1,"-":7,"_":8})
        self.first.extend(self.pre)
        self.first.append(self.lookup([
            "gate' lookup "+self.one("gate","invalid")+" seal"+" @AllBytes"*41,
            "gate' lookup "+self.one("gate",pc_name(BASE))+" seal"+" @AllBytes"*40
        ],"[seal @AllBytes]"))
        self.expansion = [seed+" by "+values for seed,values in expand.items()]

    def guard(self, reg, value, x):
        return [self.check(reg,value,x,"passed"),self.one(x,"fault"),self.one("passed",x)]

    def branch_targets(self, ins, x):
        ops = [self.move("jump",ins.rs),self.add("jump",ins.imm),
               self.unary("jump",MASK-1,int.__and__)]
        if ins.rd!="zero":
            ops.append(self.const(ins.rd,ins.next))
        for addr in INDIRECT[ins.pc-BASE]:
            target = BASE+addr
            dest = "ready" if target==TARGET else pc_name(target)
            assert dest=="ready" or dest in self.pc
            ops.append(self.check("jump",target,x,dest))
        ops.append(self.one(x,"fault"))
        return ops

    def range_or_store(self, ins):
        # Optional fast profile. The ordinary @ path uses all three loop PCs.
        x = exec_name(ins.pc)
        fast = [*self.guard("a3",START,"bulk"), *self.guard("a4",END,"bulk"),
                *self.guard("limit",START,"bulk"), self.move("limit","a4"),
                self.move("a3","a4"), self.one("bulk",pc_name(PHASE2))]
        batch = self.lookup([f"bulk' "+cat("lookup "+a for a in fast)])
        step = self.lookup([f"{x}' "+cat("lookup "+a for a in super().emit(ins))])
        choose = self.lookup([f"{x}' lookup {self.one(x,'bulk')} batch"], "[batch @Ra3]")
        return [choose,batch,step]

    def arithmetic(self, x, y, subtract):
        """64-bit ripple carry/borrow, little endian. x and y may be in either order."""
        def group(carry):
            def at(v,i):
                raw = v-i-carry if subtract else v+i+carry
                return digit(x,raw&15,"c" if not 0<=raw<16 else "n")
            return self.at_pair(x,y,lambda i:self.map(x,lambda v:at(v,i)))
        first, carried = group(0),group(1)
        follow = self.lookup([f"@C{x} @R{y} @R{x}' lookup {carried}",
                              f"@R{x}' lookup {first}"],self.both(x,y))
        return self.pair(x,y,[first]+[follow]*15)

    def shift_word(self, x, count):
        """SLLIW at nibble-aligned distances. High nibbles are sign-extended."""
        assert count%4==0 and 0<count<32
        n = count//4
        # Copy into tmp first so later destinations can still see old digits.
        assert self.earlier(x,"tmp")
        rules = []
        for d in range(16):
            previous = [cls(slots("tmp",digits=[d]))]+[f"@R{x} @Rtmp"]*(n-1)
            rules.append(cat(previous)+f" @R{x}' lookup {self.put(x,d)}")
        shift = self.lookup(rules,self.both(x,"tmp"))
        return [self.move("tmp",x),self.sequence(x,[self.put(x,0)]*n+[shift]*(8-n)+[self.extend(x)]*8)]

    def rom_load(self, reg, dest, offset, x, nxt):
        read = next(d for d in FDT["data"] if d["name"]=="chosen")
        ops = []
        for i,value in enumerate(bytes.fromhex(read["bytes"])):
            at = BASE+read["offset"]+i-offset
            action = self.lookup([f"passed' lookup {self.const(dest,value)} lookup {self.one('passed',nxt)}"])
            ops += [self.check(reg,at,x,"passed"),action]
        return [*ops,self.one(x,"fault")]

    def byte_load(self, reg, dest, offset, x, nxt):
        # The address is live. A selected byte glyph carries the two source nibbles.
        # Apply the two writes after selection, including when rd==rs.
        select = self.one("@AllBytes","@Current")
        clear = self.one("@Current","@AllBytes")
        select_rows = []
        for at in CHOICES:
            pick = self.lookup(["@Run' "+"@AllBytes' "*(at+offset)+"@AllBytes' lookup "+select],
                               "@AllBytes")
            address = cat(cls(slots(reg,digits=[field(DTB+at,i)])) for i in range(16))
            select_rows.append(f"{x}' lookup {pick} {address}")
        op = self.lookup(select_rows,"@R"+reg)
        copy = [self.const(dest,0)]
        for j in range(2):
            sub = [self.sequence(dest,[None]*j+[self.put(dest,n)]) for n in range(16)]
            copy.append(self.lookup([f"@Run' lookup {sub[n]} @bit{j}_{n}" for n in range(16)],"@Current"))
        copy.extend([self.lookup([f"@Run' @Current' lookup {clear}"],"@Current"),
                     self.one(x,nxt)])
        transfer = self.lookup([f"{x}' "+cat("lookup "+a for a in copy)])
        return [op,self.lookup([f"{x}' lookup {transfer} @Current"],"@Current"),self.one(x,"fault")]

    def emit(self, ins):
        x = exec_name(ins.pc)
        nxt = pc_name(ins.next)
        op, r, a, b, imm = ins.op,ins.rd,ins.rs,ins.rt,ins.imm
        ops = []
        if ins.pc==BSS:
            return self.range_or_store(ins)
        if op=="jalr":
            return self.branch_targets(ins,x)
        if ins.pc in ACCESS:
            base,address = ACCESS[ins.pc]
            ops.extend(self.guard(a,base,x))
            cell = word(address)
            ops.append(self.move(cell,b) if op=="sd" else self.move(r,cell))
        elif op=="lbu":
            if a=="t1":
                return self.rom_load(a,r,imm,x,nxt)
            assert a=="a0"
            return self.byte_load(a,r,imm,x,nxt)
        elif op=="addi" and r=="zero":
            assert a=="zero" and not imm
        elif op in ("add","sub","or"):
            if r==b:
                ops.append(self.move("tmp",b))
                b = "tmp"
            if r!=a:
                ops.append(self.move(r,a))
            ops.append(self.binary(r,b,int.__or__) if op=="or" else self.arithmetic(r,b,op=="sub"))
        elif op=="slliw":
            assert a==r
            ops.extend(self.shift_word(r,imm))
        elif op in ("andi","xori"):
            if r!=a:
                ops.append(self.move(r,a))
            ops.append(self.unary(r,imm,int.__and__ if op=="andi" else int.__xor__))
        else:
            return super().emit(ins)
        assert nxt in self.pc
        return [*ops,self.one(x,nxt)]

    def display(self):
        # Eight independent cells show a0 in conventional big-endian hex order.
        cells = [f"blank{j}" for j in reversed(range(8))]
        self.marks.extend(cells)
        self.post.append(self.one("ready",cat(["ready",*cells])))
        buffered = [f"pending{n:x}" for n in range(16)]
        visible = [f"lcd{n:x}" for n in range(16)]
        self.marks.extend(buffered)
        self.names.extend(visible)
        self.labels.update(zip(visible,HEX))
        for j in range(8):
            rows = []
            for n in range(16):
                put = self.one(f"blank{j}",buffered[n])
                action = self.lookup([f"ready' blank{j}' lookup {put}"],f"[blank{j}]")
                rows.append(f"ready' lookup {action} "+"@Ra0 "*j+cls(slots("a0",digits=[n])))
            # Leave all previously rendered cells transparent until publication.
            self.post.append(self.lookup(rows,"@Ra0"))
        # The visible base glyphs would block the following filters. Temporarily
        # use mark glyphs and publish their outlines only after all digits are copied.
        self.post.append(self.one(cls(buffered),cls(visible)))

    def driver(self, name, subset):
        pcs = self.define(name+"PC",[pc_name(i.pc) for i in subset])
        self.lookup([f"{pc_name(i.pc)} fuel by {exec_name(i.pc)}" for i in subset],"@Fuel",name+"Tick")
        self.lookup([f"{exec_name(i.pc)}' "+cat("lookup "+a for a in self.dispatch[exec_name(i.pc)])
                     for i in subset],name=name+"Execute")
        self.lookup([f"{pcs}' lookup {name}Tick lookup {name}Execute"],name=name+"Cycle")
        return self.lookup([f"{pcs}' lookup {name}Cycle"],name=name+"Drive")

    def source(self):
        for ins in self.code:
            self.dispatch[exec_name(ins.pc)] = self.emit(ins)
        self.first.append(self.driver("Early",[i for i in self.code if i.pc<PHASE2]))
        # HarfBuzz applies top-level lookups in LookupList order, irrespective of
        # textual feature ordering. Define this lookup only AFTER the early pass.
        self.second.append(self.lookup(self.expansion))
        self.second.append(self.driver("Late",[i for i in self.code if i.pc>=PHASE2]))
        self.display()
        self.post.append(self.one("ready","finish"))
        top = cat(f"lookup {lk};" for lk in [*self.first,*self.second,*self.post])
        src = "\n".join([*self.defs,
            f"table GDEF {{ GlyphClassDef , , {cls(self.marks)}, ; }} GDEF;",
            *self.lookups, f"feature calt {{ {top} }} calt;", ""])
        return re.sub(r"(?m)^lookup (\w+) \{",r"lookup \1 useExtension {",src)


def build(path=FONT):
    return Boot().build(path,"Early Boot")


if __name__=="__main__":
    print(build())
