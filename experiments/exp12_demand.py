"""How much work does the unmodified Alpine kernel need before a shell answers?

Build-side measurement only. Nothing here is fed to a font. QEMU boots the pinned
official Image with files from the pinned official root filesystem, and a plugin counts
every instruction. This path is LIGHTER than a normal Alpine boot: no boot loader menu,
no module loading, no OpenRC. PID 1 is the distribution's own busybox shell.
"""
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import io
import os
import re
import selectors
import shutil
import subprocess
import sys
import time

import paths  # noqa: F401
from alpine import CACHE, IMAGE, archive, fixture, require_digest
from engine import RESULTS, ROOT, digest, save_json

WORK = CACHE / "boot"
LOCAL = CACHE / "qemu/root/usr"
PROMPT = b"alpine# "
CLASSES = ("firmware", "early", "kernel", "user")
CAPS = (8, 64, 512, 4096, 32768, 262144)  # 64-byte lines, as in tests/lru.h
FIELDS = (*CLASSES, "loads", "stores", "words_written", "lines_touched", "cold",
          *(f"within_{c}" for c in CAPS), "beyond")
INIT = b"""#!/bin/sh
mount -t devtmpfs dev /dev; mount -t proc proc /proc
exec </dev/console >/dev/console 2>&1
echo SHELL-UP
PS1='alpine# ' exec /bin/sh -i
"""
COMMANDS = [
    ("read a file", "cat /etc/alpine-release"),
    ("write state, read it back", "echo $((6*7)) >/tmp/x; cat /tmp/x"),
    ("run a program typed by the user", "echo 'echo got $1' >/tmp/p; sh /tmp/p 5"),
]
QUIET = "console=ttyS0 nokaslr quiet loglevel=0 cryptomgr.notests=1 random.trust_bootloader=on"
# Initialisation a shell does not need, switched off with a documented kernel parameter.
SKIPPED = """trace_eval_init trace_eval_sync btf_vmlinux_init btf_module_init bpf_kfunc_init
bpf_trace_kfuncs_init load_system_certificate_list check_unaligned_access_all_cpus inet6_init
phy_module_init uas_init cpu_latency_qos_init cacheinfo_sysfs_init pmu_sbi_devinit
cqspi_platform_driver_init tcpci_i2c_driver_init amba_stub_drv_init nvme_core_init
gen_pci_driver_init fixed_mdio_bus_init spacemit_i2c_driver_init late_trace_init
event_trace_enable_again tracer_init_tracefs usb_init hugetlb_init param_sysfs_builtin_init
slab_late_init""".split()
CASES = {
    "default": dict(mb=256, files="all", cmdline="console=ttyS0 nokaslr"),
    "trimmed": dict(mb=128, files="few", cmdline=QUIET),
    "leanest": dict(mb=128, files="few", cmdline=QUIET + " initcall_blacklist=" + ",".join(SKIPPED)),
}
FEW = {"bin/busybox", "bin/sh", "bin/cat", "bin/mount", "lib/ld-musl-riscv64.so.1",
       "lib/libc.musl-riscv64.so.1", "etc/alpine-release", "sbin/poweroff"}


def newc(entries):
    """Deterministic cpio archive, owned by root, with zero timestamps."""
    out = io.BytesIO()
    for ino, (name, mode, data) in enumerate([*entries, ("TRAILER!!!", 0, b"")], 1):
        raw = name.encode() + b"\0"
        fields = [ino, mode, 0, 0, 1, 0, len(data), 0, 0, 0, 0, len(raw), 0]
        out.write(b"070701" + b"".join(b"%08X" % f for f in fields) + raw)
        out.write(b"\0" * (-out.tell() % 4))
        out.write(data)
        out.write(b"\0" * (-out.tell() % 4))
    return out.getvalue()


def initramfs(files, init=INIT):
    entries = [("init", 0o100755, init)]
    dirs = {"bin", "dev", "etc", "lib", "proc", "sbin", "tmp"}
    with archive("rootfs") as tar:
        for m in tar.getmembers():
            name = m.name.removeprefix("./").strip("/")
            if not name or name.startswith("dev/") or (files == "few" and not m.isdir() and name not in FEW):
                continue
            if m.isdir():
                if files == "all" or name in dirs:
                    entries.append((name, 0o040000 | m.mode, b""))
            elif m.issym():
                entries.append((name, 0o120777, m.linkname.encode()))
            elif m.isfile() or m.islnk():
                entries.append((name, 0o100000 | m.mode, tar.extractfile(m).read()))
    names = {e[0] for e in entries}
    assert dirs <= names and FEW <= names, (dirs | FEW) - names
    return newc(sorted(entries))


def qemu():
    found = shutil.which("qemu-system-riscv64")
    return (found, []) if found else (str(LOCAL / "bin/qemu-system-riscv64"), ["-L", str(LOCAL / "share/qemu")])


def boot(name, case, extra=""):
    """Type each command as soon as the previous prompt is back. No fixed waits."""
    offsets = fixture()["linux"]["offsets"]
    initrd = WORK / f"{name}.cpio"
    initrd.write_bytes(initramfs(case["files"]))
    trace = WORK / f"{name}.trace"
    stops = {"kernel_entry": 0x80200000, "setup_vm": 0x80200000 + offsets["setup_vm"],
             "start_kernel": 0xffffffff80000000 + offsets["start_kernel"]}
    plugin = ",".join([str(WORK / "bootcount.so"), f"out={trace}", f"mb={case['mb']}",
                       f"map={CACHE / 'System.map'}", f"until={PROMPT.decode()}",
                       *(f"at={k}:{v:x}" for k, v in stops.items())])
    exe, search = qemu()
    cmd = [exe, *search, "-M", "virt", "-smp", "1", "-m", str(case["mb"]), "-display", "none",
           "-monitor", "none", "-serial", "stdio", "-no-reboot", "-accel", "tcg,thread=single",
           "-icount", "shift=0,sleep=off", "-seed", "1", "-rtc", "base=2026-01-01T00:00:00,clock=vm",
           "-kernel", str(CACHE / "Image"), "-initrd", str(initrd),
           "-append", (case["cmdline"] + " " + extra).strip(), "-plugin", plugin]
    start = time.monotonic()
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    seen = bytearray()
    sel = selectors.DefaultSelector()
    sel.register(proc.stdout, selectors.EVENT_READ)

    def until(n):
        while seen.count(PROMPT) < n:
            if time.monotonic() - start > 150 or not sel.select(30):
                raise TimeoutError(f"{name}: no prompt {n}\n" + seen[-600:].decode(errors="replace"))
            block = os.read(proc.stdout.fileno(), 65536)
            if not block:
                raise RuntimeError(f"{name}: QEMU ended early\n" + seen[-900:].decode(errors="replace"))
            seen.extend(block)

    try:
        for n, (_, line) in enumerate(COMMANDS, 1):
            until(n)
            proc.stdin.write(line.encode() + b"\n")
            proc.stdin.flush()
        until(len(COMMANDS) + 1)
        proc.stdin.write(b"poweroff -f\n")
        proc.stdin.flush()
        seen.extend(proc.communicate(timeout=30)[0])
    finally:
        if proc.poll() is None:
            proc.kill()
        (WORK / f"{name}.console").write_bytes(seen)
    return trace, time.monotonic() - start


def is_bulk(name):
    """Routines whose work is moving, clearing or comparing blocks. Generously wide."""
    return any(k in name for k in ("memset", "memcpy", "memmove", "memcmp", "memzero", "memscan",
                                   "clear_page", "copy_page", "copy_to_user", "copy_from_user",
                                   "clear_user", "copy_user", "checksum", "csum", "crc", "sha", "xor",
                                   "unaligned"))


def parse(trace):
    stops, text, rows, functions = {}, bytearray(), [], {}
    for line in trace.read_text().splitlines():
        if line.startswith("F "):
            _, name, n = line.split()
            functions[name] = functions.get(name, 0) + int(n)
            continue
        kind, name, value, *nums = line.split()
        row = dict(zip(FIELDS, map(int, nums), strict=True))
        row["instructions"] = row["early"] + row["kernel"] + row["user"]  # Linux only
        if kind == "C":
            text.append(int(value))
            rows.append(row)
        else:
            stops[name] = row
    return stops, bytes(text), rows, functions


def diff(a, b):
    return {k: b[k] - a[k] for k in b}


def analyse(name, case):
    trace, seconds = boot(name, case)
    stops, text, rows, functions = parse(trace)
    # busybox may ask the terminal for the cursor position right after the prompt.
    ends = [m.end() - 1 for m in re.finditer(re.escape(PROMPT) + rb"(?:\x1b\[6n)?", text)]
    assert len(ends) >= len(COMMANDS) + 1
    release = fixture()["alpine"]
    expected = [release, "42", "got 5"]
    commands = []
    for i, (what, line) in enumerate(COMMANDS):
        begin = ends[i] + 1  # the first echoed character of what was typed
        body = text[begin:text.index(PROMPT, begin)].decode().replace("\r", "")
        assert body == f"{line}\n{expected[i]}\n", body
        commands.append(dict(what=what, typed=line, answer=expected[i],
                             **diff(rows[begin], rows[ends[i + 1]])))
    shell = rows[ends[0]]
    milestones = {k: stops[k] for k in ("setup_vm", "start_kernel", "first_user")}
    milestones["shell_prompt"] = shell
    # The last prompt character is still in flight when the profile is written.
    assert 0 <= shell["kernel"] - sum(functions.values()) < 100
    ranked = sorted(functions.items(), key=lambda kv: -kv[1])
    bulk = sum(n for f, n in ranked if is_bulk(f))
    profile = dict(kernel=sum(functions.values()), functions=len(ranked), block_operations=bulk,
                   everything_else=shell["instructions"] - bulk, top=dict(ranked[:25]))
    out = dict(case, profile=profile, console_sha256=sha256(text).hexdigest(), initramfs_sha256=digest(WORK / f"{name}.cpio"),
               milestones=milestones, commands=commands)
    if b"Run /init as init process" in text:
        # Independent check: with -icount shift=0 the guest clock advances 1 ns per
        # instruction, plus idle time. Firmware instructions advance it as well.
        marks = [(float(m[1]), rows[m.start()]) for m in re.finditer(rb"\[ +(\d+\.\d+)\]", text)]
        after = [m for m in marks if m[0] > 0.1366]
        (t0, a), (t1, b) = after[0], after[-1]
        ran = b["instructions"] + b["firmware"] - a["instructions"] - a["firmware"]
        out["clock_check"] = dict(guest_ns=round((t1 - t0) * 1e9), counted=ran)
        assert 0.97 < ran / ((t1 - t0) * 1e9) < 1.03, out["clock_check"]
    print(f"{name}: shell after {shell['instructions']:,} Linux instructions, "
          f"{shell['words_written'] * 8 / 2**20:.1f} MiB written, {seconds:.0f} s, "
          f"{profile['everything_else']:,} outside block operations", flush=True)
    for c in commands:
        print(f"  {c['typed']!r}: {c['instructions']:,} instructions")
    return out


def main():
    require_digest(digest(CACHE / "Image"), IMAGE)
    assert all(len(c["cmdline"]) < 1024 for c in CASES.values())
    with ThreadPoolExecutor() as pool:  # one single-threaded QEMU per case
        jobs = {k: pool.submit(analyse, k, v) for k, v in CASES.items()}
        cases = {k: j.result() for k, j in jobs.items()}
    version = subprocess.run([qemu()[0], "--version"], capture_output=True, text=True, check=True).stdout.splitlines()[0]
    save_json(RESULTS / "exp12_demand.json", dict(
        instrument=[digest(ROOT / "tests" / f) for f in ("bootcount.c", "lru.h")], emulator=version,
        kernel=fixture()["linux"]["version"], image_sha256=IMAGE, line_bytes=64, capacities_in_lines=CAPS,
        not_counted="boot loader, OpenRC, modules, page table walks", cases=cases))


if __name__ == "__main__":
    if sys.argv[1:] == ["--initcalls"]:  # exploration only, writes no result
        print(boot("initcalls", CASES["trimmed"], "initcall_debug ignore_loglevel"))
    else:
        main()
