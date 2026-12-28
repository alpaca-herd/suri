"""The same ruler for smaller systems: instructions from reset until a prompt answers.

Build-side measurement only, like exp12. Each system boots in QEMU with the counting
plugin of tests/bootcount.c. Commands are typed as soon as the prompt is visible.

ELKS is the published floppy image. The minimal Linux is 7.3.9 for riscv64, built from
allnoconfig plus data/minlinux-riscv64.config, with the official Alpine busybox as its shell.
"""
from concurrent.futures import ThreadPoolExecutor
import os
import re
import selectors
import subprocess
import sys
import threading
import time

import paths  # noqa: F401
from alpine import CACHE
from engine import RESULTS, ROOT, digest, save_json
from exp12_demand import FIELDS, PROMPT, initramfs, qemu

OS = CACHE / "os"
WORK = CACHE / "boot"
PLUGIN = WORK / "bootcount2.so"


def total(row):
    return sum(row[k] for k in ("firmware", "early", "kernel", "user"))


def numbers(line):
    kind, name, value, *nums = line.split()
    return kind, name, int(value), dict(zip(FIELDS, map(int, nums), strict=True))


def riscv(name, args, prompt, commands, mb):
    """Linux talks through the firmware console, which ends in the virt machine's UART."""
    trace = WORK / f"{name}.trace"
    exe, search = qemu()
    cmd = [exe, *search, "-M", "virt", "-smp", "1", "-m", str(mb), "-display", "none", "-monitor", "none",
           "-serial", "stdio", "-no-reboot", "-accel", "tcg,thread=single", "-icount", "shift=0,sleep=off",
           "-seed", "1", "-rtc", "base=2026-01-01T00:00:00,clock=vm", *args,
           "-plugin", f"{PLUGIN},out={trace},mb={mb}"]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    seen, start = bytearray(), time.monotonic()
    sel = selectors.DefaultSelector()
    sel.register(proc.stdout, selectors.EVENT_READ)
    try:
        for n in range(1, len(commands) + 2):
            while seen.count(prompt) < n:
                if time.monotonic() - start > 100 or not sel.select(30):
                    raise TimeoutError(f"{name}: no prompt {n}: {bytes(seen[-500:])}")
                block = os.read(proc.stdout.fileno(), 65536)
                if not block:
                    raise RuntimeError(f"{name}: ended early: {bytes(seen[-800:])}")
                seen.extend(block)
            if n <= len(commands):
                proc.stdin.write(commands[n - 1].encode() + b"\n")
                proc.stdin.flush()
    finally:
        proc.terminate()  # the plugin flushes its trace on exit
        proc.wait(20)
    text, rows = bytearray(), []
    for line in trace.read_text().splitlines():
        if line.startswith("C "):
            _, _, value, row = numbers(line)
            text.append(value)
            rows.append(row)
    ends = [m.end() - 1 for m in re.finditer(re.escape(prompt), text)]
    return bytes(text), [rows[i] for i in ends], [rows[i + 1] for i in ends[:-1]]


class Screen:
    """The 80x25 text page, rebuilt from the guest's own writes to video memory."""
    def __init__(self):
        self.cells = bytearray(b" " * 0x8000)

    def write(self, at, value):
        if value & 0x10000:
            self.cells[at:at + 2] = (value & 0xffff).to_bytes(2, "little")
        else:
            self.cells[at] = value

    def text(self):
        return bytes(self.cells[0:4000:2]).replace(b"\0", b" ")


def pc(name, image, keys):
    """ELKS uses the VGA text screen and a PC keyboard."""
    fifo = WORK / f"{name}.fifo"
    fifo.unlink(missing_ok=True)
    os.mkfifo(fifo)
    cmd = ["qemu-system-i386", "-M", "pc", "-m", "1", "-display", "none", "-serial", "none", "-monitor", "stdio",
           "-no-reboot", "-accel", "tcg,thread=single", "-icount", "shift=0,sleep=off", "-net", "none",
           "-rtc", "base=2026-01-01T00:00:00,clock=vm", "-boot", "a",
           "-drive", f"file={image},format=raw,if=floppy,snapshot=on",
           "-plugin", f"{PLUGIN},out={fifo},mb=1,vga=1"]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    screen, marks, stage = Screen(), [], 0
    watchdog = threading.Timer(110, proc.kill)
    watchdog.start()
    try:
        with fifo.open() as rows:
            for line in rows:
                if not line.startswith("V "):
                    continue
                _, at, value, row = numbers(line)
                screen.write(int(at), value)
                want, typed = keys[stage]
                if screen.text().count(want) and (stage == 0 or screen.text().split(keys[stage - 1][0])[-1].count(want)):
                    marks.append((want.decode(), row))
                    stage += 1
                    if stage == len(keys):
                        break
                    for c in typed:
                        proc.stdin.write(f"sendkey {dict([(chr(10), 'ret'), (' ', 'spc'), ('/', 'slash')]).get(c, c)}\n".encode())
                    proc.stdin.flush()
    finally:
        watchdog.cancel()
        proc.kill()
        proc.wait()
        fifo.unlink()
    return screen, marks


def report(name, first, extra):
    print(f"{name}: prompt after {total(first):,} instructions, {first['words_written'] * 8 / 1024:.0f} KiB written; {extra}",
          flush=True)


def minlinux():
    """The fewest instructions of a real Linux that still runs the official shell."""
    image, cpio = CACHE / "minlinux/out/arch/riscv/boot/Image", WORK / "minlinux.cpio"
    cpio.write_bytes(initramfs("few", b"#!/bin/sh\nPS1='alpine# ' exec /bin/sh -i\n"))
    commands = ["cat /etc/alpine-release", "echo $((6*7))"]
    text, prompts, typed = riscv("minlinux", ["-kernel", str(image), "-initrd", str(cpio), "-append", "console=hvc0 nokaslr"], PROMPT, commands, 64)
    linux = lambda row: total(row) - row["firmware"]
    costs = {c: linux(b) - linux(a) for c, a, b in zip(commands, typed, prompts[1:])}
    print(f"minimal Linux: prompt after {linux(prompts[0]):,} instructions outside the firmware; {costs}", flush=True)
    return dict(boot=prompts[0], outside_firmware=linux(prompts[0]), commands=costs, image_bytes=image.stat().st_size, image_sha256=digest(image))


def elks():
    image = OS / "elks/fd1440-minix.img"
    screen, marks = pc("elks", image, [(b"login:", "root\n"), (b"# ", "echo hi\n"), (b"hi ", "")])
    out = {want: total(row) - row["firmware"] for want, row in marks}
    report("ELKS", marks[0][1], f"outside BIOS {out}")
    print(screen.text()[:1200].decode("latin1"))
    return dict(boot=marks[0][1], outside_bios=out, image_sha256=digest(image))


def main():
    jobs = {"minimal Linux 7.3.9": minlinux, "ELKS 0.9.2": elks}
    chosen = {k: f for k, f in jobs.items() if not sys.argv[1:] or any(a in k for a in sys.argv[1:])}
    with ThreadPoolExecutor(3) as pool:
        futures = {k: pool.submit(f) for k, f in chosen.items()}
        results = {}
        for k, f in futures.items():
            try:
                results[k] = f.result()
            except Exception as e:  # report every candidate, then fail
                print(k, "FAILED", type(e).__name__, str(e)[:900])
    if len(results) == len(jobs):
        save_json(RESULTS / "exp14_candidates.json", dict(
            instrument=[digest(ROOT / "tests" / f) for f in ("bootcount.c", "lru.h")], systems=results))


if __name__ == "__main__":
    main()
