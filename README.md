<h1 align="center">SURI</h1>

<p align="center">
	<a href="README.md">English</a>
	&nbsp;&nbsp;&nbsp;|&nbsp;&nbsp;&nbsp;
	<a href="README_zh.md">简体中文</a>
</p>

<p align="center" style="color:gray;">
	Shaping Used to Run Instructions: operating systems that run inside a font.
</p>

<p align="center">
    <img src="docs/evidence/alpine-shell.png" alt="The shell of Alpine Linux in Chrome. The font computed this screen" width="760">
</p>

The screen above is really **one line of text**. While the browser lays out that line, the font's glyph substitution rules run the official `ash` of Alpine Linux and draw what it prints. There is no JavaScript, no WebAssembly and no change to the browser.

## Try it

Open one of these files in Chrome or Firefox, click the screen and type. They work offline and need no installation.

| Page | System | Enter key |
|---|---|---|
| [`web/alpine-shell.html`](web/alpine-shell.html) | The shell of Alpine Linux 3.25.1 (BusyBox 1.38.0 and musl 1.2.6) | `` ` `` |
| [`web/cpm.html`](web/cpm.html) | The original CP/M 2.2 of 1979 | `!` |
| [`web/alpine.html`](web/alpine.html) | Early experiments: a two-counter interpreter, musl functions, the entry of the Linux kernel | |

The [`frontend`](../../tree/frontend) branch has a fuller console with manuals and a choice of fonts, in English and Chinese.

## How it runs

A font can say "when these glyphs stand next to each other, replace one of them", which normally makes ligatures. SURI writes the processor state, the registers and the memory as glyphs, and turns every machine instruction into one such rule. The text engine applies the rules over and over, and the program runs.

The machine code comes from the official packages, and not one byte of it is changed. Only the kernel below Alpine's shell is a stand-in of our own: 792 bytes for keyboard, screen and memory. **No Linux kernel runs**, and there are no files and no child processes.

[docs/shell.md](docs/shell.md) and [docs/cpm.md](docs/cpm.md) describe the design. The [report](docs/report.html) (in Chinese) covers the evidence and the wrong turns.

## Verification

| | Alpine | CP/M |
|---|---|---|
| Instructions compared one by one with an independent emulator | 643,284 | 189,697 |
| Sessions that end with the reference screen | 110 of 111, one is cut short because it is too long | 39 of 39 |
| Sessions that show anything wrong | 0 | 0 |
| Screens read from the pixels of Chrome 159 and Firefox 162 | 9 of 9 in each | 6 of 6 in each |

## Limits

- A font has no memory. Every key replays the whole session. A simple command takes one or two seconds.
- Browsers limit the work of one layout. The page can finish sessions of some 160,000 instructions.
- Code or data that the font does not contain stops the machine with a visible `?`. It does not go on with a wrong value.
- Tested only in Chrome and Firefox on Linux.

## Repository

| Path | Contents |
|---|---|
| [`fonts/`](fonts) | The finished fonts. `fonts/experiments/` holds small ones that only an experiment needs |
| [`web/`](web) | Offline pages, each a single file with its font inside |
| [`src/`](src) | Translators, font builders and reference machines |
| [`experiments/`](experiments) | The 17 experiments and [their guide](experiments/README.md) |
| [`results/`](results) | What they measured, as JSON |
| [`tests/`](tests) | Browser tests and measuring tools |
| [`docs/`](docs) | Report and design documents |
| [`data/`](data) | Excerpts of the official packages, and a kernel configuration |
| [`third_party/`](third_party) | Corresponding source and build recipes of the GPL components |

## Build

You need Python 3.12 or later, HarfBuzz 15.2.0, clang and lld. The official packages are downloaded and checked against their digests.

```sh
python -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python src/shell_font.py     # fonts/Alpine.ttf, about a minute
.venv/bin/python src/shell_web.py      # web/alpine-shell.html
.venv/bin/python src/cpm_font.py       # fonts/CPM.ttf
.venv/bin/python src/cpm_web.py        # web/cpm.html
```

The same sources give the same bytes. See [experiments/README.md](experiments/README.md) for the tests.

## Thanks

[Moonotype](https://github.com/Cherry/moonotype), [Ferristype](https://github.com/WalshyDev/ferristype) and [Shellvetica](https://eieio.games/shellvetica/) showed first that a font can run programs. This project learned a lot from them.

## License

Everything is under the [MIT License](LICENSE), © 2026 白鞋油 (professor-lee), except these files:

| Files | License | Reason |
|---|---|---|
| `fonts/Alpine.ttf`, `web/alpine-shell.html` | GPL-2.0-only | They contain BusyBox |
| `fonts/KernelEntry.ttf`, `fonts/EarlyBoot.ttf`, `web/alpine.html`, `data/alpine-*.json` | GPL-2.0-only | They contain pieces of the Linux kernel |
| `fonts/CPM.ttf`, `web/cpm.html` | [Grant by DRDOS, Inc.](LICENSES/LicenseRef-CPM.txt) | They contain CP/M 2.2 |
| `third_party/` | As stated there | Source code of others |

[NOTICE.md](NOTICE.md) lists origins, versions and the corresponding source code.
