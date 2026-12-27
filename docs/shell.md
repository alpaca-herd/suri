# The Alpine shell inside a font

`fonts/Alpine.ttf` runs the official Alpine Linux 3.25.1 `ash` shell. `web/alpine-shell.html` is one
editable line of text in that font. The page contains no script and works offline.

This is not yet Alpine Linux in the sense of `goal.md`: no Linux kernel boots, and there is no root
file system. What runs is the unmodified user space program with a small stand-in for the kernel.

## What runs

| Part | Origin |
|---|---|
| BusyBox 1.38.0-r9, armhf | Unmodified machine code of the official package, GPL-2.0-only |
| musl 1.2.6-r7, armhf | Unmodified machine code of the official package, MIT |
| Kernel stand-in, 640 bytes | Written here (`src/kernel.S`): keyboard, screen, memory |

Both files come from `alpine-minirootfs-3.25.1-armhf.tar.gz`. `src/alpine.py` downloads it and checks its
SHA-256. Anyone who publishes the font distributes BusyBox and must offer its source.

The font starts at the first prompt, a state computed at build time by running the same programs. A
second start character begins at the entry point of BusyBox instead, after dynamic linking. That takes
more padding than Firefox shapes at once, so the page does not use it.

Each instruction that can be reached is part of a glyph (STATE) with one contextual rule. Registers,
flags, stack and memory are glyphs. See `src/gmarm.py`.

## What the font contains

The font has 65,535 glyph ids and a 64 KB lookup index, so it cannot hold both programs whole. The
build follows the code instead (`src/arm_flow.py`, `src/shell_font.py`):

* Code: everything reachable from recorded sessions, from the table of built-in commands, and through any
  function whose address the code takes. All 52 computed jumps are resolved by tracing their table.
* Constants: every object that this code, or a table of pointers, refers to.
* Memory: all variables of both programs, and 44 KB of heap.

| | |
|---|---|
| Instructions | 67,516 |
| Not translated | 268: 93 compiler traps, 110 floating point, the rest mostly constants that look like code |
| Constants, memory | 24,490 and 14,497 words |
| Glyphs, lookups | 58,506 and 5,483 |
| File size | 10.1 MB |

## Evidence

`results/exp16_shell.json`, with HarfBuzz 15.2.0 and the ARM emulator Unicorn 2.1.4 as the reference:

* A single-step build with the same rules was followed for 559,772 instructions. All registers, flags, the
  whole stack and all other memory agree wherever the two can be compared, 545,857 times.
* Of 107 sessions, 106 end with the reference screen. One is cut short, because it is too long. None shows
  anything wrong.
* 99 of the 107 also fit into the work budget that a browser grants the page. The other 8 are too long: loops,
  recursion, and the two that start at the entry point of BusyBox.

`results/terminal_shell.json`: Chrome 159.0.8154.112 and Firefox 162.0.1, page scripting disabled, network off.
Commands are typed with real key events. The screen is read from screenshot pixels and equals the
reference in 8 of 8 cases in each browser.

### Commands that nobody prepared for

The recorded sessions decide part of what the font contains, so they say little about other commands. Two
lists of 30 commands were therefore written down before any font was tried on them.

| List | Equal on the first run | What failed | Equal now | Within the page's budget |
|---|---|---|---|---|
| First | 29 of 30 | `printf '%8.3s'` read two bytes at an odd address, which only a few instructions could do | 30 | 28 |
| Second | 29 of 30 | A recursive Fibonacci function needs 554,871 instructions | 29 | 29 |

The first failure led to a general change: every such read now accepts any address. The second list was
written after that change, and nothing was tuned on it. Before both lists, `umask 022; umask; ulimit -n`
had stopped at a variable that no recorded session had used. Since then the font contains all variables.

## Limits

* No files and no processes. External commands, pipes and `$(...)` print the shell's own error messages.
* No floating point. `printf` with `%e`, `%f` or `%g` stops.
* Whatever the font does not contain stops the machine with a visible `?`. No rule accepts an unknown value,
  so it does not go on with a wrong one.
* Nothing persists. Every edit replays the whole line from the first prompt. For the 29 commands of the
  second list that finish, one replay takes 1.8 s at the median and 4.1 s at most, in HarfBuzz alone.
* One shaping call has a fixed work budget (4,096 operations per character in both browsers). The page
  supplies 32,000 padding characters. The longest tested session that fits has 181,153 instructions, the
  shortest that starts at the prompt and does not fit has 162,366. One that needs more ends without a cursor.
* The stand-in has no `dup2`. `exec 3>&1` makes the shell repeat an error message for ever, in the font
  and on the reference machine alike.
* `` ` `` stands for Enter, because a real newline would split the text run.
