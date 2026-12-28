The terminal runs `ash`, the command line of Alpine Linux 3.25.1, from the official packages. Not one byte of its machine code is changed. Every instruction has been translated into a glyph substitution rule of the font.

## Quick start

The machine starts at the prompt `/ #`. Type a command and press Enter. The examples with a Run button go straight into the terminal.

```run
echo Hello, Alpine
```

See which commands there are:

```run
help
```

### Keys

| Key | What it does |
|---|---|
| Enter | Runs the line |
| Backspace | Deletes the last character of the line, with Ctrl the whole line |
| ↑ ↓ | Go through the lines you typed before |
| Ctrl+L | Resets the session and restarts the machine |

### Status marks

| End of the screen | Meaning |
|---|---|
| `_` | The machine waits for you |
| `?` | It reached code or data that the font does not contain. It stops instead of showing a wrong result |
| No mark | The machine has exited, or the browser's work limit for this layout is used up |

## Variables and arithmetic

```run
name=World; echo "Hello, $name"
```

Arithmetic expansion knows the four operations, remainders, powers, bit operations, comparisons and hexadecimal numbers:

```run
echo $((6*7)) $((2**10)) $((0xff & 0x0f)) $((17%5))
```

Parameter expansion can cut, replace and measure:

```run
x=foobar; echo ${x%bar} ${x#foo} ${x/o/0} ${#x}
```

## Control flow

### Conditions

```run
if [ 3 -lt 5 ]; then echo yes; else echo no; fi
```

```run
case hello in h*o) echo matched;; *) echo other;; esac
```

### Loops

```run
for i in 1 2 3; do echo $((i*i)); done
```

Every turn of a loop adds work to the whole line. Too many turns exceed what the browser grants, see [Work limit](#m-work-limit).

### Functions

```run
greet() { echo "Hi, $1"; }
greet Alpine
```

## Formatted output

```run
printf '%05d|%-6s|%x\n' 42 abc 255
```

`%e`, `%f` and `%g` need floating point arithmetic, which the font does not have. The machine stops at `?`.

## Built-in commands

These are part of the shell and need no other program:

`.` `:` `[` `[[` `alias` `bg` `break` `cd` `command` `continue` `echo` `eval` `exec` `exit` `export` `false` `fg` `getopts` `hash` `help` `history` `jobs` `kill` `let` `local` `printf` `pwd` `read` `readonly` `return` `set` `shift` `source` `test` `times` `trap` `true` `type` `ulimit` `umask` `unalias` `unset` `wait`

## Limits

### No files and no processes

Commands such as `ls` and `cat` are separate programs. They would have to be loaded from a disk into a new process. There is no disk here, so you see the shell's own error message:

```run
ls
```

Pipes and `$(…)` need a new process as well and do not work.

### Work limit

A font has no memory. Every key computes the whole session again from the start. A simple command takes one or two seconds, and longer sessions take longer.

Browsers limit the work of one layout. It is enough for about 160,000 machine instructions. Chrome accepts longer texts, so this page tries again with a longer one when the limit is reached. Firefox does not. Reset the session there and type a shorter command.

### Screen

The screen has 50 rows. Its width follows the window, and longer lines go on in the next row. Reset the session when all 50 rows are full.

### Characters that cannot be typed

The backquote `` ` `` stands for Enter in this font and cannot be typed. The same goes for everything beyond ASCII.

## How it works

A font can say "when these glyphs stand next to each other, replace one of them", which normally makes ligatures. Here the state of the processor, its registers and its memory are glyphs, and every machine instruction is one such rule. While the browser lays out this line of text, it applies the rules again and again until none is left to apply. That is how the program runs.

- **Original**: BusyBox 1.38.0-r9 and musl 1.2.6-r7, some 67,000 ARM instructions.
- **Written for this font**: a stand-in for the kernel, 792 bytes, which reads the keyboard, writes to the screen and hands out memory. No Linux kernel runs here.
- **Start**: the font begins where the shell is up and waits for the first key.

The JavaScript of this page only collects the keys, has the browser draw the text and reads the characters off the picture. It takes no part in the computation.

## License

BusyBox is under [GPL-2.0-only](licenses/GPL-2.0-only.txt) and permits no later version, so the font as a whole is too. It comes without any warranty. Source code: [busybox-1.38.0.tar.bz2](https://busybox.net/downloads/busybox-1.38.0.tar.bz2) and Alpine's [build recipe](https://gitlab.alpinelinux.org/alpine/aports/-/tree/670c4c332e98ff2e88db95867c088c82161d1cf5/main/busybox). musl is under the [MIT License](licenses/musl-COPYRIGHT.txt).

This page also uses the IBM Plex fonts ([OFL-1.1](licenses/IBM-Plex-OFL-1.1.txt)) and some [open source packages](licenses/packages.md). Its own code is under the MIT License.
