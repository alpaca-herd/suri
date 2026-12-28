"""What the official Alpine shell touches, measured on the reference machine over real sessions."""
from array import array
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from hashlib import sha256
import os
import pickle

from unicorn import UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE, UC_MEM_WRITE

from arm_guest import CACHE, Reference, after_linking, kernel, with_columns

SESSIONS = [
    "echo hello\necho $((6*7))\npwd\n",
    "x=alpine\nfor i in 1 2 3; do echo $i $x; done\n",
    "f() { echo got $1; }\nf 5\ntype cd\nunset x\n",
    "n=1; while [ $n -lt 20 ]; do n=$((n*2)); done; echo $n\n",
    "s=alpine; echo ${#s} ${s#al} ${s%ne}; case $s in a*) echo yes;; esac\n",
    "help\nnosuch\nset -- p q; echo $# $2\n",
    "printf '%s=%d %x\\n' a 7 255; test -n abc && echo ok || echo no\n",
    "echo \"a  b\" 'c $d' e\\ f; echo $?; false; echo $?; ls\n",
    "export A=1; set | head\nset\n",
    "alias ll='echo long'\nll\nalias\nunalias ll\ncd /\ncd /etc\numask\n",
    "i=0; until [ $i -ge 3 ]; do i=$((i+1)); [ $i = 2 ] && continue; echo $i; done\n",
    "if true; then echo t; else echo f; fi; echo ${y:-none} ${x:=5} $x; readonly z=1; z=2\n",
    "echo $((0x1f + 010)) $((7/2)) $((7%3)) $((1<<10)) $((-5)) $((3>2))\n",
    "echo )\necho 'open\nquote'\nfor\n",
    "eval 'echo e v'; local q; return 3; shift; times; jobs; exit 3\n",
    "echo *; echo ~; echo $PATH $HOME $PWD $$; hash; history; wait; trap 'echo bye' EXIT; exit\n",
    "read a b\nfoo bar baz\necho $b $a\nlet m=3*4; echo $m; type echo nosuch\n",
    "\n\n   \n# comment\necho a; echo b; echo c;\necho 123456789 987654321\n",
]


def ready(columns=80):
    """Snapshot at the first prompt: the shell waits for its first key."""
    linked = with_columns(after_linking(), columns)
    key = sha256(linked["memory"] + kernel()[0]).hexdigest()[:16]
    path = CACHE / f"ready-{key}.pkl"
    if not path.exists():
        m = Reference(state=linked)
        assert m.run() == "waiting for a key"
        path.write_bytes(pickle.dumps(m.snapshot()))
    return pickle.loads(path.read_bytes())


def follow(job):
    """One session: executed instructions, stack pointer and every data access."""
    start, keys = job
    m = Reference(keys.encode(), ready() if start == "ready" else after_linking())
    pcs, sps, reads = array("I"), array("I"), array("I")      # reads: index, address, size | store << 8
    targets, odd = set(), set()

    def access(u, kind, addr, size, value, _):
        reads.extend((len(pcs) - 1, addr, size | (kind == UC_MEM_WRITE) << 8))
        if addr % min(size, 4):
            odd.add(m.pc)
    m.uc.hook_add(UC_HOOK_MEM_READ | UC_HOOK_MEM_WRITE, access)

    def watch(s):
        if pcs and s.pc != pcs[-1] + 4:
            op = int.from_bytes(s.uc.mem_read(pcs[-1], 4), "little")
            if op & 0x0e000000 != 0x0a000000:
                targets.add(s.pc)
        pcs.append(s.pc)
        sps.append(s.uc.reg_read(REG_SP))
    why = m.run(2_000_000, watch)
    return dict(start=start, keys=keys, why=why, pcs=pcs, sps=sps, access=reads, targets=targets, odd=odd, screen=bytes(m.screen))


def survey():
    """All sessions from the prompt, and one from the entry point of busybox. Cached."""
    source = b"".join(open(f, "rb").read() for f in (__file__, os.path.join(os.path.dirname(__file__), "arm_guest.py")))
    key = sha256(source + kernel()[0]).hexdigest()[:16]
    path = CACHE / f"survey-{key}.pkl"
    if not path.exists():
        ready()
        jobs = [("linked", SESSIONS[0]), *(("ready", s) for s in SESSIONS)]
        with ProcessPoolExecutor(min(6, os.cpu_count() or 1)) as pool:
            path.write_bytes(pickle.dumps(list(pool.map(follow, jobs))))
    return pickle.loads(path.read_bytes())


import unicorn.arm_const as _uc  # noqa: E402
REG_SP = _uc.UC_ARM_REG_SP

if __name__ == "__main__":
    pcs, targets, odd = set(), set(), set()
    for r in survey():
        pcs |= set(r["pcs"])
        targets |= r["targets"]
        odd |= r["odd"]
        words = Counter("stack" if a >= sp else "below" if a >= 0x3e0000 else "other"
                        for i, a, _ in zip(*[iter(r["access"])] * 3) for sp in [r["sps"][i]])
        print(f"{r['start']:6} {r['keys'][:40]!r:44} {r['why']:18} {len(r['pcs']):>7,} instructions, depth "
              f"{(max(r['sps']) - min(r['sps'])) // 4} words, {dict(words)}")
    print(f"{len(pcs):,} distinct instructions, {len(targets):,} indirect targets, {len(odd)} unaligned accesses")
