# Linux inside a font

`fonts/Linux.ttf` is a small ARM computer. It runs Linux 7.3.9 and, as the first process, the official Alpine
Linux 3.25.1 shell. `web/linux.html` is one editable line of text in that font. The page contains no script
and works offline.

`fonts/Alpine.ttf` has the same shell, but its kernel is a stand-in of 792 bytes without files, see `shell.md`.
Here the system calls, the files, `/proc` and the console are the work of the kernel's own code. Both fonts are kept: the
small one answers faster.

## What runs

| Part | Origin |
|---|---|
| Linux 7.3.9 | The official source with a patch of 272 lines, compiled for this machine, GPL-2.0-only |
| BusyBox 1.38.0-r9 and musl 1.2.6-r7, armhf | Unmodified machine code of the official packages, GPL-2.0-only and MIT |
| `/etc` | Five files of the same Alpine release |

`third_party/linux/suri/` has the patch, the configuration and the build script, and `NOTICE.md` says where the whole source is.
Anyone who publishes the font distributes Linux and BusyBox and must offer their source.

## The machine

An ARMv6 processor without memory management, interrupts or clock, 16 MB of memory, and one device. Four breakpoint
instructions do what ordinary ones cannot:

| Instruction | Effect |
|---|---|
| `bkpt 1` | Show the character in r0 |
| `bkpt 2` | Wait for a key and return it in r0 |
| `bkpt 3` | Halt |
| `bkpt 4` | Clear the 256 bytes at r0 |

The driver for it, `arch/arm/mach-suri/suri.c`, is most of the patch. It wraps long lines, turns tabs into spaces and echoes keys, as
the terminal of a real kernel does. Three further changes:

* A font needs at least one glyph for each word of memory that can change. So when the shell first waits for a key, the driver
  takes away all free memory but 64 KB, as a balloon driver does in a virtual machine.
* The table for file names that are being looked up has 4 entries instead of 1,024. There is only one task to look.
* `mm/mmap_lock.c` of this release does not compile without memory management. One function moves out of an `#ifdef`.

From its first instruction to the first prompt the kernel takes 8,134,537 instructions. A browser grants one line of text
two million at best. So the font begins at the first prompt, with the memory of that moment. As in `Alpine.ttf`, the first
character of the line picks one of nine screen widths.

## What the font contains

| | |
|---|---|
| Instructions | 157,569, of these 90,994 in the kernel |
| Not translated | 437. None of them is run by any recorded session |
| Constants, memory | 86,041 and 55,616 words |
| Glyphs, lookups | 65,282 and 5,644 |
| File size | 28.8 MB |

The font cannot hold the whole kernel, which has some 475,000 instructions. The build (`src/linux_font.py`) starts from 62 recorded sessions and
takes along what other commands are likely to need:

* Kernel code: every function that a session runs, whole. Every function in a table that a session uses: a file system, for example, has
  one for each kind of file. The handler of every system call that the programs can make. Then what all these call or refer to, the
  smallest first, until the glyph ids are used up.
* Program code: everything that can be reached, as in `Alpine.ttf`, also through the pointers in the memory of the programs.
* Memory: whatever a session writes to and its neighbourhood, the free 64 KB, the files that come with the release, the tables whose use
  depends on file names, and the objects that the kernel would hand out next. For these its own allocator is called, on an
  emulator that is thrown away afterwards. What is left goes to whole pages, the busiest first. There is an end to it: the engine
  matches at most 64 glyphs in one rule, so a rule cannot count more than 58 groups of 960 words.
* Constants: what a session reads, and what the code or a table of the kernel refers to.

## How it differs from Alpine.ttf

`src/gmlinux.py` builds on the translator of `Alpine.ttf`:

* **Two modes.** The glyph for the flags stands for the whole status register. Programs and kernel share the STATE glyphs, and the
  flags tell which rule is meant. So there is room for twice as many addresses.
* **One stack.** A system call always finds the kernel's stack empty. Its words lie on top of those of the program, and the
  other stack pointer waits in a register of its own. There is no change of tasks.
* **More memory.** The glyph in front of a group of 960 words tells which word of a page is meant. That takes one lookup for each page and one
  for each word instead of one for each pair.
* **Cheap waiting.** While the user types, the machine waits, but the engine still goes over the whole text for every round. All rounds
  begin at one glyph that nothing else uses, so its first test already skips the others. An empty prompt takes 0.2 s.

## Evidence

`results/exp18_linux.json`, with the ARM emulator Unicorn 2.1.4 as the reference:

* A single-step build with the same rules was followed for 558,664 instructions in 560 windows. The registers of both modes, the status
  register, both stacks and the other memory agree wherever the two can be compared, 559,224 times. The windows are chosen so that
  together they run all 48,931 different instructions that any recorded session runs. Two sessions are followed from the first
  instruction to the last. Most windows have only that part of the memory on their tape that they use, one font in eight has all of it.
* `results/exp19_instructions.json`: sessions run only part of the font. So every different instruction word in it that is not a jump, 32,053 of
  them, went into programs with random registers and valid pointers, and these were followed in the same way for 97,707 steps. 31,964 could be
  tested, and all of them are right. Of the others most are data between the code, or have no rule and stop the machine. The same
  experiment visits the whole memory: one word on each of the 3,474 pages of the tape is read, written and read again, and one word in
  each of 1,463 ranges of constants is read.
* Of 323 sessions, run with the HarfBuzz revision of the browsers, 309 end with the reference screen. 11 are cut short, because they are too
  long. Three stop with the mark: one handles a signal, which the font cannot do, and two need something that the font does not have. None shows anything wrong. 53 of them were run again with HarfBuzz 15.2.0, with the same result.
* 209 of the 323 fit into the work budget of Firefox. Longer ones need Chrome.
* Two more commands need what the font cannot do, a handler for a signal and a second program. Both stop the machine with the mark, and
  everything in front of it is right.

`results/terminal_linux.json`: Chrome 159.0.8154.112 and Firefox 162.0.1, page scripting disabled, network off.
Commands are typed with real key events. The screen is read from screenshot pixels and equals the
reference in 9 of 9 cases in each browser.

### Commands that nobody prepared for

As with `Alpine.ttf`, lists of 30 commands were written down before the font of that day was tried on them.

| List | On the first run | What failed | Now | Within the budget of Firefox |
|---|---|---|---|---|
| First | 28 of 30 equal | One was too long. One stopped: it makes eight files. The font did not have the records of all pages that these need, and later its rules did not reach them | 29 equal, 1 too long | 17 |
| Second | 27 of 30 equal | One was too long. Two stopped: `[ -d /proc/1 ]` calls a function that is reached only through a table, and two files open at once took an object that no session had used | 29 equal, 1 too long | 18 |
| Third | 29 of 30 equal | One stopped: it writes to `/etc/hostname`, and the font had the contents of the files that come with Alpine as constants | 30 equal, 0 too long | 21 |
| Fourth | 27 of 30 equal | One was too long. Two stopped: `RANDOM` has a function that the shell finds through a pointer in its memory, and a handler for a signal is something that this font cannot do | 28 equal, 1 too long, 1 stops | 20 |
| Fifth | 28 of 30 equal | Two stopped: writing to `/etc/passwd` changes the kernel's record of that file, which the font has as a constant, and `/proc/stat` needs code that looks for interrupts | the same | 17 |

The stops led to the rules about tables, about objects that the kernel would hand out next, about files and about pointers. The fifth list was
written after that, and nothing was tuned on it. No command on any list ever showed something wrong.

## Limits

* One process. The kernel can start a second program without memory management, but the font has only one kernel stack and too little
  memory. So there are no external commands. Pipes and `$(...)` need `fork`, which such a kernel refuses:
  `can't fork: Invalid argument`.
* A program cannot handle a signal, as with `trap` and `kill`. The kernel would write below the program's stack pointer, where the font has
  no words. Signals that are ignored do no harm.
* The 64 KB of free memory hold a dozen small new files. `experiments/exp18_linux.py` makes eleven and lists them. For more, the font
  lacks some of the objects that the kernel would use, and it stops with the `?`.
* No floating point arithmetic, and no flag for saturated sums (Q), which nothing in the font asks for.
* Whatever the font does not contain stops the machine with a visible `?`. No rule accepts an unknown value, so it does not go
  on with a wrong one.
* Nothing persists. Every edit replays the whole line from the first prompt.
* One shaping call has a fixed work budget, 4,096 operations per character in both browsers. An instruction takes some 1,100, and several
  times as many when it goes to memory far back on the tape. Firefox shapes 32,760 characters at once, enough for about 100,000
  instructions. Chrome takes all 64,000 characters of the page and gets twice as far.
