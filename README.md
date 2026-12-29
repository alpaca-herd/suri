<h1 align="center">SURI Console</h1>

<p align="center">
	<a href="README.md">English</a>
	&nbsp;&nbsp;&nbsp;|&nbsp;&nbsp;&nbsp;
	<a href="README_zh.md">简体中文</a>
</p>

Operate the systems that run inside a font: a terminal on the left, the font files and a manual on the right. The interface and the manuals are in English and Chinese.

This is the `frontend` branch of the SURI repository. It shares no history with the main branch and can be checked out and deployed on its own. The main branch explains where the fonts come from, how they work and how they were verified.

## Running it

You need Node.js 20.19 or later in the 20 series, or 22.12 and later.

```sh
npm install
npm run dev        # development
npm run build      # writes dist/, which works in any folder of any static server
npm run preview    # shows the result of the build
```

The page has to be served over http. It does not work when opened as a file.

## How it works

- A font has no memory. A session is the list of all keys typed so far, and every change makes the font replay it from the start.
- `src/engine/worker.js` draws that line of text on an offscreen canvas in a web worker. The browser's own font engine does the computing while it lays out the text. The script only supplies the text and reads the picture. It runs in a worker because one layout takes up to several seconds and must not block the page.
- The first character of the line sets the width of the screen, in nine steps from 32 to 112 columns. The system inside the font wraps longer lines.
- The glyphs have 5 × 7 dots. The text is read back from the pixels, for copying, for scrolling and to see the state of the machine.
- The session starts at an empty prompt. No command is typed on its own.
- The number of stars at the top comes from GitHub's public interface and is kept for an hour. Without an answer only the icon is shown.

## Files

| Path | Contents |
|---|---|
| `public/fonts/` | The fonts, copied from `fonts/` of the main branch |
| `public/licenses/` | License texts, deployed together with the page |
| `src/systems.js` | The list of systems |
| `src/i18n.js` | All texts of the page, in both languages |
| `src/manuals/` | The manuals in Markdown. Code blocks marked `run` can be sent to the terminal |
| `src/engine/` | Session, drawing and facts about a font |
| `src/components/` | Terminal, choice of fonts, manual |

To add a system, put its font into `public/fonts/`, write a manual in each language, and add an entry to `src/systems.js` and its texts to `src/i18n.js`.

## License

Code and documents are under the [MIT License](LICENSE), © 2026 白鞋油 (professor-lee), except these files:

| File | License |
|---|---|
| `public/fonts/Alpine.ttf` | [GPL-2.0-only](public/licenses/GPL-2.0-only.txt), because it contains BusyBox, which permits no other version. It also contains [musl](public/licenses/musl-COPYRIGHT.txt) (MIT). The source is in `third_party/busybox/` of the main branch |
| `public/fonts/Linux.ttf` | [GPL-2.0-only](public/licenses/GPL-2.0-only.txt), because it contains Linux and BusyBox, which permit no other version. It also contains [musl](public/licenses/musl-COPYRIGHT.txt) (MIT). The source is in `third_party/linux/` and `third_party/busybox/` of the main branch |
| `public/fonts/CPM.ttf` | [Grant by DRDOS, Inc.](public/licenses/LicenseRef-CPM.txt), our own part is MIT |
| IBM Plex in the result of the build | [OFL-1.1](public/licenses/IBM-Plex-OFL-1.1.txt) |
| Two icons in `src/components/RepoLink.vue`, from GitHub's Octicons | [MIT](public/licenses/Octicons-MIT.txt), © GitHub Inc. |
| Packages in the result of the build | Collected in `dist/licenses/packages.md` |
