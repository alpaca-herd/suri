"""AOT translation of an Alpine Linux RV64 kernel fragment, up to setup_vm.

The first bank stays in front of the clock. The second bank is after it.
Only the first bank is touched on the hot path. Memory is a checked interval
of zero stores followed by a single (address,data) overlay. No OS services.
"""
from alpine import fixture
from engine import FONTS
from rv64 import BASE, DTB, MASK, kernel
from wordcode import Translator, cat, cls, digit, slots, pc_name, exec_name, data_block, read_word

FONT = FONTS / "KernelEntry.ttf"
HOT = ["a3","a4","limit","stvec"]
COLD = ["a0","a1","a2","ra","gp","s4","tp","sp","t0","scounteren","sie","sip",
        "sstatus","storeAddr","storeData","jump"]
CLOCKS = {".":1, "-":4, "_":8, "+":16, "~":64, "^":256}
INITIAL_CSR = {"sstatus":0x2000}
OFF = fixture()["linux"]["offsets"]


def text_for(n, hart=0, block=64):
    assert n >= 0 and 0 <= hart <= 9
    ticks = ""
    for symbol, amount in reversed(CLOCKS.items()):
        if amount <= block:
            digit_count,n = divmod(n,amount)
            ticks += symbol * digit_count
    return "K"+ticks+str(hart)


def decode(names):
    outcome = names[0]
    # Recover the exact low nibble exposed to the user by the final print operation.
    restore = [digit("storeData", int(g[-1],16)) if g.startswith("hart") else g for g in names]
    result = {reg:read_word(restore,reg) for reg in HOT+COLD}
    result["remaining"] = names.count("fuel")
    result["head"] = outcome
    result["pc"] = int(outcome[1:],16) if outcome.startswith("p") else result["jump"]
    return result


class Entry(Translator):
    def __init__(self, base=BASE, code=None):
        self.base = base
        super().__init__([HOT,COLD], code or kernel(base))
        self.labels["finish"] = "CALL "
        self.cmap["K"] = "entry"
        # The mapped device is empty at boot: [__bss_start, limit) has length zero.
        active = data_block(HOT, {"limit":base + OFF["__bss_start"]})
        init = ["entry by "+cat([pc_name(base), *active])]
        for hart in range(10):
            self.cmap[str(hart)] = f"args{hart}"
            cold = data_block(COLD, {"a0":hart,"a1":DTB, **INITIAL_CSR})
            init.append(f"args{hart} by "+cat(cold))
        self.pre.append(self.lookup(init))
        self.add_clock(CLOCKS)

    def display(self):
        # Read the stored value, not the original hart input.
        for n in range(16):
            self.names.append(f"hart{n:x}")
            self.labels[f"hart{n:x}"] = f"{n:X}"
        select = self.one("@RstoreData", cls([f"hart{n:x}" for n in range(16)]*4))
        self.post.append(self.lookup([f"ready' @RstoreData' lookup {select}"], "@RstoreData"))

    def emit(self, ins):
        x = exec_name(ins.pc)
        nxt = pc_name(ins.next)
        op, r, a, b, k = ins.op, ins.rd, ins.rs, ins.rt, ins.imm
        ops = []
        if op == "jal":
            if r != "zero":
                ops.append(self.const(r,ins.next))
            nxt = pc_name(ins.dest)
        elif op == "jalr":
            assert r == a == "ra"
            # Evaluate the target from the old register BEFORE updating the link.
            ops += [self.move("jump",a), self.add("jump",k),
                    self.unary("jump", MASK-1, int.__and__), self.const(r,ins.next)]
            ops += [self.check("jump",self.base+OFF["setup_vm"],x,"ready"),self.one(x,"fault")]
            return ops
        elif op == "auipc":
            ops.append(self.const(r,ins.pc+k))
        elif op == "lui":
            ops.append(self.const(r,k))
        elif op in ("addi","addiw"):
            if a == "zero":
                ops.append(self.const(r,k))
            else:
                if r != a:
                    ops.append(self.move(r,a))
                if k or op == "addiw":
                    ops.append(self.add(r,k,op == "addiw"))
        elif op == "csrw":
            ops.append(self.const(r,0) if a=="zero" else self.move(r,a))
        elif op == "csrc":
            ops.append(self.binary(r,a,lambda v,t:v & ~t))
        elif op in ("blt","bge","beq","bne","bltu","bgeu"):
            return self.cmp_branch(op,a,b,x,pc_name(ins.dest),nxt)
        elif op == "sd" and b == "zero":
            assert k == 0 and a == "a3"
            # Store only at the first unwritten aligned address. Any discontinuity
            # traps. Include fuel in the filter to bound the no-mismatch search.
            ops.append(self.tag_cmp(a,"limit",False))
            reject = self.one(x,"fault")
            ops.append(self.lookup([f"{x}' lookup {reject} [@LTa3 @GTa3]"],
                                   "[@LTa3 @GTa3 fuel]"))
            ops.append(self.add("limit",8))
        elif op == "sd":
            assert a=="a2" and b=="a0" and k==0
            ops += [self.move("storeAddr",a),self.move("storeData",b)]
        else:
            raise ValueError(ins)
        if nxt not in self.pc:
            raise ValueError(f"Out-of-scope PC: {ins}")
        return [*ops,self.one(x,nxt)]


def build(path=FONT, **kwargs):
    return Entry(**kwargs).build(path,"Kernel Entry")


if __name__ == "__main__":
    print(build())
