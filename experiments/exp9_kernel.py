"""Independent architectural comparison of Linux entry GSUB with the original bytes."""
from dataclasses import replace
from pathlib import Path
import tempfile

from unicorn import Uc, UC_ARCH_RISCV, UC_MODE_RISCV64, UC_HOOK_MEM_WRITE, __version__ as uc_version
import unicorn.riscv_const as rv

import paths  # noqa: F401
from alpine import fixture, FIXTURE
from engine import Engine, RESULTS, save_json, version, digest
from linux_entry import (HOT, COLD, DTB, BASE, FONT, INITIAL_CSR, OFF, decode, build,
                         text_for, kernel, pc_name)

START, END = BASE + OFF["__bss_start"], BASE + OFF["__bss_stop"]
TARGET = BASE + OFF["setup_vm"]
HART_ADDR = BASE + OFF["boot_cpu_hartid"]
REG = {reg:getattr(rv,"UC_RISCV_REG_"+reg.upper()) for reg in HOT+COLD
       if reg not in ("storeAddr","storeData","limit","jump")}
TOTAL = 16 + 3*((END-START)//8) + 14


def vm(hart, code=None):
    # The oracle executes raw little-endian RV64 bytes, with no GSUB IR.
    u = Uc(UC_ARCH_RISCV,UC_MODE_RISCV64)
    u.mem_map(BASE,0x2000000)
    for seg in fixture()["linux"]["ranges"]:
        u.mem_write(BASE+seg["offset"],bytes.fromhex(seg["bytes"]))
    for ins in code or []:
        u.mem_write(ins.pc,ins.raw.to_bytes(ins.size,"little"))
    u.mem_write(START,b"\xa5"*(END-START))
    u.reg_write(REG["a0"],hart)
    u.reg_write(REG["a1"],DTB)
    for reg,val in INITIAL_CSR.items():
        u.reg_write(REG[reg],val)
    u.reg_write(rv.UC_RISCV_REG_PC,BASE)
    return u


def oracle(hart, stops):
    u = vm(hart)
    cursor, overlay, count = START, (0,0), 0

    def on_write(u, access, addr, size, value, data):
        nonlocal cursor, overlay, count
        assert size == 8
        if addr == cursor and addr < END:
            assert value == 0
            cursor += 8
        else:
            assert cursor == END and addr == HART_ADDR and value == hart and overlay == (0,0)
            overlay = addr, value
        count += 1

    u.hook_add(UC_HOOK_MEM_WRITE, on_write)
    last = 0
    for step in stops:
        if step > last:
            u.emu_start(u.reg_read(rv.UC_RISCV_REG_PC),TARGET,count=step-last)
        last = step
        pc = u.reg_read(rv.UC_RISCV_REG_PC)
        registers = {r:u.reg_read(i) for r,i in REG.items()}
        assert (pc==TARGET) == (step==TOTAL)
        expected = dict(**registers, limit=cursor, storeAddr=overlay[0], storeData=overlay[1],
                        jump=pc if pc==TARGET else 0, remaining=0, pc=pc,
                        head="finish" if pc==TARGET else pc_name(pc))
        yield step, expected
    if stops[-1] == TOTAL:
        assert count == (END-START)//8+1 and cursor == END and overlay == (HART_ADDR,hart)
        image = bytearray(END-START)
        image[HART_ADDR-START:HART_ADDR-START+8] = hart.to_bytes(8,"little")
        assert u.mem_read(START,END-START) == image


def compare(font, n, expected, hart):
    text = text_for(n,hart,block=8)
    result = font.shape(text)
    actual = decode(result.require())
    assert actual == expected, (n, {k:(v,expected[k]) for k,v in actual.items() if v!=expected[k]})
    if n == TOTAL:
        assert f"hart{hart}" in result.names
    return dict(steps=n, hart=hart, chars=len(text), pc=f"{actual['pc']:#x}",
                a3=f"{actual['a3']:#x}", cleared_bytes=actual["limit"]-START, state=actual["head"])


def mutations():
    # Changing a store's producer is intentionally not compensated by our memory adapter.
    # Also check that an incorrect computed jump target cannot produce the completion mark.
    original = kernel()
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "fault.ttf"
        bad = [replace(i,imm=16) if i.pc==BASE+0x1130 else i for i in original]
        build(path, code=bad)
        with Engine(path) as font:
            r = font.shape(text_for(22,7,8)).require()
            assert r[0] == "fault" and "finish" not in r
        # A small loop that visits the exact same branch instruction and exits after two stores.
        from rv64 import decode as decode_insn
        code = list(original)
        for idx,i in enumerate(code):
            if i.pc==BASE+0x1120:
                code[idx]=decode_insn(i.pc,(i.raw&0xfff) | (0x1e4d<<12),4)
            if i.pc==BASE+0x1124:
                off = START+16-(BASE+0x1120+0x1e4d000)
                code[idx]=decode_insn(i.pc,(i.raw&0xfffff) | ((off&0xfff)<<20),4)
        build(path,code=code)
        with Engine(path) as font:
            u = vm(3,code)
            u.emu_start(BASE,TARGET,count=100)
            assert u.reg_read(rv.UC_RISCV_REG_PC) == TARGET
            for i in (35,36):
                actual = decode(font.shape(text_for(i,3,8)).require())
                assert actual["limit"] == START+16
                assert (actual["head"]=="finish") == (i==36)
            assert actual["pc"]==TARGET
            assert all(actual[r]==u.reg_read(idx) for r,idx in REG.items())
        code[-1]=replace(code[-1],imm=code[-1].imm+4)
        build(path,code=code)
        with Engine(path) as font:
            assert font.shape(text_for(36,3,8)).require()[0] == "fault"
    return {"broken_store_stride":"fault","computed_jump_plus_4":"fault",
            "different_loop_bound":{"stores":2,"steps":36,"reference":"Unicorn"}}


def main():
    build()
    samples = []
    with Engine(FONT) as font:
        # Check every static operation, carry boundaries and late stages. Each sample
        # shapes from byte zero; there is no resubmission of a previous glyph buffer.
        stops = [*range(23), 31,32,33, 16+3*32, 16+3*512, 16+3*8192, TOTAL-17,
                 TOTAL-16,TOTAL-15,TOTAL-14,TOTAL-11,TOTAL-1,TOTAL]
        for n, expected in oracle(7,stops):
            samples.append(compare(font,n,expected,7))
            if n>2000:
                print("matched",n,expected["head"],flush=True)
        for n, zero in oracle(0,[TOTAL]):
            samples.append(compare(font,n,zero,0))
        assert zero["storeData"] == 0 and expected["storeData"] == 7
        assert font.shape(text_for(25,0,8), calt=False).require()[0] == "entry"
        meta = dict(font=FONT.name, sha256=font.sha, bytes=FONT.stat().st_size, harfbuzz=version,
                    unicorn=uc_version, source_sha256=digest(FIXTURE), guest=fixture()["linux"]["version"],
                    boundary="PC at setup_vm before its first instruction", initial_sstatus=INITIAL_CSR,
                    dtb_pointer_only=hex(DTB), start=hex(BASE), calls=TOTAL, static=len(kernel()),
                    zero_stores=(END-START)//8, span=[hex(START),hex(END)], overlay_at=hex(HART_ADDR),
                    tested_harts=[7,0], sample_checks=len(samples), checks=samples,
                    final_hart7={k:hex(v) if isinstance(v,int) else v for k,v in expected.items()},
                    negative_controls=mutations())
        save_json(RESULTS/"exp9_kernel.json", meta)
        print("exp9:",len(samples),"architectural states,",font.sha)


if __name__ == "__main__":
    main()
