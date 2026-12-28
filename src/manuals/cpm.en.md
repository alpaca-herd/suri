The terminal runs CP/M 2.2, released by Digital Research in 1979 and widely used on personal computers before MS-DOS. The command processor and the file system are the original machine code. Every key you press boots the system again from a cold start.

## Quick start

The system starts at the prompt `A>`, where `A` is the current disk. List the files on it:

```run
DIR
```

Then look at one of them:

```run
TYPE README.TXT
```

Upper and lower case mean the same. Enter runs a command, Backspace deletes, ↑ ↓ go through the history, and Ctrl+L resets the machine.

### Status marks

| End of the screen | Meaning |
|---|---|
| `_` | The machine waits for you |
| `?` | It reached code that is not translated. It stops instead of showing a wrong result |
| No mark | The browser's work limit for this layout is used up |

## Commands

The command processor of CP/M has six commands of its own:

| Command | What it does |
|---|---|
| `DIR` | Lists files, `*` and `?` match any characters |
| `TYPE file` | Shows a text file |
| `USER number` | Changes to user area 0 to 15 |
| `REN new=old` | Renames a file |
| `ERA file` | Deletes a file |
| `SAVE pages file` | Saves memory to a file |

### Wildcards

```run
DIR H*.TXT
```

### User areas

Each user area has its own files. All files on this disk are in area 0, so area 1 shows none:

```run
USER 1
DIR
```

### Unknown commands

The command processor repeats the word that you typed, followed by a question mark:

```run
HELLO
```

This `?` is the answer of CP/M. A new prompt follows it, unlike the mark of a stopped machine.

## Limits

- **The disk is read-only**. `REN`, `ERA` and `SAVE` get the original system's error message `Bdos Err On A: Bad Sector`.
- **`.COM` programs cannot run**. The font contains only the system itself.
- **The exclamation mark cannot be typed**. It stands for Enter in this font.
- The screen has 40 rows. Its width follows the window, and longer lines go on in the next row. Reset the session when it is full.

## How it works

A font can say "when these glyphs stand next to each other, replace one of them". Here the registers of an 8080 processor, its memory and the contents of the disk are glyphs, and every machine instruction is one substitution rule. While the browser lays out this line of text, it applies the rules again and again. That is how the system boots and carries out commands.

- **Original**: the command processor CCP and the file system BDOS, 5,632 bytes.
- **Written for this font**: the BIOS. Every CP/M machine had to bring its own.

## License

DRDOS, Inc., the owner of CP/M, allowed everyone to use, distribute and modify it on 7 July 2022, [see the statement](licenses/LicenseRef-CPM.txt). The BIOS is under the MIT License.

This page also uses the IBM Plex fonts ([OFL-1.1](licenses/IBM-Plex-OFL-1.1.txt)) and some [open source packages](licenses/packages.md). Its own code is under the MIT License.
