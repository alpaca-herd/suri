"""web/linux.html: a Linux kernel with the official Alpine busybox shell on one editable line of text."""
from gmarm import PAD, SCRIPTS
from linux_font import FONT
from terminal_web import WEB, page

# Each character is worth 4096 operations. Firefox shapes at most 32760 of them at once and takes the rest for other
# text, which is drawn as nothing. Chrome shapes the whole line, so there the longer line lets longer commands finish.
PADDING = 64000
ROWS, WIDTH = 24, 64
SHIPPED = ""
NOTES = """
<p class="hint">点一下屏幕，直接打字。<kbd>`</kbd>（反引号）代表回车键。每次改动都会从提示符处重新执行整行，简单命令约需两三秒，读写文件的命令约需五秒以上。</p>
<p class="hint">可以试：<code>echo hi >/tmp/a; read x </tmp/a; echo $x`</code>　<code>read v </etc/alpine-release; echo Alpine $v`</code>　<code>cd /etc; echo *`</code>　<code>exit`</code></p>
<h2>这是什么</h2>
<p>屏幕上的字全部由一个 TrueType 字体算出来。字体里装着一台没有内存管理单元的 ARM 计算机：Linux 7.3.9 内核，加上 Alpine Linux 3.25.1 官方 armhf 版的 busybox 和 musl。机器码逐条对应成标准的字形替换规则，寄存器、栈和内存都是字形。页面不含脚本。</p>
<dl>
<dt>真内核</dt><dd>系统调用、文件系统、<code>/proc</code> 和控制台都由 Linux 自己的代码完成。内核按这台机器的配置编译，另加一个只有四条特殊指令的屏幕与键盘驱动</dd>
<dt>原版部分</dt><dd>busybox 的 ash shell 与 musl C 库，未改一个字节</dd>
<dt>起点</dt><dd>字体从内核已经启动、shell 正在等第一次按键的状态开始。启动过程约需八百万条指令，超出一次排版允许的工作量</dd>
<dt>停下的标志</dt><dd>光标 <code>_</code> 表示正在等你输入。没有光标表示浏览器的排版预算用完了，出现 <code>?</code> 表示走到了字体里没有的代码或数据</dd>
<dt>做不到的事</dt><dd>不能运行第二个程序，所以没有 <code>ls</code>、<code>cat</code> 这类外部命令，管道和 <code>$(...)</code> 会由内核报错。空闲内存只有 64 KB，约能再放 10 个小文件。状态不会保存，只会按你写下的命令重放</dd>
</dl>
"""

RIGHTS = """
<p>这个文件含有 Linux 与 BusyBox，因此整体以 GNU 通用公共许可证第 2 版（GPL-2.0-only）发布，不提供任何担保。Linux 与 BusyBox 的作者众多，musl 的作者为 Rich Felker 等人（MIT 许可证），其余部分由 professor-lee 编写。</p>
<p>内核源码、改动与构建脚本：<a href="https://github.com/alpaca-herd/suri/tree/main/third_party/linux">third_party/linux</a>，原版见 <a href="https://cdn.kernel.org/pub/linux/kernel/v7.x/linux-7.3.9.tar.xz">linux-7.3.9.tar.xz</a>。BusyBox 源码：<a href="https://busybox.net/downloads/busybox-1.38.0.tar.bz2">busybox-1.38.0.tar.bz2</a>，以及 Alpine 的<a href="https://gitlab.alpinelinux.org/alpine/aports/-/tree/670c4c332e98ff2e88db95867c088c82161d1cf5/main/busybox">构建配方与补丁</a>。</p>
"""


def build():
    return page(WEB / "linux.html", font=FONT, title="装在字体里的 Linux", typed=SHIPPED,
                lead="一行可编辑的文字，一个字体，没有脚本。", columns=WIDTH, padding=PAD * PADDING + SCRIPTS, rows=ROWS,
                label="shell 命令，用反引号代替回车", notes=NOTES, rights=RIGHTS,
                texts=["LICENSES/GPL-2.0-only.txt", "third_party/musl/COPYRIGHT"])


if __name__ == "__main__":
    out = build()
    print(out, out.stat().st_size, "bytes")
