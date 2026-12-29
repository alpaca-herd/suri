<h1 align="center">SURI 控制台</h1>

<p align="center">
	<a href="README.md">English</a>
	&nbsp;&nbsp;&nbsp;|&nbsp;&nbsp;&nbsp;
	<a href="README_zh.md">简体中文</a>
</p>

在浏览器里操作装在字体里的操作系统：左侧是终端，右侧选择字体文件并查看操作指南。界面和操作指南都有中英两种语言。

这是 SURI 仓库的 `frontend` 分支，与主分支没有共同历史，可以单独检出和部署。字体的来历、原理和验证见主分支。

## 运行

需要 Node.js 20.19 以上的 20 版，或 22.12 以上。

```sh
npm install
npm run dev        # 开发
npm run build      # 输出到 dist/，可放到任意静态服务器的任意目录
npm run preview    # 预览构建结果
```

页面必须通过 http 访问，不能直接双击打开文件。

## 工作方式

- 字体没有记忆。一个会话就是到目前为止的全部按键，每次改动都让字体从头重放一遍。
- `src/engine/worker.js` 在 Web Worker 里把这行文字画到离屏画布上。计算由浏览器自带的字体引擎在排版时完成，脚本只提供文字、读出画面。放在 Worker 里是因为一次排版要几秒，不能卡住页面。
- 屏幕宽度由第一个字符决定，共九档，从 32 列到 112 列。超出宽度的文字由字体里的系统换行。
- 字体的字形是 5×7 点阵，画完后按像素读回文字，用于复制、滚动和判断状态。
- 启动后停在空的提示符，不会自动输入任何命令。
- 顶部的 star 数量来自 GitHub 的公开接口，保留一小时。读不到时只显示图标。

## 目录

| 路径 | 内容 |
|---|---|
| `public/fonts/` | 字体文件，从主分支的 `fonts/` 复制 |
| `public/licenses/` | 许可证全文，随页面一起部署 |
| `src/systems.js` | 可选系统的清单 |
| `src/i18n.js` | 页面上的全部文字，中英各一份 |
| `src/manuals/` | 各系统的操作指南（Markdown）。标为 `run` 的代码块可以一键送进终端 |
| `src/engine/` | 会话、绘制与字体信息 |
| `src/components/` | 终端、字体选择、操作指南 |

添加一个系统：把字体放进 `public/fonts/`，两种语言各写一份指南，在 `src/systems.js` 里加一项，并在 `src/i18n.js` 里补上它的文字。

## 许可证

代码与文档使用 [MIT 许可证](LICENSE)，作者白鞋油。下列文件例外，许可证全文在 `public/licenses/`，会随页面一起部署：

| 文件 | 许可证 |
|---|---|
| `public/fonts/Alpine.ttf` | [GPL-2.0-only](public/licenses/GPL-2.0-only.txt)，因为含有 BusyBox，而它只允许这一个版本。另含 [musl](public/licenses/musl-COPYRIGHT.txt)（MIT）。源码见主分支的 `third_party/busybox/` |
| `public/fonts/Linux.ttf` | [GPL-2.0-only](public/licenses/GPL-2.0-only.txt)，因为含有 Linux 与 BusyBox，而它们只允许这一个版本。另含 [musl](public/licenses/musl-COPYRIGHT.txt)（MIT）。源码见主分支的 `third_party/linux/` 和 `third_party/busybox/` |
| `public/fonts/CPM.ttf` | [DRDOS, Inc. 的授权](public/licenses/LicenseRef-CPM.txt)，自写部分为 MIT |
| 构建结果里的 IBM Plex 字体 | [OFL-1.1](public/licenses/IBM-Plex-OFL-1.1.txt) |
| `src/components/RepoLink.vue` 里的两个图标，来自 GitHub 的 Octicons | [MIT](public/licenses/Octicons-MIT.txt)，© GitHub Inc. |
| 构建结果里的程序库 | 构建时汇总到 `dist/licenses/packages.md` |
