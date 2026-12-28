The terminal runs a Linux 7.3.9 kernel. Its first process is `ash`, the official command line of Alpine Linux 3.25.1. System calls, files, `/proc` and the console are the work of the kernel's own code. Every machine instruction has been translated into a glyph substitution rule of the font.

## Quick start

The machine starts at the prompt `/ #`. Type a command and press Enter. The examples with a Run button go straight into the terminal.

```run
echo Hello, Linux
```

Ask the kernel for its version:

```run
read v </proc/sys/kernel/osrelease; echo Linux $v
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
| No mark | The kernel has halted, or the browser's work limit for this layout is used up |

## Files

The root folder holds `bin`, `dev`, `etc`, `lib`, `proc`, `root` and `tmp`. There is no `ls`. A wildcard lists a folder:

```run
cd /etc; echo *
```

Write a file and read it back:

```run
echo 41 >/tmp/n; read n </tmp/n; echo $((n+1))
```

Check that a file exists and is not empty:

```run
x=/tmp/note; echo draft >$x; [ -s $x ] && echo saved in $x
```

There is no `cat`, but you can write one:

```run
show() { while read -r l; do echo "$l"; done; }
show </etc/alpine-release
```

You can also change `/etc/motd` and `/etc/hostname`, which come with the system. A reset brings them back.

## The kernel

### What the kernel tells you

The contents of `/proc` are on no disk. The kernel makes them up when they are read:

```run
read n </proc/self/comm; echo I am $n, process $$
```

```run
[ -d /proc/1 ] && echo process 1 is running
```

This machine has no clock, so its uptime is always zero:

```run
read up idle </proc/uptime; echo up $up seconds
```

### Devices

```run
[ -c /dev/null ] && echo device; [ -L /proc/self ] && echo link
```

### Errors from the kernel

```run
cd /nosuch; echo x >/etc
```

### Halting

The shell is the first process of the kernel. When it exits, the kernel panics and halts. Press Reset to start again:

```run
exit
```

## Variables, loops and functions

The shell is the same program as in `Alpine.ttf`, with the same syntax. Every command also has to run the kernel's part, so it takes longer:

```run
for i in 1 2 3; do echo $((i*i)); done
```

## Limits

### One process

Commands such as `ls` and `cat` are separate programs, which are not here:

```run
ls
```

Pipes and `$(…)` need a copy of the process. A kernel without memory management cannot make one and refuses:

```run
echo one | cat
```

### Memory

There are 64 KB of free memory, enough for about ten more small files.

### What the font does not contain

The whole kernel has some 475,000 instructions. A font has room for 91,000 of them, chosen for common commands. When the machine reaches something else, it stops at `?`. This happens when `trap` is to handle a signal that arrives. There is no floating point arithmetic either.

### Work limit

A font has no memory. Every key computes the whole session again from the start. A simple command takes two or three seconds, one that reads or writes files five or more, and longer sessions take longer.

Browsers limit the work of one layout. In Firefox it is enough for about 100,000 machine instructions. Commands that go through much memory, such as listing `/proc`, use it up sooner. Then reset the session and type a shorter command. Chrome accepts longer texts, so this page tries again with a longer one.

### Screen

The screen has 50 rows. Its width follows the window, and longer lines go on in the next row. Reset the session when all 50 rows are full.

### Characters that cannot be typed

The backquote `` ` `` stands for Enter in this font and cannot be typed. The same goes for everything beyond ASCII.

## How it works

A font can say "when these glyphs stand next to each other, replace one of them", which normally makes ligatures. Here the state of the processor, its registers and its memory are glyphs, and every machine instruction is one such rule. While the browser lays out this line of text, it applies the rules again and again until none is left to apply. That is how the kernel and the program run.

- **Kernel**: compiled from the official source of Linux 7.3.9 with a patch of about 270 lines, most of it a driver for the screen and keyboard of this machine.
- **Programs**: BusyBox 1.38.0-r9 and musl 1.2.6-r7, the machine code of the official packages. Not one byte is changed.
- **Machine**: an ARM computer without memory management, interrupts or a clock, with 16 MB of memory. It exists only inside the font.
- **Start**: booting the kernel takes 8.13 million instructions, more than one layout may use. So the font begins where the kernel is up and the shell waits for the first key.

The JavaScript of this page only collects the keys, has the browser draw the text and reads the characters off the picture. It takes no part in the computation.

## License

Linux and BusyBox are both under [GPL-2.0-only](licenses/GPL-2.0-only.txt) and permit no later version, so the font as a whole is too. It comes without any warranty. The source code of the kernel, the changes and the build script are in [third_party/linux](https://github.com/alpaca-herd/suri/tree/main/third_party/linux). Source code of BusyBox: [busybox-1.38.0.tar.bz2](https://busybox.net/downloads/busybox-1.38.0.tar.bz2) and Alpine's [build recipe](https://gitlab.alpinelinux.org/alpine/aports/-/tree/670c4c332e98ff2e88db95867c088c82161d1cf5/main/busybox). musl is under the [MIT License](licenses/musl-COPYRIGHT.txt).

This page also uses the IBM Plex fonts ([OFL-1.1](licenses/IBM-Plex-OFL-1.1.txt)) and some [open source packages](licenses/packages.md). Its own code is under the MIT License.
