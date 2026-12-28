"""What the kernel and the shell touch, measured on the reference machine over real sessions."""
from array import array
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from multiprocessing import get_context
import os
from pathlib import Path

from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE, UC_MEM_WRITE

from linux_guest import GENERAL, LR, SP, Machine, behaviour, cached, ready, symbols
from shell_survey import SESSIONS as SHELL

# These also bring the kernel's own errors: a file that does not exist, a folder read as a file, a full table.
FILES = [
    "read x </etc/alpine-release; echo $x\necho hi >/tmp/a; read y </tmp/a; echo $y\n",
    "echo one >/tmp/f; echo two >>/tmp/f; while read l; do echo \"[$l]\"; done </tmp/f\n",
    "echo /*; echo /etc/*; cd /etc; echo *; echo m*; pwd\n",
    ". /etc/os-release; echo $PRETTY_NAME $VERSION_ID\n",
    "read x </proc/version; echo $x\n",
    "read x </proc/uptime; echo $x; read y </proc/loadavg; echo $y; read z </proc/cmdline; echo $z\n",
    "read x </nosuch; cd /nosuch; cd /etc/motd; echo x >/etc; echo x >/no/such\n",
    "for f in /etc/motd /etc /dev/null /nosuch /bin/sh; do [ -e $f ] && echo e; [ -f $f ] && echo f; [ -d $f ] && echo d; [ -c $f ] && echo c; [ -L $f ] && echo L; done\n",
    "[ -r /etc/motd ] && echo r; [ -w /etc/motd ] && echo w; [ -x /bin/sh ] && echo x; [ -s /etc/motd ] && echo s; [ /etc/motd -nt /etc/passwd ] || echo older\n",
    "echo a >/dev/null; echo b >/dev/console; read -n 2 z </dev/zero; echo \"[$z]\"; read q </dev/null; echo $?\n",
    "exec 3</etc/passwd; read a <&3; read b <&3; exec 3<&-; echo $a; echo $b\n",
    "exec 4>/tmp/log; echo x >&4; echo y >&4; exec 4>&-; while read l; do echo $l; done </tmp/log\n",
    "read x <<E\nhere $((1+2))\nE\necho $x\n",
    "echo err 2>&1 >/tmp/e; nosuch 2>/tmp/e; read x </tmp/e; echo \"$x\"\n",
    "set -C; echo a >/tmp/c; echo b >/tmp/c; echo b >|/tmp/c; read x </tmp/c; echo $x\n",
    "cd /tmp; for i in 1 2 3 4; do echo $i >f$i; done; echo *; for f in f*; do read v <$f; echo $v; done\n",
    "echo /proc/[a-m]*; echo /proc/self/[a-f]*\n",
    "echo $(echo x); echo a | read b; (echo sub); echo c &\nwait\n",
    "cd /proc/self; read x <comm; echo $x; read y <stat; echo $y; cd fd; echo *\n",
    "read x </proc/meminfo; echo $x; read y </proc/filesystems; echo $y; read z </proc/mounts; echo $z\n",
    "umask 077; echo s >/tmp/s; umask; ulimit -a; ulimit -n 20; ulimit -n; times\n",
    "read -t 1 x </etc/hostname; echo $x; printf '%s\\n' \"$x\" >/tmp/p; . /tmp/p; echo $?\n",
    "echo 'echo from a script; v=5' >/tmp/x.sh; . /tmp/x.sh; echo $v; set -- /etc/*; echo $# $1\n",
    "cd ..; pwd; cd /bin; pwd -P; cd -; cd; pwd; echo ../*\n",
    "for f in /proc /proc/version /tmp /root /dev /lib /bin/busybox; do [ -d $f ] && echo $f; done\n",
    "for f in /dev/* /etc/*; do [ -r $f ] && echo $f; done\n",
    "echo x >/tmp/a_name_that_is_too_long_to_be_kept_inside_of_the_entry_itself; echo /tmp/*\n",
    "read x </tmp; . /etc; . /nosuch; echo $?\n",
    "exec 3<>/tmp/rw; echo one >&3; exec 3>&-; read x </tmp/rw; echo $x >/proc/version; cd /proc/self/cwd; pwd\n",
    "echo a >/tmp/1; echo b >/tmp/2; [ /tmp/1 -ef /tmp/2 ] || echo two; cd /tmp; for f in ?; do echo $f; done; echo [12]\n",
    "for i in 1 2 3 4 5 6 7 8; do echo \"$i some words to fill a line of text\"; done >/tmp/big; read x </tmp/big; echo $x\n",
    "f() { while read -r l; do echo \"> $l\"; done; }; f </etc/alpine-release; f <<E\na\nb\nE\n",
    "echo hi >/root/x; cd; read y <x; echo $y; cd /dev; echo *; echo z >null; read -n 3 z <zero; echo done\n",
    "read x </proc/cpuinfo; echo $x; read y </proc/self/status; echo $y; echo /proc/self/fd/*\n",
]
# Many things at once, so that the kernel takes the next objects from its stores. And ways to ask it about itself.
FULL = [
    "exec 3>/tmp/a 4>/tmp/b 5>/tmp/c 6</etc/passwd 7</etc/motd 8</dev/null 9</etc; echo x >&5; exec 3>&- 4>&- 5>&- 6<&- 7<&- 8<&- 9<&-; read x </tmp/c; echo $x\n",
    "for i in 1 2 3 4 5 6 7 8 9; do echo $i >/tmp/n$i; done; echo /tmp/*\n",
    "[ -d /proc/1 ] && [ -e /proc/self/fd/0 ] && echo $PPID; echo /proc/self/fd/*\n",
    "kill -0 $$ && echo alive; kill $$; echo still here\n",
    "read v </proc/sys/kernel/hostname; echo myhost >/proc/sys/kernel/hostname; read w </proc/sys/kernel/hostname; echo $v $w\n",
    "echo new >/etc/motd; echo more >>/etc/hostname; read x </etc/motd; echo $x; echo ~root\n",
    "trap : 1 8 14 20 26 30; trap 'echo one' USR1; trap; trap '' INT; kill -INT $$; echo after\n",
    "read x </proc/self/cmdline; echo $x; PATH=; ls; echo $?\n",
    "exec nosuch\n",
    "ulimit -f 100; ulimit -c 0; ulimit -f; ulimit -c; x=.; while [ ${#x} -lt 600 ]; do x=$x$x; done; echo ${#x}\n",
]
SESSIONS = [*SHELL, *FILES, *FULL]
# The functions of the kernel that hand out memory, by the first argument: a store of objects, or a size
STORES = "kmem_cache_alloc_noprof", "kmem_cache_alloc_lru_noprof", "__kmalloc_cache_noprof"
SIZES = "__kmalloc_noprof", "__kmalloc_node_track_caller_noprof", "__kmalloc_node_noprof", "__kvmalloc_node_noprof"
LIMIT = 1_500_000           # instructions. A session that needs more is too long for the font anyway


def follow(keys):
    """One session from the first prompt: executed instructions, stack pointer and every data access."""
    m = Machine(keys.encode(), ready())
    u, pcs, sps, access, odd, asked = m.uc, array("I"), array("I"), array("I"), set(), {}       # access: index, address, size | store << 8
    entries = {symbols()[0][n]: n for n in (*STORES, *SIZES)}

    def instruction(u, addr, size, _):
        pcs.append(addr)
        sps.append(u.reg_read(SP))
        if addr in entries:
            first, *more = (u.reg_read(r) for r in GENERAL[:3])
            asked.setdefault((entries[addr], first), tuple(more))
        if len(pcs) >= LIMIT:
            m.why = "step limit"
            u.emu_stop()

    def data(u, kind, addr, size, value, _):
        access.extend((len(pcs) - 1, addr, size | (kind == UC_MEM_WRITE) << 8))
        if addr % min(size, 4):
            odd.add(pcs[-1])
    u.hook_add(UC_HOOK_CODE, instruction)
    u.hook_add(UC_HOOK_MEM_READ | UC_HOOK_MEM_WRITE, data)
    why = m.run()
    word = lambda a: int.from_bytes(u.mem_read(a, 4), "little")
    pairs = {(a, b) for a, b in zip(pcs, pcs[1:]) if b != a + 4 and b != 8}
    targets = {b for a, b in pairs if word(a) & 0x0e000000 != 0x0a000000}
    return dict(keys=keys, why=why, pcs=pcs, sps=sps, access=access, targets=targets, odd=odd, asked=asked, screen=bytes(m.screen), left=len(keys) - m.at)


def upcoming(few=4, many=14):
    """Words of the objects that the kernel would hand out next, from every store that a session asked, and all that its allocator
    writes for that. Its own functions are called, on a machine that is thrown away afterwards."""
    asked, names = {}, symbols()[0]
    for r in survey():
        asked.update(r["asked"])

    def ask():
        m, words, written = Machine(b"", ready()), set(), set()
        u, sp, back = m.uc, m.uc.reg_read(SP) - 256, m.pc
        u.hook_add(UC_HOOK_MEM_WRITE, lambda u, kind, addr, size, value, _: written.update((addr & ~3, addr + size - 1 & ~3)))

        def call(name, *values):
            for r, v in zip((*GENERAL, SP, LR), (*values, *[0] * (13 - len(values)), sp, back)):
                u.reg_write(r, v)
            u.emu_start(names[name], back, count=500_000)
            return u.reg_read(GENERAL[0])
        for (name, first), more in sorted(asked.items()):
            size = int.from_bytes(u.mem_read(first + 16, 4), "little") if name in STORES else call("kmalloc_size_roundup", first)     # kmem_cache.object_size
            got = [call(name, first, *more) for _ in range(few if size >= 1024 else many)]
            for a in got:
                assert a and not a & 3, (name, first, hex(a))
                words.update(range(a, a + size, 4))
            for a in reversed(got):
                call("kfree", a)
        return words | {w for w in written if not sp - 8192 <= w < sp + 8192}, len(asked)
    return cached("upcoming", behaviour() + Path(__file__).read_bytes(), ask)[0]


def survey():
    """All sessions. Cached."""
    source = behaviour() + Path(__file__).read_bytes()

    def measure():
        ready()
        with ProcessPoolExecutor(min(6, os.cpu_count() or 1), mp_context=get_context("fork")) as pool:
            return list(pool.map(follow, SESSIONS))
    return cached("survey", source, measure)


if __name__ == "__main__":
    pcs, targets, odd, start = set(), set(), set(), len(ready()["screen"])
    for r in survey():
        pcs |= set(r["pcs"])
        targets |= r["targets"]
        odd |= r["odd"]
        kernel = sum(a < 0x300000 for a in r["pcs"])
        kinds = Counter("w" if size >> 8 else "r" for size in r["access"][2::3])
        print(f"{r['keys'][:44]!r:48} {r['why']:18} {len(r['pcs']):>8,} instructions, {kernel:>7,} in the kernel, {dict(kinds)}, {r['left']} keys left")
    kernel = {a for a in pcs if a < 0x300000}
    print(f"{len(pcs):,} distinct instructions, {len(kernel):,} in the kernel, {len(targets):,} indirect targets, {len(odd)} unaligned accesses")
