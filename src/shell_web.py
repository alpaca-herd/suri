"""web/alpine-shell.html: the official Alpine busybox shell on one editable line of text."""
from gmarm import PAD, SCRIPTS
from shell_font import FONT
from terminal_web import WEB, page

# Firefox shapes at most 32760 characters at once, and each one is worth 4096 operations.
PADDING = 32000
ROWS, WIDTH = 24, 64
SHIPPED = "x=Alpine; echo Hello from $x, $((6*7))`"
NOTES = """
<p class="hint">点一下屏幕，直接打字修改命令。<kbd>`</kbd>（反引号）代表回车键。每次改动都会从提示符处重新执行整行，简单命令约需一两秒，循环多的可达五秒。</p>
<p class="hint">可以试：<code>help`</code>　<code>for i in 1 2 3; do echo $((i*i)); done`</code>　<code>f() { echo got $1; }`f 5`</code></p>
<h2>这是什么</h2>
<p>屏幕上的字全部由一个 TrueType 字体算出来。Alpine Linux 3.25.1 官方 armhf 版 busybox 和 musl 的机器码，未改一个字节，逐条对应成标准的字形替换规则；寄存器、栈和内存都是字形。页面不含脚本。</p>
<dl>
<dt>原版部分</dt><dd>busybox 的 ash shell 与 musl C 库</dd>
<dt>自写部分</dt><dd>几百字节的内核替身：读键盘、写屏幕、分配内存。这里没有运行 Linux 内核</dd>
<dt>起点</dt><dd>字体从 shell 已经启动、正在等第一次按键的状态开始</dd>
<dt>停下的标志</dt><dd>光标 <code>_</code> 表示正在等你输入。没有光标表示浏览器的排版预算用完了，出现 <code>?</code> 表示走到了字体里没有的代码或数据</dd>
<dt>做不到的事</dt><dd>没有文件系统和子进程，所以外部命令、管道和 <code>$(...)</code> 都不可用。<code>printf</code> 的 <code>%e</code>、<code>%f</code>、<code>%g</code> 需要浮点运算，会停在 <code>?</code>。状态不会保存，只会按你写下的命令重放</dd>
</dl>
"""


RIGHTS = """
<p>这个文件含有 BusyBox，因此整体以 GNU 通用公共许可证第 2 版（GPL-2.0-only）发布，不提供任何担保。BusyBox 的作者众多，musl 的作者为 Rich Felker 等人（MIT 许可证），其余部分由 professor-lee 编写。</p>
<p>BusyBox 源码：<a href="https://busybox.net/downloads/busybox-1.38.0.tar.bz2">busybox-1.38.0.tar.bz2</a>，以及 Alpine 的<a href="https://gitlab.alpinelinux.org/alpine/aports/-/tree/670c4c332e98ff2e88db95867c088c82161d1cf5/main/busybox">构建配方与补丁</a>。</p>
"""


def build():
    return page(WEB / "alpine-shell.html", font=FONT, title="装在字体里的 Alpine shell", typed=SHIPPED,
                lead="一行可编辑的文字，一个字体，没有脚本。", columns=WIDTH, padding=PAD * PADDING + SCRIPTS, rows=ROWS,
                label="shell 命令，用反引号代替回车", notes=NOTES, rights=RIGHTS,
                texts=["LICENSES/GPL-2.0-only.txt", "third_party/musl/COPYRIGHT"])


if __name__ == "__main__":
    out = build()
    print(out, out.stat().st_size, "bytes")
