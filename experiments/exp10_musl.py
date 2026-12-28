"""Compare stock GSUB output with Unicorn executing the original Alpine ELF bytes."""
import random
import sys
from unicorn import Uc, UC_ARCH_RISCV, UC_MODE_RISCV64, UC_HOOK_CODE, __version__ as unicorn_version
import unicorn.riscv_const as rv

import paths  # noqa: F401
from alpine import fixture, FIXTURE
from engine import Engine, RESULTS, save_json, version, digest
from musl import ABI, ENTRY, FONT, WINDOW, RETURN, BLOCK, source, state, build


class Reference:
    def __init__(self):
        self.vm = Uc(UC_ARCH_RISCV,UC_MODE_RISCV64)
        self.vm.mem_map(0,0x60000)
        self.functions = fixture()["musl"]["functions"]
        for meta in self.functions.values():
            self.vm.mem_write(meta["address"],bytes.fromhex(meta["bytes"]))
        self.ids = {r:getattr(rv,"UC_RISCV_REG_"+r.upper()) for r in ABI if r!="tmp"}
        self.vm.hook_add(UC_HOOK_CODE,self.on_step)

    def on_step(self, uc, addr, size, data):
        self.steps += 1

    def run(self, key, left, right, length, limit=180):
        entry = self.functions[ENTRY[key]]["address"]
        if key in "CM":
            self.vm.mem_write(WINDOW["a0"],left+b"\0")
            self.vm.mem_write(WINDOW["a1"],right+b"\0")
            args = {**WINDOW,"a2":length}
        else:
            args = {"a0":left[0]}
        args["ra"] = RETURN
        self.steps = 0
        for r,idx in self.ids.items():
            self.vm.reg_write(idx,args.get(r,0))
        if limit:
            self.vm.emu_start(entry,RETURN,count=limit)
            pc = self.vm.reg_read(rv.UC_RISCV_REG_PC)
        else:
            pc = entry
        return pc,{r:self.vm.reg_read(idx) for r,idx in self.ids.items()},self.steps


def check(font, ref, key, left, right=b"", length=0, *, n=None):
    pc, registers, steps = ref.run(key,left,right,length,180 if n is None else n)
    if n is None:
        assert pc == RETURN
        ticks = (steps+BLOCK-1)//BLOCK
        finish = "~"*ticks
        available = ticks*BLOCK
    else:
        finish = "."*n
        available = n
    text = source(key,left,right,length)+finish
    glyphs = font.shape(text).require()
    got = state(glyphs)
    assert all(got[k]==v for k,v in registers.items()), (text,registers,got)
    assert not any(name.startswith("selm") for name in glyphs)
    if key in "CM":
        for bank,seq in [("a0",left),("a1",right)]:
            prefix = f"m{bank}_"
            assert bytes(int(g[-2:],16) for g in glyphs if g.startswith(prefix)) == seq+b"\0"
    result = f"result{got['a0']&255:02x}" if pc==RETURN else f"p{pc:x}"
    assert glyphs[0]==result and available-glyphs.count("fuel")==steps, (text,glyphs[0],result,steps)
    return dict(input=text, function=ENTRY[key], instructions=steps, a0=f"0x{got['a0']:016x}",
                output=glyphs[0])


def main():
    if "--rebuild" in sys.argv:
        build()
    rng = random.Random(20261227)
    ref = Reference()
    with Engine(FONT) as font:
        totals = {}
        samples = []
        for key in ENTRY:
            if key in "CM":
                continue
            for v in range(256):
                result = check(font,ref,key,bytes([v]))
                if v in (65,97) and key in "UL":
                    samples.append(result)
            totals[ENTRY[key]] = 256
        edge = [
            ("M", b"", b"", 0), ("M", b"abc", b"abd", 2), ("M", b"abc", b"abd", 3),
            ("M", b"a\x00b", b"a\x00c", 3), ("M", b"\x00", b"\xff", 1),
            ("M", b"\xff", b"\0", 1), ("C", b"", b"", 0), ("C", b"Alpine", b"Alpine", 0),
            ("C", b"alpine", b"alps", 0), ("C", b"bus", b"busybox", 0),
            ("C", b"hello\0a", b"hello\0b", 0), ("C", b"Z"*15, b"Z"*15, 0),
            ("M", b"X"*15, b"X"*15,15)]
        for k in "CM":
            totals[ENTRY[k]] = 0
        for args in edge:
            samples.append(check(font,ref,*args))
            totals[ENTRY[args[0]]] += 1
        # Bias length and first mismatch toward long equal prefixes; include arbitrary bytes.
        for i in range(512):
            k = "CM"[i%2]
            size = rng.randrange(16)
            split = rng.randrange(size+1)
            left = rng.randbytes(size)
            right = left[:split] + rng.randbytes(size-split)
            check(font,ref,k,left,right,size if k=="M" else 0)
            totals[ENTRY[k]] += 1
        prefix = 0
        for args in [("N",b"9"),("U",b"a"),("L",b"Q"),("C",b"Linux",b"Linx"),
                     ("M",b"alpha",b"alphb",5),("M",b"abc",b"abc",3)]:
            for n in range(check(font,ref,*args)["instructions"]+2):
                check(font,ref,*args,n=n)
                prefix += 1
        invalid = "@C"+"X"*16+"|"+"X"*16+";"+"~"*4
        assert font.shape(invalid).require()[0] == "fault"
        save_json(RESULTS/"exp10_musl.json",dict(
            harfbuzz=version, reference=f"Unicorn {unicorn_version}", source_sha256=digest(FIXTURE),
            font_sha256=font.sha, font_bytes=FONT.stat().st_size, seed=20261227,
            cases=totals, completed=sum(totals.values()), prefix_checks=prefix, samples=samples,
            negative_control=dict(input=invalid, observed="fault")))
        print("exp10:",sum(totals.values()),"calls,",prefix,"prefixes",font.sha)


if __name__ == "__main__":
    main()
