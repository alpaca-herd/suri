# Experiments

Each script answers one question and writes what it measured to `results/`. The order is the order of the work,
from a single rule to a kernel with a shell. `docs/report.html` draws the conclusions (in Chinese).

| Script | Question | Answer | Result | Needs |
|---|---|---|---|---|
| `exp1_nesting.py` | How deep can rules call each other? | 64 levels work, the 65th is skipped silently | `exp1a_…`, `exp1b_…` | `hb-shape` |
| `exp2_fuel_counter.py` | Does the depth add up along the text? | No. 5,000 places run 10 levels each | `exp2a_…`, `exp2b_…`, `exp2c_…` | `hb-shape` |
| `exp3_reentry.py` | Can one place run again and again? | Yes, if every turn makes the text shorter. Without that, it runs once | `exp3_reentry`, `exp3_selfloop_inc` | |
| `exp4_cross_range.py` | Can a child rule change glyphs behind the range of its parent? | Yes, but a rule may not name such a place itself | `exp4_cross_range` | `hb-shape` |
| `exp5_2tag.py` | Does a rule see what an earlier one wrote? | Yes | `exp5_2tag` | `hb-shape` |
| `exp6_controls.py` | Does a queue read back what was just written? | Yes, 840 inputs agree with an independent tag system | `exp6_controls` | |
| `exp7_budget.py` | Can the work be predicted? | Yes, exactly, for 134 inputs | `exp7_budget` | `tests/setup.sh` |
| `exp8_programs.py` | Can one fixed font run different programs? | Yes, 506 programs and 867 states in between agree | `exp8_programs` | |
| `exp9_kernel.py` | Can the entry of the official kernel be translated? | Yes, up to `setup_vm` | `exp9_kernel` | |
| `exp10_musl.py` | Can real functions of musl? | Yes, ten functions, 2,573 inputs | `exp10_musl` | |
| `exp11_fdt.py` | How far does the kernel get? | 207,245 instructions, to the check of the device tree | `exp11_fdt` | |
| `exp12_demand.py` | What does booting Alpine take? | 124 to 324 million instructions | `exp12_demand` | `tests/setup.sh qemu`, QEMU for riscv64 |
| `exp13_supply.py` | What does a browser grant one layout? | 4,096 operations per character, as predicted to the step | `exp13_supply` | browsers |
| `exp14_candidates.py` | What do smaller systems take? | Minimal Linux 27 million, ELKS 97 million instructions | `exp14_candidates` | as `exp12`, and see its docstring |
| `exp15_cpm.py` | Is `CPM.ttf` right? | Yes, instruction by instruction and on every screen width | `exp15_cpm` | `tests/setup.sh` |
| `exp16_shell.py` | Is `Alpine.ttf` right? | Yes, instruction by instruction. No session shows anything wrong | `exp16_shell` | `tests/setup.sh` |
| `exp17_wide.py` | Do browsers accept tables beyond 64 KB? | Firefox does, Chrome ignores them | `exp17_wide` | `tests/setup.sh`, browsers |
| `exp18_linux.py` | Is `Linux.ttf` right? | Yes. Every instruction that a recorded session runs was followed. No session shows anything wrong | `exp18_linux` | `tests/setup.sh` |
| `exp19_instructions.py` | Are the instructions right that no session runs? | Yes, 31,964 of 32,053 different ones were tested, and every page of memory was visited. It found a mistake, and the windows of `exp18` another. Both are corrected | `exp19_instructions` | |

`results/exp3_before_fix.json` is kept on purpose. It records what `exp3` measured before a mistake in the
experiment itself was corrected.

## Running them

```sh
tests/setup.sh                                 # once: the measuring tools, built from official HarfBuzz sources
.venv/bin/python experiments/exp3_reentry.py   # any of them, from the root of the repository
```

Most take seconds. `exp9` and `exp11` take under a minute, `exp15` half a minute, `exp19` two minutes, and `exp16` and `exp18` about twenty
minutes each on four cores.

The browser tests type into the offline pages with real key events, with page scripting disabled and the
network off, and read the answer from the pixels of a screenshot:

```sh
npm install && npx playwright install firefox  # Chrome is taken from the system
.venv/bin/python tests/terminal.py             # web/cpm.html, web/alpine-shell.html and web/linux.html
npm test                                       # web/alpine.html
```
