"""Does Linux.ttf contain everything that a command needs? Asks the reference machine, not the font.

  python src/linux_coverage.py KEYS ...        with ` for Enter

Prints what is missing: code, words of memory, targets of jumps. That is much faster than running the font, but
it says nothing about whether the font computes the right thing. For that see experiments/exp18_linux.py.
"""
from bisect import bisect_right
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
import multiprocessing
import sys

from linux_font import reader
from linux_guest import symbols
from linux_survey import follow


def name(a):
    names, starts, _ = symbols()
    if not starts[0] <= a < names["_etext"]:
        return hex(a)
    start = starts[bisect_right(starts, a) - 1]
    return f"{next((n for n, v in names.items() if v == start), hex(start))}+{a - start:#x}"


def missing(keys):
    """(why the session ended, instructions, {what is missing: how often})"""
    font, run, out = reader(), follow(keys.replace("`", "\n")), Counter()
    stacked = lambda a: any(lo <= a < hi for lo, hi in font.stacks)
    for a, n in Counter(run["pcs"]).items():
        if a not in font.code:
            out[f"code at {name(a)}"] += n
        elif a in font.trapped:
            out[f"{font.trapped[a]} at {name(a)}"] += n
    for a in run["targets"] - font.indirect:
        out[f"jump to {name(a)}"] += 1
    pcs, access = run["pcs"], run["access"]
    for (w, stored, pc), n in Counter((a & ~3, size >> 8, pcs[i]) for i, a, size in zip(*[iter(access)] * 3)).items():
        if w not in font.words and (stored or w not in font.constants) and not stacked(w):
            op = font.code.get(pc, 0)
            if stored or op >> 16 & 15 != 15 or op & 0x0e000000 != 0x04000000:          # literals are part of the rules
                out[f"{'write to' if stored else 'read of'} {w & ~255:#x}..., from {name(pc)}"] += n
    return run["why"], len(pcs), out


if __name__ == "__main__":
    reader()
    with ProcessPoolExecutor(6, mp_context=multiprocessing.get_context("fork")) as pool:
        for keys, (why, steps, gaps) in zip(sys.argv[1:], pool.map(missing, sys.argv[1:])):
            print(f"{keys!r}: {why}, {steps:,} instructions, {'complete' if not gaps else dict(gaps.most_common(12))}")
