"""Validate two-phase EarlyBoot against the unmodified kernel bytes.

Unicorn executes every instruction, even when the font uses its optional
range-clear operation. The oracle does not execute IR or consume GSUB results.
"""
from collections import Counter
from hashlib import sha256
import random
import sys

from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE, __version__ as uc_version
import unicorn.riscv_const as rv

import paths  # noqa: F401
from alpine import FIXTURE as ENTRY_FIXTURE
from boot_fdt import (FONT, CODE, BANK, COLD, FDT, CHOICES, HEADERS, BOARDS, MEM,
                      BASE, START, END, BSS, PHASE2, TARGET, COUNTS, DTB, OFF, STACK,
                      word, text_for, build, state)
from engine import Engine, RESULTS, digest, save_json, version
from exp9_kernel import vm, HART_ADDR
from fdt_data import FIXTURE
from rv64 import REGS, MASK, CSR, sx

REAL = {reg:getattr(rv,"UC_RISCV_REG_"+reg.upper()) for reg in BANK+COLD
        if reg in REGS or reg in CSR.values()}
PC = rv.UC_RISCV_REG_PC
SKIP = 3*COUNTS-1
SETUP = BASE+OFF["setup_vm"]
SENTINEL = (0xa5,)*8


def oracle(hart, header):
    """Snapshots of the real CPU at each instruction except within the BSS loop."""
    u = vm(hart)
    for chunk in FDT["code"]+FDT["data"]:
        u.mem_write(BASE+chunk["offset"],bytes.fromhex(chunk["bytes"]))
    u.mem_map(DTB,0x1000)
    u.mem_write(DTB,header)
    reads, writes = [], []
    code_counts = Counter()
    def observe_mem(u, kind, address, size, value, mode):
        mode.append((address,size))
    def count(u, pc, length, userdata):
        code_counts[pc] += 1
    u.hook_add(UC_HOOK_CODE,count)
    u.hook_add(UC_HOOK_MEM_READ,observe_mem,reads)
    u.hook_add(UC_HOOK_MEM_WRITE,observe_mem,writes)
    n = 0
    snapshots = []
    while True:
        pc = u.reg_read(PC)
        # Read all general/CSR registers modeled by this fragment, plus all slots.
        if pc==PHASE2:
            assert len(writes)==COUNTS
            assert all(a==START+8*i and size==8 for i,(a,size) in enumerate(writes))
            assert not any(u.mem_read(START,END-START))
        registers = {reg:u.reg_read(index) for reg,index in REAL.items()}
        slots = {word(a):int.from_bytes(u.mem_read(a,8),"little") for a in MEM}
        snapshots.append(dict(pc=pc,**registers,**slots,
                              limit=END if n>=17 else START,
                              storeAddr=HART_ADDR if len(writes)>COUNTS else 0,
                              storeData=int.from_bytes(u.mem_read(HART_ADDR,8),"little")
                                        if len(writes)>COUNTS else 0))
        if pc==TARGET:
            break
        assert n<512,hex(pc)
        if pc==BSS:
            assert n==16
            u.emu_start(BSS,PHASE2,count=3*COUNTS+1)
            assert u.reg_read(PC)==PHASE2
        else:
            u.emu_start(pc,TARGET,count=1)
        n += 1
    assert sum(code_counts.values())==n+SKIP
    assert snapshots[31]["pc"]==SETUP
    assert writes[COUNTS]==(HART_ADDR,8)
    assert all(size==8 and a in MEM for a,size in writes[COUNTS+1:])
    assert int.from_bytes(u.mem_read(HART_ADDR,8),"little")==hart
    assert min(s["sp"] for s in snapshots if s["sp"])==STACK-384
    addresses = [a-DTB for a,size in reads if DTB<=a<DTB+4096]
    assert all(0<=a<len(header) for a in addresses)
    return snapshots, dict(
        raw_guest_instructions=sum(code_counts.values()),distinct_pcs=len(code_counts),
        font_steps_with_range_clear=n,dtb_byte_offsets=addresses,post_bss_writes=len(writes)-COUNTS,
        doubleword_reads=sum(s==8 for a,s in reads),stack_high_water=384,
        touched_words=len(set(a for a,s in reads+writes[COUNTS+1:] if a in MEM)))


def compare(font, hart, header, ref, n, bulk=True, extra=0):
    raw_n = n if bulk or n<=16 else n+SKIP
    inp = text_for(header,raw_n+extra,hart,bulk=bulk,block=1 if bulk else 7)
    r = font.shape(inp)
    glyphs = r.require()
    result = state(glyphs)
    errs = {k:(hex(result[k]),hex(v)) for k,v in ref.items() if result[k]!=v}
    assert not errs,(n,hex(ref["pc"]),errs)
    done = ref["pc"]==TARGET
    assert r.advance==640*(12 if done else 4)
    assert result["remaining"]==extra and (result["head"]=="finish")==done
    assert all(not g.startswith(("sel","blank","pending")) for g in glyphs)
    if done:
        assert result["jump"]==TARGET and result["screen"]==f"{ref['a0']&0xffffffff:08X}"
    assert bytes(int(g[1:],16) for g in glyphs if g.startswith("m"))==header
    return dict(chars=len(inp),input_sha256=sha256(inp.encode()).hexdigest(),
                screen=result.get("screen","WAIT"),steps=raw_n,remaining=extra,bulk=bulk)


def main():
    if "--rebuild" in sys.argv:
        build()
    samples = []
    prefix = 0
    mutations = []
    with Engine(FONT) as font:
        for i,header in enumerate(HEADERS):
            hart = [7,0,3][i]
            states, counts = oracle(hart,header)
            n = len(states)-1
            assert states[-1]["a0"]==FDT["devices"][BOARDS[i]]["bytes"]
            assert counts["dtb_byte_offsets"]==[a+j for a in (0,20,24,4) for j in (0,1,3,2)]
            for t in (range(n+1) if i==0 else [31,n-1,n]):
                compare(font,hart,header,states[t],t)
                prefix += 1
            exact = compare(font,hart,header,states[-1],n,bulk=False)
            aligned = compare(font,hart,header,states[-1],n,bulk=False,extra=-(n+SKIP)%7) if i==0 else None
            if i==0:
                compare(font,hart,header,states[n-1],n-1,bulk=False)
            samples.append(dict(board=BOARDS[i],hart=hart,**counts,exact=exact,
                                uniform_clock=aligned,final_pc=hex(states[-1]["pc"]),
                                probe_return=states[-1]["a0"],saved_ra=hex(states[-1]["ra"]),
                                saved_sp=hex(states[-1]["sp"])))
            print("verified",BOARDS[i],exact["screen"],flush=True)
        # Distinct data, never recompiled into the font. These cases exercise
        # supported header checks only. No walk of a tree follows the probe.
        rng = random.Random(20261227)
        for offset,number in [(0,0),(20,1),(24,18),(4,0x7fffffff),(4,0x80000000),
                              (4,0x01234567),(4,0),(0,0x2ff20112)]+[
                                  (4,rng.randrange(40,0x7fffffff)) for _ in range(16)]:
            buf = bytearray(HEADERS[0])
            buf[offset:offset+4] = number.to_bytes(4,"big")
            buf = bytes(buf)
            states, counts = oracle(5,buf)
            n = len(states)-1
            info = compare(font,5,buf,states[-1],n,extra=260-n)
            mutations.append(dict(offset=offset,word=f"{number:08x}",result=sx(states[-1]["a0"],64),
                                  observed=info["screen"],count=n))
        example = text_for(HEADERS[0],252,bulk=True,block=1)
        assert font.shape(example,calt=False).require()[0]=="fast"
        for raw in (example[:-2],example+"00",example[:-1]):
            assert font.shape(raw).require()[0] in ("invalid","gate")
        save_json(RESULTS/"exp11_fdt.json",dict(
            harfbuzz=version,unicorn=uc_version,font=FONT.name,sha256=font.sha,bytes=FONT.stat().st_size,
            fixtures=[digest(ENTRY_FIXTURE),digest(FIXTURE)],guest=alpine_version(),
            endpoint="return from __pi_fdt_ro_probe_ to __pi_fdt_path_offset_namelen",
            pc=hex(TARGET),static=len(CODE),bss_stores=COUNTS,guarded_words=len(MEM),
            compared_registers=list(REAL),prefix_checks=prefix,full_prefix_minus_one=True,
            samples=samples,mutated_header_checks=mutations,calt_off="fast",bad_lengths=3))
        print("exp11:",prefix,"accelerated prefixes plus full runs and",len(mutations),"header checks")


def alpine_version():
    from alpine import fixture
    return fixture()["linux"]["version"]


if __name__=="__main__":
    main()
