"""web/cpm.html: the original CP/M 2.2 on one editable line of text."""
from cpm_font import FONT, PAD
from gm8080 import SCRIPTS
from terminal_web import WEB, page

PADDING = 16000   # 4096 operations per character in shipping browsers, 32760 at most in Firefox
ROWS, WIDTH = 24, 64
SHIPPED = "DIR!TYPE README.TXT!"
NOTES = """
<p class="hint">点一下屏幕，直接打字修改命令。<kbd>!</kbd> 代表回车键。改动后整台机器从冷启动重新跑一遍。</p>
<p class="hint">可以试：<code>DIR!</code>　<code>TYPE HOW.TXT!</code>　<code>USER 1!DIR!</code>　<code>DIR!TYPE README.TXT!</code></p>
<h2>这是什么</h2>
<p>屏幕上的字全部由一个 TrueType 字体算出来。1979 年的 CP/M 2.2 原版机器码，每条 8080 指令对应一条标准的字形替换规则；寄存器、内存和磁盘内容都是字形。页面不含脚本。</p>
<dl>
<dt>原版部分</dt><dd>命令处理器 CCP 和文件系统 BDOS，5,632 字节，未改一个字节</dd>
<dt>自写部分</dt><dd>BIOS。每台 CP/M 机器本来就要自带一份</dd>
<dt>停下的标志</dt><dd>光标 <code>_</code> 表示正在等你输入。没有光标表示浏览器的排版预算用完了，出现 <code>?</code> 表示走到了没有翻译的代码</dd>
<dt>做不到的事</dt><dd>不能加载 <code>.COM</code> 程序，磁盘只读。状态不会保存，只会按你写下的命令重放</dd>
</dl>
<p class="hint">CP/M 由 Digital Research 于 1979 年发布。权利人 DRDOS, Inc. 于 2022 年 7 月 7 日授权使用、修改和分发。</p>
"""


RIGHTS = "<p>CP/M 之外的部分由 professor-lee 编写，以 MIT 许可证发布。</p>"


def build():
    return page(WEB / "cpm.html", font=FONT, title="装在字体里的 CP/M 2.2", typed=SHIPPED,
                lead="一行可编辑的文字，一个字体，没有脚本。", columns=WIDTH, padding=PAD * PADDING + SCRIPTS, rows=ROWS,
                label="CP/M 命令，用感叹号代替回车", notes=NOTES, rights=RIGHTS, texts=["LICENSES/LicenseRef-CPM.txt", "LICENSE"])


if __name__ == "__main__":
    out = build()
    print(out, out.stat().st_size, "bytes")
