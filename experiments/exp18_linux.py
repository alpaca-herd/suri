"""Check Linux.ttf against the reference machine, instruction by instruction, in the kernel and in the shell.

The method is that of exp16_shell.py: a second build of the font runs one instruction per top-level lookup,
with the same rules, and a read-only callback compares the glyph run with an independent ARM emulator.
Here that covers the registers of both modes, the status register, the stacks of the kernel and of the
program, and the other writable memory. The windows are chosen so that together they run every instruction
that any recorded session runs. The shipped build then runs whole sessions, and its screen is compared.
"""
from functools import lru_cache
from hashlib import sha256
from concurrent.futures import as_completed
from heapq import heapify, heappop, heappush
import os
import pickle
import struct
import sys
import time

import unicorn
from unicorn import UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE
import unicorn.arm_const as uc

import paths  # noqa: F401
from arm_user import BUSYBOX, MUSL
from engine import RESULTS, ROOT, digest, save_json, version
from cost import characters, run
from exp16_shell import HELD_OUT as SHELL_HELD_OUT, UNSEEN as SHELL, Follower, expected_screen, pool
from gm import Shaper
from gmarm import COLUMNS, ENTER, PAGE, TP
from gmlinux import LR2, QUIET, SP2, SYSTEM, VECTOR, FontLinux
from linux_font import DOUBLES, FONT, begin, layout, reader, text_for
from linux_guest import TLS, Machine, behaviour, cached, image, ready
from linux_survey import SESSIONS, follow, survey

SPAN = 1000                                 # instructions in a window
ROUNDS = 8 * SPAN                           # most instructions take one, a product of 64 bits takes some sixty
WHOLE_TAPE = 8                              # one of so many fonts has all writable words on its tape. The others end behind the last
                                            # group of words that their window uses: the engine goes over the whole text for each step
STATES = 9000                               # room for the distinct instructions of one window, in each mode
DOUBLE = [uc.UC_ARM_REG_D0 + d for d in range(16)]


def guest(keys):
    return keys.replace(ENTER, "\n").encode()


class Reference(Machine):
    """Steps with cleared stacks. The floating point registers are copied to the page that stands for them in the font."""
    def __init__(self, keys, state, stacks):
        super().__init__(keys, state)
        self.moves = {}                     # {address: is it a move of floating point registers?}
        if "raw" in state:
            self.uc.mem_write(0, state["raw"])
        self.careful(*stacks)
        self.behind = []                    # (address, size) of what was written without a store of the guest since the last look
        self.mirror()

    def snapshot(self):
        """Without compression. It stays in this process."""
        raw = self.memory()
        self.memory = lambda: b""
        try:
            return dict(super().snapshot(), raw=raw)
        finally:
            del self.memory

    def device(self, number):
        if number == 4:
            self.behind.append((self.uc.reg_read(uc.UC_ARM_REG_R0), 256))
        return super().device(number)

    def mirror(self):
        self.uc.mem_write(DOUBLES, struct.pack("<16Q", *map(self.uc.reg_read, DOUBLE)))
        self.behind.append((DOUBLES, 128))

    def settle(self, pc, *more):
        super().settle(pc, *more)
        if pc not in self.moves:
            self.moves[pc] = int.from_bytes(self.uc.mem_read(pc, 4), "little") & 0x0e000e00 == 0x0c000a00
        if self.moves[pc]:
            self.mirror()


@lru_cache(1)
def common():
    return layout()


@lru_cache(1)
def template():
    """Everything the windows have in common: all lookups that do not depend on the code."""
    parts, _ = common()
    return FontLinux(**{**parts, "code": {}, "starts": [], "jumps": ()}, rounds=ROUNDS, single=True, states=STATES)


class LinuxFollower(Follower):
    def __init__(self, font, ref, info, limit, cut=None):
        super().__init__(font, ref, info["bottom"], limit, cut)
        self.top = info["stacks"][0][1]
        self.inside = {a + k for a in font.multiply for k in range(0, 0x100, 4)}     # stands for one instruction

    def find(self, raw, glyph, start):
        """The glyph in front of a group comes in several kinds."""
        if glyph != "group":
            return super().find(raw, glyph, start)
        heads = self.font.heads
        at = next(i for i, g in enumerate(memoryview(raw).cast("I")[start // 4:]) if g in heads)
        return start + 4 * at

    def in_front(self, raw, front, memory):
        """The keys lie between the stack and the memory."""
        f, ids = self.font, memoryview(raw)[front:memory].cast("I")
        return raw[front:front + 4 * next((i for i, g in enumerate(ids) if f.kind[g] in ("KEY", "EATEN")), len(ids))]

    def unseen(self):
        out, self.ref.behind = self.ref.behind, []
        return out

    def label(self, state, cell):
        f = self.font
        return f.parts[f.mode(cell("F"))][state - f.first_state]

    def status(self):
        return self.ref.flags() | QUIET * self.ref.quiet() | SYSTEM * self.ref.system()

    def compare(self, cell):
        bad, f, ref = super().compare(cell), self.font, self.ref
        sp, lr = ref.others()
        for name, r, want in (("other sp", SP2, sp), ("other lr", LR2, lr), ("thread pointer", TP, ref.uc.reg_read(TLS))):
            got = sum(cell(n) - f.base[n] << 8 * i for i, n in enumerate(f.R[r]))
            if got != want and not (r == LR2 and not ref.system()):         # the kernel's old lr is never used again
                bad[name] = hex(got), hex(want)
        return bad

    def stack(self):
        sp = self.ref.registers()[13]
        read = lambda lo, hi: memoryview(self.ref.uc.mem_read(lo, hi - lo)).cast("I").tolist()
        return read(sp, self.top) + read(self.ref.others()[0], self.bottom) if self.ref.system() else read(sp, self.bottom)


def needs(keys, state):
    """What a window needs: its addresses, how many words from the front of the tape, how many instructions it has, how it ends."""
    ahead, pcs, used = Reference(guest(keys), state, common()[1]["stacks"]), set(), set()
    ahead.uc.hook_add(UC_HOOK_MEM_READ | UC_HOOK_MEM_WRITE, lambda u, kind, addr, size, value, _: used.update((addr & ~3, addr + size - 1 & ~3)))
    watch = lambda m: pcs.add(m.pc)
    begin_at = ahead.steps
    why = ahead.walk(begin_at + SPAN, watch)
    span, last = ahead.steps - begin_at, {"waiting for a key": "WAIT", "halted": "HALT"}.get(why)
    pcs.add(ahead.pc)
    if not last:
        ahead.walk(ahead.steps + 9, watch)          # what the engine may run on in place, see Follower
        pcs.add(ahead.pc)
    used.update(w for a, size in ahead.behind[1:] for w in range(a, a + size, 4))        # the first entry is there from the start
    return pcs, max((places()[w] + 1 for w in used if w in places()), default=1), span, last or "limit"


@lru_cache(1)
def places():
    return {a: n for n, a in enumerate(common()[0]["words"])}


def windows(job, follower=LinuxFollower):
    """Follow some windows of one session, which share a font. Returns for each (instructions, compared states, addresses seen) or
    what went wrong."""
    keys, numbers, whole = job
    parts, info = common()
    ref, todo, pcs, group = Reference(guest(keys), ready(), info["stacks"]), [], set(), PAGE * FontLinux.pages
    base = ref.steps
    for k in numbers:
        ref.walk(base + k * SPAN)
        state = ref.snapshot()
        used, words, span, last = needs(keys, state)
        pcs |= used
        todo.append((k, state, span, last, None if whole else -(-words // group) * group))
    code = {a: op for a, op in parts["code"].items() if a in pcs or a >= parts["multiply"][0] or a == VECTOR}
    font = template().with_code(code, [dict(begin(state, state["raw"], info["stacks"]), cut=cut) for _, state, _, _, cut in todo], parts["jumps"])
    path, out = ROOT / f".cache/single-{os.getpid()}.ttf", []
    font.build(path, "SURI Linux single step", outlines=False)
    shaper = Shaper(path)
    path.unlink()
    for (k, state, span, last, cut), columns in zip(todo, COLUMNS):
        follow = follower(font, Reference(guest(keys), state, info["stacks"]), info, span, cut)
        try:
            ok, _, _ = shaper.shape(text_for(keys[state["at"]:], 9000, columns), watch=follow, lazy=True)
            if not ok or follow.steps < span or follow.done not in (last, "limit"):
                follow.fail(f"stopped by {follow.done} after {follow.steps} of {span}, not translated {({hex(k): v for k, v in font.trapped.items() if k in pcs})}")
            follow.finish()
            out.append((span, follow.checked, set(follow.log)))
        except AssertionError as e:
            out.append(f"{keys!r} from {k * SPAN}: {e}")
    shaper.close()
    return out


def trace(keys):
    """The addresses that a session runs, in order."""
    return cached("trace", behaviour() + guest(keys), lambda: follow(guest(keys).decode())["pcs"])


def chosen(traces, whole):
    """{keys: numbers of windows}. All windows of the sessions in `whole`, and more, found greedily, until every instruction that
    any session runs is in one of them."""
    out, left = {k: set(range(-(-len(traces[k]) // SPAN))) for k in whole}, set()
    for pcs in traces.values():
        left.update(pcs)
    for k in whole:
        left.difference_update(traces[k])
    sets = [(k, i // SPAN, frozenset(pcs[i:i + SPAN])) for k, pcs in traces.items() if k not in whole for i in range(0, len(pcs), SPAN)]
    heap = [(-len(x), n) for n, (_, _, x) in enumerate(sets)]
    heapify(heap)
    while left:
        _, n = heappop(heap)
        k, i, x = sets[n]
        gain = len(x & left)
        if heap and gain < -heap[0][0]:
            heappush(heap, (-gain, n))
            continue
        left -= x
        out.setdefault(k, set()).add(i)
    return {k: sorted(v) for k, v in out.items()}


def reference(job):
    """What the reference machine does with a session. Cached: it depends on nothing but the guest."""
    start, keys = job[:2]

    def run():
        state = ready(start)
        m = Machine(guest(keys), state)
        why = m.run(20_000_000)
        return dict(why=why, instructions=m.steps - state["steps"], screen=bytes(m.screen))
    return cached("session", b"\0".join((str(start).encode(), guest(keys), behaviour())), run)


def judged(job, ok, glyphs):
    """Compare what is on the screen."""
    want = reference(job)
    text = want["screen"]
    shown, right = reader().screen(glyphs), expected_screen(text[text.index(FIRST):], want["why"] == "waiting for a key")
    # The engine reports a failure when the work budget is used up. Then there is no cursor and no mark, but everything up to there must be right.
    result = "wrong"
    if want["why"] != "step limit":
        result = "equal" if ok and shown == right else "cut short" if right.startswith(shown) else "stopped" if ok and shown[-1:] == STOP and right.startswith(shown[:-1]) else "wrong"
    return dict(start=job[0], keys=job[1], ok=ok, instructions=want["instructions"], reference=want["why"], result=result, screen=shown, want=right)


def session(job):
    """The shipped build, start to finish, with the HarfBuzz revision of the browsers."""
    ok, operations, ms, glyphs = run(FONT, text_for(job[1], MORE.get(job[1], AMPLE), job[0]))
    return dict(judged(job, ok, glyphs), operations=operations, milliseconds=ms)


def again(job):
    """The same with the installed HarfBuzz release."""
    shaper = Shaper(FONT)
    ok, glyphs, _ = shaper.shape(text_for(job[1], MORE.get(job[1], AMPLE), job[0]))
    shaper.close()
    return judged(job, ok, glyphs)


FIRST, STOP = b"/bin/sh: can't access", "\u2717"
SURVEYED = [k.replace("\n", ENTER) for k in SESSIONS]          # these decided what the font contains
# Written while the font was being made. They showed which hash tables and pages of the kernel were missing.
FILL = "for i in 1 2 3 4 5 6 7 8 9 10 11; do echo $i >/tmp/n$i; done; echo /tmp/*`"       # uses up the free memory
FILES = [
    FILL,
    "echo x >/tmp/abc; echo /tmp/*`", "echo one two >/root/notes; read a b </root/notes; echo $b`", "cd /tmp; echo 1 >a; echo 2 >b; echo 3 >c; echo *`",
    "for i in 1 2 3; do echo line $i >>/tmp/log; done; while read l; do echo $l; done </tmp/log`", "[ -d /etc ] && echo dir; [ -f /etc/passwd ] && echo file`",
    "read x </etc/hostname; echo $x`", "while read l; do echo \"$l\"; done </etc/motd`", "echo /*/*`", "cd /proc; echo [0-9]*`", "read x </proc/uptime; echo $x`",
    "exec 5>/tmp/z; echo hi >&5; exec 5>&-; read y </tmp/z; echo $y`", "echo \"echo inner\" >/tmp/s; . /tmp/s`",
    "echo data >/tmp/d; echo more >/tmp/d; read v </tmp/d; echo $v`", "[ -e /tmp/none ] || echo none; echo >/tmp/none; [ -e /tmp/none ] && echo there`",
    "cd /; for d in */; do echo $d; done`", "read a </proc/loadavg; echo $a`", "IFS=:; while read u p i g n h s; do echo $u $s; done </etc/passwd`",
    "umask 022; echo q >/tmp/q; [ -s /tmp/q ] && echo size`", "echo a b c >/tmp/w; set -- $(echo 1); echo $#`", "cd /tmp && pwd && cd .. && pwd`",
]
# The first lists of held-out commands, with what the font of that day did on the first run. Afterwards the font was changed because of
# them, so they say nothing about unseen commands any more.
# First: 28 of 30 right, one was too long for the work budget, one stopped. It makes eight files. The font did not have the
# kernel's records of all pages that these need, and later its rules did not reach all of the free memory.
FIRST_HELD_OUT = [
    "echo first >/tmp/list; echo second >>/tmp/list; n=0; while read w; do n=$((n+1)); done </tmp/list; echo $n lines`",
    "cd /etc; for f in *; do [ -f $f ] && echo $f; done`", "echo secret >/root/.hidden; echo /root/*; echo /root/.h*`",
    "echo 7 >/tmp/num; read n </tmp/num; echo $((n*6))`", "[ -d /tmp ] && cd /tmp && echo in $PWD`", "echo a >/tmp/x; echo b >/tmp/x; echo c >>/tmp/x; . /etc/os-release; echo $ID`",
    "read a b c </proc/version; echo $a $c`", "echo 'x=41; x=$((x+1)); echo $x' >/tmp/p.sh; . /tmp/p.sh`", "echo /e*/h*; echo /b?n/*`",
    "for f in /etc/hostname /etc/none; do if [ -r $f ]; then read l <$f; echo $l; else echo no $f; fi; done`", "echo out >/tmp/o 2>&1; read q </tmp/o; echo \"<$q>\"`",
    "exec 6</etc/alpine-release; read v <&6; exec 6<&-; echo v$v`", "cd /nowhere || echo stay; pwd`", "echo x >/nowhere/y; echo $?`",
    "echo 1 >/tmp/a1; echo 2 >/tmp/a2; cat /tmp/a1; echo $?`", "echo $(( $(echo 3) + 1 ))`", "read name </proc/self/comm; echo I am $name`",
    "for i in a b c d e f g h; do echo $i >/tmp/$i; done; echo /tmp/[c-f]`", "echo long line of words to be split >/tmp/ws; read a b c </tmp/ws; echo \"$c\"`",
    "[ /etc/passwd -nt /etc/nothing ] && echo newer; [ -L /bin/sh ] && echo link`", "echo hello >/dev/console; echo gone >/dev/null; echo end`",
    "echo /proc/self/fd/*; exec 7</dev/null; echo /proc/self/fd/*`", "set -- /etc/*; echo $#; shift 3; echo $1`", "cd /tmp; echo z >z; cd -; echo /tmp/z*`",
    "while read -r k v; do [ \"$k\" = MemFree: ] && echo $v; done </proc/meminfo`", "echo \"a;b\" >/tmp/f; IFS=';' read x y </tmp/f; echo $y $x`",
    "read -r x </etc/motd; echo \"${x#* to }\"`", "echo x >/tmp/q1; [ -s /tmp/q1 ] && [ ! -x /tmp/q1 ] && echo plain`", "true >/tmp/empty; [ -s /tmp/empty ] || echo empty`",
    "x=/etc/os-release; . $x; echo ${PRETTY_NAME% *}; echo ${HOME_URL##*/}`",
]
# Second: 27 of 30 right, one was too long, two stopped. [ -d /proc/1 ] calls a function that is reached only through a table, and two open
# files at once took an object that no session had used. Two rules in linux_font.py came from that: operations() and upcoming().
SECOND_HELD_OUT = [
    "echo 3 >/tmp/n; read n </tmp/n; while [ $n -gt 0 ]; do echo $n; n=$((n-1)); done`", "ls /; echo $?`", "read a </etc/passwd; echo ${a%%:*}`",
    "n=0; while read l; do n=$((n+1)); done </etc/os-release; echo $n`", "echo one >/root/1; echo two >/root/2; echo /root/?`", "[ -d /proc/1 ] && echo running; echo $PPID`",
    "cd /proc/1; pwd; cd ..; pwd`", "echo 'y=5' >/tmp/v; . /tmp/v; echo $((y*y))`", "for d in /bin /lib /usr; do [ -d $d ] && echo $d || echo no $d; done`",
    "exec 3>/tmp/a 4>/tmp/b; echo A >&3; echo B >&4; read x </tmp/a; read y </tmp/b; echo $x$y`", "echo abc >/tmp/t; read -n 2 x </tmp/t; echo $x`",
    "printf 'a\\tb\\n' >/tmp/t; read p q </tmp/t; echo $q $p`", "x=$(echo hi); echo got $x`", "umask 027; echo p >/tmp/p; [ -r /tmp/p ] && echo r; umask`",
    "cd /etc && for f in h* m*; do echo \"$f:\"; read l <$f; echo \"  $l\"; done`",
    "echo hello >/tmp/h; echo world >>/tmp/h; while read w; do echo -n \"$w \"; done </tmp/h; echo`", "test -w /etc/passwd && echo writable; test -s /dev/null || echo empty`",
    "read _ _ v _ </proc/version; echo kernel $v`", "read c </proc/1/comm; echo $c`", "a=/etc/alpine-release; [ -f $a ] && { read v <$a; echo Alpine $v; }`",
    "echo \"$HOME\" >/tmp/home; read h </tmp/home; cd $h; pwd`", "f() { echo \"$1\" >/tmp/$1; }; f a; f b; echo /tmp/[ab]`",
    "echo 10 >/tmp/i; for k in 1 2 3; do read i </tmp/i; echo $((i+k)) >/tmp/i; done; read i </tmp/i; echo $i`", "cd /lib; echo *; cd /bin; echo *`",
    "IFS=.; read a b c </etc/alpine-release; echo \"$a-$b-$c\"`", "echo line >/dev/stdout; [ -f /dev/stdout ] && echo file`",
    "case $PWD in /) echo top;; *) echo below;; esac; cd /etc; echo ${PWD#/}`", "echo a >/tmp/1; echo b >/tmp/1; echo c >/tmp/1; read x </tmp/1; echo $x`",
    "[ /etc/motd -ot /tmp ] && echo old; [ -k /tmp ] || echo not sticky`", "exec 9</etc/motd; read -r a <&9; read -r b <&9; read -r c <&9; echo \"$c\"`",
]
# Third: 29 of 30 right, one stopped. It writes to /etc/hostname, and the font had the contents of the files that come with Alpine as constants.
THIRD_HELD_OUT = [
    "echo milk >/root/todo; echo bread >>/root/todo; while read item; do echo \"- $item\"; done </root/todo`", "cd /; for f in etc/*; do [ -s $f ] && echo $f; done`",
    "n=1; for f in /etc/*; do echo $n $f; n=$((n+1)); done`", "echo 'greet() { echo hi $1; }' >/tmp/lib; . /tmp/lib; greet you`",
    "read h </etc/hostname; case $h in l*) echo starts with l;; *) echo no;; esac`", "[ -c /dev/null ] && [ ! -d /dev/null ] && echo device`",
    "cd /tmp && echo $PWD >where && cd / && read w </tmp/where && echo was in $w`",
    "for i in 1 2 3; do echo $i; done >/tmp/nums; while read n; do echo $((n*n)); done </tmp/nums`", "echo a:b:c >/tmp/p; IFS=: read x y z </tmp/p; echo $z$y$x`",
    "exec 3</etc/alpine-release; read v <&3; echo ${v%.*}; exec 3<&-`", "for d in /*/; do echo ${d%/}; done`", "x=$(( $(echo 2) + 3 )); echo \"x=$x\"`",
    "read -r first </etc/passwd; echo ${first##*:}`", "echo one >/tmp/o; [ -f /tmp/o ] && . /tmp/o; echo status $?`", "echo \"host $(</etc/hostname)\"`",
    "test -d /etc -a -r /etc/passwd && echo fine`", "cd /etc; cd ..; cd tmp; pwd; cd /nonexistent; pwd`",
    "printf '%-10s|%5d|\\n' abc 42 >/tmp/row; read -r row </tmp/row; echo \"$row\"`", "echo hidden >/tmp/.h; echo /tmp/*; echo /tmp/.h*`",
    "set -- one two three; echo $# >/tmp/count; read c </tmp/count; echo $c args`", "read a b </proc/self/status; echo $a $b`",
    "read up idle </proc/uptime; echo ${up%.*} seconds`", "echo $((1+1)) >/dev/console; echo done >/dev/null; echo $?`", "alias q='echo quick'`q`alias`",
    "unset HOME; cd; echo $?; HOME=/tmp; cd; pwd`", "if [ -w /etc/hostname ]; then echo alpine >/etc/hostname; fi; read h </etc/hostname; echo now $h`",
    "echo text >/tmp/t1; read a </tmp/t1; echo $a$a >/tmp/t2; read b </tmp/t2; echo $b`", "[ /bin/sh -ef /bin/busybox ] && echo same file`",
    "type cd; type /bin/busybox; type nothing`", "echo start; (exit 3); echo $?; { echo grouped; } >/tmp/g; read g </tmp/g; echo $g`",
]
# Fourth: 27 of 30 right, one was too long, two stopped. One reads RANDOM, whose function the shell finds through a pointer in its memory. The
# other handles a signal, which this font cannot do.
FOURTH_HELD_OUT = [
    "echo hi there >/tmp/msg; read -r a b </tmp/msg; echo $b $a`", "cd /etc; read v <alpine-release; cd /; echo Alpine $v in $PWD`",
    "for f in /etc/hostname /etc/alpine-release; do read l <$f; echo \"$f: $l\"; done`", "echo 5 >/tmp/five; read n </tmp/five; echo $((n+n)) $((n*n*n))`",
    "mkdir -p /tmp/d; [ -d /tmp/d ] || echo no directory`", "echo first >/etc/issue; read x </etc/issue; echo $x; echo /etc/i*`",
    "echo 127.0.0.1 localhost >>/etc/hostname; while read l; do echo \"> $l\"; done </etc/hostname`", "while IFS== read -r k v; do [ $k = ID ] && echo $v; done </etc/os-release`",
    "x=/etc/alpine-release; [ -r $x ] && read y <$x && echo ${y##*.}`", "cd /proc/self && read n <comm && echo $n && cd - && pwd`",
    "say() { echo \"$@\" >>/tmp/log; }; say one; say two; while read l; do echo $l; done </tmp/log`", "trap 'echo got it' USR2; kill -USR2 $$; echo next`",
    "i=0; for f in /dev/*; do i=$((i+1)); done; echo $i devices`", "echo \"$(</etc/alpine-release)\" >/tmp/v; read v </tmp/v; echo \"[$v]\"`",
    "read x </etc/nosuch || echo missing; echo $?`", "set -- /etc/*; echo ${1##*/} and $# files`", "echo test >/tmp/x; echo $? >/tmp/y; read s </tmp/y; echo status $s`",
    "[ $(echo 1) = 1 ] && echo yes || echo no`", "cd /tmp; echo a >b; echo b >a; for f in *; do read v <$f; echo $f=$v; done`",
    "echo '# comment' >/tmp/c; echo 'n=3' >>/tmp/c; . /tmp/c; echo n is $n`",
    "printf '%s\\n' one two three >/tmp/w; n=0; while read w; do n=$((n+${#w})); done </tmp/w; echo $n letters`", "echo $((RANDOM % 1)); echo ${HOSTNAME:-none}`",
    "umask 022; echo x >/tmp/u; [ -O /tmp/u ] && echo mine`", "exec 4</etc/os-release; read a <&4; read b <&4; exec 4<&-; echo $b`",
    "echo one >/dev/null 2>&1; nosuch 2>/dev/null; echo $?`", "test -e /etc/passwd && test ! -e /etc/shadow && echo no shadow`", "read x </proc/loadavg; set -- $x; echo load $1`",
    "echo /proc/[v-z]*; echo /root/.*`", "cd /bin; [ -x busybox ] && echo runs; [ -h sh ] && echo is a link`", "v=$(read l </etc/hostname; echo $l); echo \"v=$v\"`",
]
# Written down before the font was tried on any of them. If one fails, report it. Do not tune the font on this
# list: write a new one instead.
HELD_OUT = [
    "echo red >/tmp/c1; echo blue >/tmp/c2; for f in /tmp/c?; do read c <$f; echo $f is $c; done`", "cd /tmp; echo data >x; [ -f x ] && echo here; [ -f y ] || echo not there`",
    "read v </etc/alpine-release; case $v in 3.*) echo three;; *) echo other;; esac`", "a=1; b=2; echo $a$b >/tmp/ab; read c </tmp/ab; echo $((c+1))`",
    "for u in root nobody; do echo user $u; done >/tmp/users; while read -r l; do echo \"$l\"; done </tmp/users`",
    "echo '[main]' >/root/.conf; echo 'key=1' >>/root/.conf; while IFS== read k v; do echo $k:$v; done </root/.conf`",
    "set -- x y z; shift; echo $# $1; echo $@ >/tmp/args; read a b </tmp/args; echo $b`", "cd /etc && for f in *; do [ ${#f} -gt 6 ] && echo $f; done`",
    "n=0; for f in /bin/* /lib/*; do n=$((n+1)); done; echo $n files`",
    "exec 3>/tmp/out; echo hello >&3; echo world >&3; exec 3>&-; exec 3</tmp/out; read a <&3; read b <&3; echo $b $a`",
    "[ -e /proc/self/status ] && echo yes; [ -e /proc/999 ] || echo no such process`", "read x </proc/filesystems; echo \"$x\"; echo done`",
    "echo one two three >/tmp/w; read -r first rest </tmp/w; echo \"$rest\" / $first`", "x=/etc/passwd; echo ${x%/*} ${x##*/}; [ -r $x ] && echo readable`",
    "echo a >/tmp/f; echo b >/tmp/f2; [ /tmp/f -ef /tmp/f ] && echo same; [ /tmp/f -ef /tmp/f2 ] || echo different`",
    "printf '%s %s\\n' left right >/tmp/lr; read l r </tmp/lr; printf '%s-%s\\n' $r $l`", "until [ -s /tmp/done ]; do echo ok >/tmp/done; echo waiting; done`",
    "log() { echo \"$1\" >>/tmp/app.log; }; log start; log stop; while read -r l; do echo $l; done </tmp/app.log`",
    "cd /proc/self; read -r n </proc/self/comm; echo $n; cd /; pwd`", "echo '# title' >/tmp/doc; read -r h </tmp/doc; echo \"${h#??}\"`",
    "echo x >/etc/passwd; read u </etc/passwd; echo $u`", "cd /dev; for d in *; do [ -c $d ] && echo $d; done`",
    "if read -r l </etc/nosuchfile; then echo $l; else echo cannot read; fi`", "echo 3 4 >/tmp/xy; read x y </tmp/xy; echo $((x*x+y*y))`",
    "f=/tmp/deep; echo 1 >$f; for i in 1 2 3; do read n <$f; echo $((n*2)) >$f; done; read n <$f; echo $n`",
    "umask 000; echo open >/tmp/open; [ -w /tmp/open ] && echo writable; umask`", "read h </etc/hostname; export H=$h; echo host $H`",
    "echo end >/tmp/e; cd /tmp; [ -f e ] && { read w <e; echo \"the $w\"; }`",
    "i=10; while [ $i -gt 7 ]; do echo $i >>/tmp/down; i=$((i-1)); done; while read k; do echo \"k=$k\"; done </tmp/down`",
    "read a b c </proc/stat; echo $a; echo ${b:+has a number}`",
]
FOLLOWED = [                                                # traced as well as the recorded sessions
    "echo hello`echo $((6*7))`", "read x </etc/alpine-release; echo $x`", "echo abc >/tmp/t; read x </tmp/t; echo $x`", "echo /*; cd /etc; echo *`",
    ". /etc/os-release; echo $PRETTY_NAME`", "read x </proc/uptime; echo $x`", "[ -d /tmp ] && [ -x /bin/sh ] && echo ok; cd /nosuch; echo x >/etc`",
    "exec 3>/tmp/f; echo a >&3; exec 3>&-; echo $(echo b); f() { return 3; }; f; echo $?`", "read x <<E`text $((1+2))`E`echo $x`", "exit`",
]
# These need something that the font cannot do: a handler for a signal is given room below the stack pointer, and the second shell would be a
# second program. The machine must stop with a mark, and everything in front of it must be right.
STOPS = ["echo a; trap 'echo b' USR1; kill -USR1 $$; echo c`", "echo a; busybox true; echo b`"]
WIDTHS = [(32, "echo The quick brown fox jumps over the lazy dog`"), (48, "echo /etc/*`"), (112, "echo /proc/[a-m]*`")]
PADDING = 32000                                             # what the web page supplies
AMPLE = 130000                                              # enough for half a million instructions. Chrome would take four times as many characters
MORE = {FILL: 300000}                                       # this one must come to its end
COMPLETE = ["echo hello`echo $((6*7))`", "exit`"]          # followed from the first instruction to the last


def spread(workers, tasks):
    """Run tasks (cost, function, argument), the most expensive ones first, so that no long one is left at the end.
    Yields (function, argument, result)."""
    running = {workers.submit(function, job): (function, job) for _, function, job in sorted(tasks, key=lambda t: -t[0])}
    for f in as_completed(running):
        yield *running[f], f.result()


def fonts(plan):
    """Jobs for windows(). As many windows share a font as there are start characters."""
    jobs = [(k, numbers[i:i + len(COLUMNS)]) for k, numbers in plan.items() for i in range(0, len(numbers), len(COLUMNS))]
    return [(k, numbers, n % WHOLE_TAPE == 0) for n, (k, numbers) in enumerate(jobs)]


def experiment(sessions, twice, traced, complete):
    """Run whole sessions and follow windows of others step by step, all at the same time. Returns ({job: result}, {job: result}, [window])."""
    began, results, second, steps = time.time(), {}, {}, []
    template()
    with pool() as workers:
        length = {job: r["instructions"] for job, r in zip(sessions, workers.map(reference, sessions))}
        traces = {r["keys"].replace("\n", ENTER): r["pcs"] for r in survey()}
        traces.update(zip(traced, workers.map(trace, traced)))
        jobs = fonts(chosen(traces, complete))
        twice = [j for j in twice if length[j] < 480_000]                          # the others use up the whole budget with either engine
        cost = lambda job: 75 * min(length[job], 480_000)                           # microseconds
        tasks = [(cost(j), session, j) for j in sessions] + [(cost(j), again, j) for j in twice] + [(3_000_000 * len(j[1]) * (1 + 4 * j[2]), windows, j) for j in jobs]
        total, said = sum(len(j[1]) for j in jobs), time.time()
        print(f"prepared in {said - began:.0f} s: {len(sessions)} sessions, {len(twice)} of them twice, {total} windows of up to {SPAN:,} instructions "
              f"from {len({j[0] for j in jobs})} sessions in {len(jobs)} fonts", flush=True)
        for function, job, r in spread(workers, tasks):
            if function is windows:
                steps += r
                for w in r:
                    if isinstance(w, str):
                        print("FAILED", w[:1500], flush=True)
            else:
                (results if function is session else second)[job] = r
                if r["result"] != "equal":
                    print(r["result"].upper(), "" if function is session else "with the installed engine", r["start"], repr(r["keys"][:90]), r["reference"],
                          f"{r['instructions']:,} instructions", repr(r["screen"][-60:]), flush=True)
            if time.time() - said > 60:
                said = time.time()
                print(f"{said - began:.0f} s: {len(results)} sessions, {len(second)} twice, {len(steps)} windows", flush=True)
    return results, second, steps


FOUND = ROOT / ".cache/linux/exp18.pkl"
LISTS = {"files": FILES, "first held-out list": FIRST_HELD_OUT, "second held-out list": SECOND_HELD_OUT, "third held-out list": THIRD_HELD_OUT, "fourth held-out list": FOURTH_HELD_OUT,
         "held-out list": HELD_OUT, "shell": [*SHELL, *SHELL_HELD_OUT], "recorded": SURVEYED}


def main():
    """The whole experiment. It keeps what it found, so that report() can be changed without running it again."""
    began = time.time()
    keys = ["", *FILES, *FIRST_HELD_OUT, *SECOND_HELD_OUT, *THIRD_HELD_OUT, *FOURTH_HELD_OUT, *HELD_OUT, *SHELL, *SHELL_HELD_OUT, *SURVEYED]
    assert len(set(keys)) == len(keys), "a session counts once, and in one group"
    jobs = [(80, k) for k in keys] + WIDTHS
    stops = [(80, k) for k in STOPS]
    results, second, followed = experiment(jobs + stops, [(80, k) for k in ["", *FILES, *HELD_OUT]] + WIDTHS, [*FOLLOWED, *COMPLETE], COMPLETE)
    good = [w for w in followed if not isinstance(w, str)]
    FOUND.write_bytes(pickle.dumps(dict(
        font=digest(FONT), rows=[results[j] for j in jobs], stops=[results[j] for j in stops], again=len(second),
        differ=[j[1] for j, r in second.items() if r["screen"] != results[j]["screen"] and r["result"] != "cut short"],
        failed=[w for w in followed if isinstance(w, str)], seconds=round(time.time() - began),
        followed=dict(windows=len(good), instructions=sum(w[0] for w in good), states=sum(w[1] for w in good), distinct=sorted(set().union(*(w[2] for w in good)))))))
    report()


def report():
    """Judge what main() found and write it to results/."""
    found = pickle.loads(FOUND.read_bytes())
    assert found["font"] == digest(FONT), "the font has changed since then"
    rows, followed, parts = found["rows"], found["followed"], common()[0]
    count = lambda result, only=None: sum(r["result"] == result and (only is None or r["keys"] in only) for r in rows)
    kinds = "equal", "cut short", "stopped", "wrong"
    ran = set().union(*(r["pcs"] for r in survey()))
    missing = ran - set(followed["distinct"])
    sessions = [dict(keys=r["keys"], columns=r["start"], list=next((n for n, x in LISTS.items() if r["keys"] in x), "other"), instructions=r["instructions"],
                     operations=r["operations"], characters=characters(r["operations"]), fits_firefox=r["result"] == "equal" and characters(r["operations"]) <= PADDING,
                     ends=r["reference"], result=r["result"], screen=r["screen"]) for r in rows]
    fit = lambda only=None: sum(r["fits_firefox"] and (only is None or r["keys"] in only) for r in sessions)
    summary = lambda only=None: {**{x.replace(" ", "_"): count(x, only) for x in kinds}, "equal_within_the_budget_of_firefox": fit(only)}
    save_json(RESULTS / "exp18_linux.json", dict(
        font_sha256=digest(FONT), font_bytes=FONT.stat().st_size, guest={**{f.name: digest(f) for f in (BUSYBOX, MUSL)}, "Image": sha256(image()).hexdigest()},
        library=version, library_of_the_browsers="316e8022228475d7cf35c2b08f6acd5ebf93da57", reference=f"Unicorn {unicorn.__version__}",
        instructions_in_the_font=len(parts["code"]), of_these_in_the_kernel=sum(parts["system"](a) for a in parts["code"] if a < parts["multiply"][0]),
        windows_followed=followed["windows"], windows_failed=len(found["failed"]), instructions_followed=followed["instructions"], states_compared=followed["states"],
        distinct_instructions=len(followed["distinct"]), instructions_run_by_recorded_sessions=len(ran), of_these_not_followed=len(missing),
        screens=len(rows), **summary(), lists={n: dict(screens=len(x), **summary(x)) for n, x in LISTS.items()},
        visible_stops=[dict(keys=r["keys"], screen=r["screen"]) for r in found["stops"]],
        checked_with_both_libraries=found["again"], different=len(found["differ"]), seconds=found["seconds"], sessions=sessions))
    print(f"{len(rows)} sessions: {summary()}")
    for n, x in LISTS.items():
        print(f"   {n}, {len(x)}: {summary(x)}")
    print(f"{found['again']} sessions with both engine versions, {len(found['differ'])} differ")
    print(f"{followed['windows']} windows right, {len(found['failed'])} failed: {followed['instructions']:,} instructions followed, {followed['states']:,} states equal in every "
          f"register and word, {len(followed['distinct']):,} distinct; of {len(ran):,} that recorded sessions run, {len(missing)} were not followed; {found['seconds']} s")
    assert all(r["result"] == "stopped" for r in found["stops"]), [r["screen"] for r in found["stops"]]
    assert not count("wrong") and not found["differ"] and not found["failed"] and not missing


if __name__ == "__main__":
    if sys.argv[1:] in ([], ["report"]):
        report() if sys.argv[1:] else main()
        sys.exit()
    # Exploration: exp18_linux.py KEYS [first window [number of windows]]. Only the report: exp18_linux.py report
    started = time.time()
    first, count = (int(x) for x in [*sys.argv[2:], *("0", "1000")[len(sys.argv) - 2:]])
    template()
    n = reference((80, sys.argv[1]))["instructions"]
    numbers = range(-(-n // SPAN))[first:first + count]
    print(f"{n:,} instructions, {len(numbers)} windows, {time.time() - started:.1f} s", flush=True)
    with pool() as workers:
        out = [w for r in workers.map(windows, fonts({sys.argv[1]: numbers})) for w in r]
    for w in out:
        if isinstance(w, str):
            print("FAILED", w[:1500])
    good = [w for w in out if not isinstance(w, str)]
    print(f"{sum(w[0] for w in good):,} instructions followed, {sum(w[1] for w in good):,} states equal in every register and word, "
          f"{len(set().union(*(w[2] for w in good))):,} distinct, {time.time() - started:.0f} s")
