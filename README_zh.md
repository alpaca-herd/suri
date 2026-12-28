<h1 align="center">SURI</h1>

<p align="center">
	<a href="README.md">English</a>
	&nbsp;&nbsp;&nbsp;|&nbsp;&nbsp;&nbsp;
	<a href="README_zh.md">简体中文</a>
</p>

<p align="center" style="color:gray;">
	Shaping Used to Run Instructions：在字体里运行操作系统。
</p>

<p align="center">
    <img src="docs/evidence/alpine-shell.png" alt="Alpine Linux 的 shell 在 Chrome 里运行，屏幕由字体算出" width="760">
</p>

上面的屏幕其实是**一行文字**。浏览器排版这行文字时，字体的字形替换规则运行了 Alpine Linux 官方的 `ash`，并把结果画了出来。没有 JavaScript，没有 WebAssembly，浏览器也没有改动。

## 试一试

用 Chrome 或 Firefox 打开下面的文件，点一下屏幕就能打字。不需要联网，也不需要安装任何东西。

| 页面 | 系统 | 回车键 |
|---|---|---|
| [`web/alpine-shell.html`](web/alpine-shell.html) | Alpine Linux 3.25.1 的 shell（BusyBox 1.38.0 + musl 1.2.6） | `` ` `` |
| [`web/cpm.html`](web/cpm.html) | 1979 年的原版 CP/M 2.2 | `!` |
| [`web/alpine.html`](web/alpine.html) | 早期实验：双计数器解释器、musl 函数、Linux 内核入口 | |

更完整的操作界面在 [`frontend`](../../tree/frontend) 分支，带操作指南和字体选择，有中英两种界面。

## 它怎样运行

字体可以规定“看到某几个字形相邻时，把其中一个换成别的”，这本来用于连字。SURI 把处理器状态、寄存器和内存都写成字形，把每条机器指令翻译成一条这样的规则。排版引擎反复套用规则，程序就跑了起来。

机器码来自官方软件包，一个字节都没有改。Alpine 这边只有内核是自己写的替身，792 字节，负责键盘、屏幕和内存。**没有运行 Linux 内核**，也没有文件系统和子进程。

原理、证据和走过的弯路见[实验报告](docs/report.html)，设计细节见 [docs/shell.md](docs/shell.md) 和 [docs/cpm.md](docs/cpm.md)。

## 验证

| | Alpine | CP/M |
|---|---|---|
| 与独立模拟器逐条对照的指令 | 643,284 | 189,697 |
| 画面与参考机一致的会话 | 110 / 111，另 1 个过长被截断 | 39 / 39 |
| 算错的会话 | 0 | 0 |
| Chrome 159、Firefox 162 从截图像素读出的画面 | 各 9 / 9 | 各 6 / 6 |

## 限制

- 字体没有记忆，每按一个键都从头重放整个会话。简单命令约需一两秒。
- 浏览器限制一次排版的运算量，页面能跑完约 16 万条指令的会话。
- 遇到字体里没有的代码或数据，机器会停下并显示 `?`，不会给出错误结果。
- 只在 Linux 上的 Chrome 与 Firefox 验证过。

## 仓库结构

| 路径 | 内容 |
|---|---|
| [`fonts/`](fonts) | 成品字体，`fonts/experiments/` 是只供实验用的小字体 |
| [`web/`](web) | 离线页面，每个都是内嵌字体的单个文件 |
| [`src/`](src) | 翻译器、字体生成器和参考机 |
| [`experiments/`](experiments) | 17 个实验及其[说明](experiments/README.md) |
| [`results/`](results) | 实验结果（JSON） |
| [`tests/`](tests) | 浏览器测试和测量工具 |
| [`docs/`](docs) | 报告与设计文档 |
| [`data/`](data) | 从官方软件包摘出的片段与内核配置 |
| [`third_party/`](third_party) | GPL 组件的对应源码与构建配方 |

## 构建

需要 Python 3.12 以上、HarfBuzz 15.2.0、clang 与 lld。官方软件包会自动下载并核对摘要。

```sh
python -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python src/shell_font.py     # fonts/Alpine.ttf，约一分钟
.venv/bin/python src/shell_web.py      # web/alpine-shell.html
.venv/bin/python src/cpm_font.py       # fonts/CPM.ttf
.venv/bin/python src/cpm_web.py        # web/cpm.html
```

同样的源码会得到逐字节相同的字体。测试方法见 [experiments/README.md](experiments/README.md)。

## 致谢

[Moonotype](https://github.com/Cherry/moonotype)、[Ferristype](https://github.com/WalshyDev/ferristype) 和 [Shellvetica](https://eieio.games/shellvetica/) 先证明了字体可以运行程序，本项目从它们那里学到很多。

## 许可证

除下列文件外，全部内容使用 [MIT 许可证](LICENSE)，作者白鞋油。

| 文件 | 许可证 | 原因 |
|---|---|---|
| `fonts/Alpine.ttf`、`web/alpine-shell.html` | GPL-2.0-only | 含有 BusyBox |
| `fonts/KernelEntry.ttf`、`fonts/EarlyBoot.ttf`、`web/alpine.html`、`data/alpine-*.json` | GPL-2.0-only | 含有 Linux 内核代码片段 |
| `fonts/CPM.ttf`、`web/cpm.html` | [DRDOS, Inc. 的授权](LICENSES/LicenseRef-CPM.txt) | 含有 CP/M 2.2 |
| `third_party/` | 各自的许可证 | 第三方源码 |

各部分的来源、版本和对应源码见 [NOTICE.md](NOTICE.md)。
