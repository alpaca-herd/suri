"""Build a single offline HTML file. No script, service worker, host interpreter or network."""
import base64
from html import escape
from pathlib import Path
from engine import ROOT, FONTS
from linux_entry import text_for
import boot_fdt

WEB = ROOT / "web"
LAB = WEB / "alpine.html"
FACES = {"Counters":"Counters.ttf","Musl":"MuslRV.ttf","Entry":"KernelEntry.ttf","Early":"EarlyBoot.ttf"}
HARTS = [7,0,3]
# The three official device trees, exactly the inputs of exp11. Every instruction runs.
FDT_STEPS = 207245
BOARD_LABELS = ["VisionFive 2","Jupiter","BeagleV"]
# (operation, short caption, initial text, suggested experiment)
LIB = [
    ("strcmp", "比较两个字符串", "@CAlpine|Alps;~~",
     "把右侧的 <code>Alps</code> 改成 <code>Alpine</code>。两个字符串相同时返回 00。原例首个不同字节是 i 和 s，相减得到 −10，低字节为 F6。"),
    ("memcmp", "按长度比较字节", "@M2abc|abd;~",
     "M 后第一位是比较长度。把 <code>2</code> 改为 <code>3</code>，第三个字节开始参与比较，返回值从 00 变为 FF。"),
    ("toupper", "转为大写", "@Ua~",
     "把小写 <code>a</code> 换成另一个英文字母。结果是大写字母的十六进制编码。可输入 <code>@U#61~</code> 验证两种编码等价。"),
    ("isdigit", "判断数字", "@D7~",
     "把 <code>7</code> 换成 <code>Z</code>。数字返回 01，其他字节返回 00。也可以把 D 换成 A 来判断字母。"),
]
CPU = [
    ("R W", "逐位回显", "@1010RWRWRWRW!~",
     "修改 <code>1010</code> 的任一位。R 读入一位，W 输出一位。删除输入中的一位会触发 EOF。"),
    ("S | L", "跨命令存取", "@10RSRS|LWLW!~",
     "第一段读入并依次保存 1、0。竖线右边的第二段按后进先出顺序读回它们。改变输入位，观察顺序变化。"),
    ("a ;", "减一与回跳", "@xxxWa;W!~~",
     "W 写一位，a 在 A 非零时减一并跳回第 0 条指令。增加或删除一个 <code>x</code>，观察循环次数。"),
    ("J ;", "持续循环", "@J;~",
     "无限回跳会用完时钟并显示 WAIT。把 <code>J;</code> 换成 <code>AW!</code>，程序就能写一位并停机。"),
]


def face_css():
    for name, file in FACES.items():
        src = base64.b64encode((FONTS/file).read_bytes()).decode()
        yield f"@font-face{{font-family:{name};src:url(data:font/ttf;base64,{src}) format('truetype');font-display:block;}}"


def sample_modes(group, samples):
    for i in range(len(samples)):
        yield f"#pl-{group}:has(#s-{group}{i}:checked) #e-{group}{i}{{display:block}}"
    for h in HARTS:
        yield f"#pl-boot:has(#hart{h}:checked) #k{h}{{display:block}}"
    for i in range(len(BOARD_LABELS)):
        yield f"#pl-boot:has(#board{i}:checked) #f{i}{{display:block}}"


def panel(group, samples, help_title, help_body):
    editors,selectors = [],[]
    for i,(title,detail,text,hint) in enumerate(samples):
        name = group+str(i)
        selectors.append(f"""<input class="switch" type="radio" name="case-{group}" id="s-{name}" {'checked' if i==0 else ''}>
<label class="choose" for="s-{name}"><span><b>{title}</b><small>{detail}</small></span></label>""")
        info = "a0 / 低 8 位" if group=="lib" else "标准输出 / 位流"
        label = "RV64 · MUSL" if group=="lib" else "2CM · I/O"
        editors.append(f"""<form class="editor" id="e-{name}" autocomplete="off">
<button type="submit" disabled hidden></button>
<h2 class="spread headline"><span class="mono">{title}</span><span>{detail}</span></h2>
<input id="m-{name}" type="checkbox" class="switch mode" aria-label="编辑输入，取消勾选查看结果">
<div class="readout-box">
 <div class="spread phases"><span class="signal"><span class="reading">字形输出</span><span class="writing">输入文本</span></span><span>{label}</span></div>
 <input class="program {group}" id="x-{name}" type="text" dir="ltr" autocomplete="off" autocapitalize="off"
        spellcheck="false" maxlength="100" aria-label="{title} 输入文本" value="{escape(text)}">
 <div class="flow"><span class="viewnote">{info}</span><span class="writing">ASCII</span></div>
 <label class="cover" aria-label="编辑 {title}" for="m-{name}"></label>
</div>
<div class="spread actions"><div class="controls">
<label for="m-{name}" class="action"><span class="edit">编辑输入</span><span class="go">执行</span><span aria-hidden="true">→</span></label>
<button type="reset" class="reset">恢复示例</button></div><small>单次整形 · calt</small></div>
<p class="tip"><strong>试一试　</strong>{hint}</p>
</form>""")
    return f"""<section class="panel" id="pl-{group}" aria-label="{help_title}">
<div class="lab">
  <div class="rack">{''.join(editors)}</div>
  <div class="examples"><h3>切换示例</h3>{''.join(selectors)}</div>
</div>
<details class="notes"><summary>{help_title}</summary>{help_body}</details>
</section>"""


def fdt_block():
    selectors, cases = [], []
    for i,label in enumerate(BOARD_LABELS):
        selectors.append(f"""<input class="switch" type="radio" name="board" id="board{i}" {'checked' if i==0 else ''}>
<label for="board{i}">{label}</label>""")
        text = boot_fdt.text_for(boot_fdt.HEADERS[i],FDT_STEPS,HARTS[i],block=7)
        cases.append(f'<div class="bootcase fdt" id="f{i}" dir="ltr">{text}</div>')
    return f"""<details class="detail start" id="run-fdt">
      <summary>执行 207,245 条指令，读取设备树头</summary>
      <div class="readout-box">
        <div class="spread phases"><span class="signal">字形输出</span><span>RV64 · FDT</span></div>
        {''.join(cases)}
        <div class="flow">探测函数返回值 / 十六进制</div>
      </div>
      <div class="bootSelect"><strong>开发板</strong>{''.join(selectors)}</div>
      <p>从同一入口继续，执行 <code>setup_vm</code> 的开头，再进入设备树头检查函数。检查通过后返回设备树的总字节数。三块板子只换了末尾 40 字节的输入，字体相同。</p>
      <p>看到 <code>FDT</code> 和八位数字才算完成。此处只检查了文件头，还没有遍历设备树。</p>
    </details>"""


def kernel_panel():
    selectors, cases = [], []
    for h in HARTS:
        selectors.append(f"""<input class="switch" type="radio" name="hart" id="hart{h}" {'checked' if h==7 else ''}>
<label for="hart{h}">{h}</label>""")
        cases.append(f'<div class="bootcase" id="k{h}" dir="ltr">{text_for(207024,h,8)}</div>')
    return f"""<section class="panel" id="pl-boot" aria-label="Linux 内核入口">
<div class="lab">
  <div class="rack">
    <h2 class="headline spread"><span class="mono">_start → setup_vm</span><span>Linux 7.3.9</span></h2>
    <p>执行 Alpine 官方内核的入口片段。字体执行清零循环，保存硬件线程编号，计算下一跳地址。到达 <code>setup_vm</code> 的第一条指令前暂停。</p>
    <p class="fine">此项排版可能占用数秒。建议在桌面浏览器上运行。当前还没有进入 Linux 用户空间。</p>
    <details class="detail start" id="run-kernel">
      <summary>执行 207,024 条指令</summary>
      <div class="readout-box">
        <div class="spread phases"><span class="signal">字形输出</span><span>RV64 · LINUX</span></div>
        {''.join(cases)}
        <div class="flow">目标命中 / 写回编号</div>
      </div>
      <div class="bootSelect"><strong>硬件线程编号</strong>{''.join(selectors)}</div>
      <p>看到 <code>CALL</code> 和所选编号，表示字体已计算出目标地址，并显示了存储指令写入的编号。每次切换会重新整形。</p>
      <p>看到 WAIT、FAIL、其他字符或空白，都不算完成。不同浏览器可能限制单次排版的长度或工作量。</p>
    </details>
    {fdt_block()}
    <p class="tip"><strong>输入格式　</strong>起始符 K，随后是 25,878 个相同的下划线和一位编号。每个下划线提供 8 个时钟，输入不含中间配置。当前内存模型只覆盖顺序清零和一次独立写入。</p>
  </div>
  <aside class="examples"><h3>核对位置</h3>
  <ol class="steps"><li>内核镜像入口<small>0x80200000</small></li>
  <li>进入清零循环<small>0x8020112C</small></li>
  <li>写入硬件线程编号<small>0x8204E0E0</small></li>
  <li>调用 setup_vm<small>0x80E079F8</small></li>
  <li>设备树头检查返回<small>0x81035B2A</small></li></ol></aside>
</div>
<details class="notes"><summary>如何判断运行到了哪一步</summary>
<p>从官方镜像提取 33 条静态指令，构建时翻译为 OpenType 字形替换。运行时，字体完成 68,998 次连续的八字节清零、更新寄存器并判断分支。尾部间接跳转必须命中预期地址。第一项在 setup_vm 之前停下。</p>
<p>第二项沿用同一入口，共翻译 189 条静态指令，把 44 个八字节内存字保存为字形。内存地址与预期不符时停机报错。</p>
<p>页面只显示完成状态和一位存储内容，或函数返回值。独立测试会把中间寄存器、写入范围和控制流位置与原始 RISC-V 机器码的执行结果比较。</p></details>
</section>"""


def main():
    css = "\n".join([*face_css(),(WEB/"lab.css").read_text(),
                     *sample_modes("lib",LIB), *sample_modes("cpu",CPU)])
    lib = panel("lib", LIB, "输入格式与 10 个库函数", """
<p>输入 <code>@</code>、大写功能码和参数，再加时钟。<code>.</code> 提供一条客体指令，<code>~</code> 提供 32 条。WAIT 表示仍需时钟。RET 后显示 a0 寄存器的低 8 位，按十六进制读。完整值由测试读取。</p>
<p>功能码 A、N、D、I、H、B 分别判断字母、字母或数字、数字、ASCII、大写字母和小写字母。U 转大写，L 转小写。字节可写为 <code>#HH</code>，其中 H 为大写十六进制数字。控制符和空格也用此写法。</p>
<p><code>@Cabc|abd;~</code> 执行 strcmp。<code>@M3abc|abd;~</code> 执行 memcmp，长度为一位十六进制数字。每个输入区最多 15 字节并补一个零字节。超出读取范围会报告 ERR。请使用单行 ASCII，输入结构错误时结果无效。</p>""")
    cpu = panel("cpu", CPU, "双计数器机器的指令表", """
<p>起始符 <code>@</code> 后的 x、y 个数分别是 A、B 的初值。再写输入位、程序和时钟。一个点推进一步解释器，<code>~</code> 提供 32 步。客体指令可能需要多步。OK 表示正常结束，WAIT 表示时钟耗尽，EOF 表示读取空队列或空栈。</p>
<p>A、B 给对应计数器加一。小写 a、b 在计数器非零时减一并跳转，为零则顺序执行。J 无条件跳转。地址由若干冒号和一个分号组成，冒号数量即从零开始的目标指令编号。<code>J:;</code> 跳至第 1 条。</p>
<p>R、L 分别从输入队列和存储栈读一位加到 A。W、S 在 A 非零时扣一并输出或保存 1，A 为零则写 0。竖线把控制交给下一段，感叹号刷出结果。修改原文会从头回放，刷新后没有独立的磁盘状态。</p>""")
    notices = "\n".join((ROOT/name).read_text() for name in
                         ("third_party/musl/COPYRIGHT","LICENSES/GPL-2.0-only.txt"))
    LAB.write_text(f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; font-src data:; img-src data:; script-src 'none'; base-uri 'none'; form-action 'none'">
<title>Alpine 字体实验台</title>
<style>{css}</style></head>
<body><header class="top"><div class="wrap">
<div class="brand"><svg viewBox="0 0 36 32" aria-hidden="true"><path d="M0 27h7v-7h7v-7h7V6h7v7h-7v7h-7v7H7v5H0zM0 6h7v7H0zm7-6h7v6H7zm14 25h7v-6h7v13H21z"/></svg>字形实验室</div>
<div class="rail"><span class="stamp">OpenType / GSUB</span><span class="badge">单文件离线版</span><a href="#about">运行说明 ↓</a></div></div></header>
<main class="wrap">
<div class="intro spread"><div><h1>Alpine 字体实验台</h1>
<p>编辑一行文本，观察字体算出的结果。页面只处理输入和显示，计算由浏览器排版时完成。</p></div>
<div class="mono">ALPINE 3.25.1<br>RISC-V / 64 BIT</div></div>
<input class="switch" type="radio" name="tab" id="lib" checked>
<input class="switch" type="radio" name="tab" id="boot">
<input class="switch" type="radio" name="tab" id="cpu">
<nav class="tabs" aria-label="实验选择">
<label for="lib"><small>01</small>musl 库函数</label>
<label for="boot"><small>02</small>内核入口</label>
<label for="cpu"><small>03</small>可编程机</label>
</nav>
{lib}
{kernel_panel()}
{cpu}
<section id="about"><details class="detail">
<summary>运行说明与当前边界</summary>
<p>实验页内嵌四份 TrueType 字体，可断网打开。选中一个示例，点击“编辑输入”，修改文本后点“执行”。复制单元格得到的是原文。看不到点阵字、只有原文或出现异常重复字形，说明当前环境没有正确执行整形。</p>
<p>库函数和内核片段分别来自 Alpine 3.25.1 的 riscv64 最小根文件系统与 U-Boot 镜像。构建期先把指令翻译为字体规则。内核和库函数分别运行，尚未启动整套 Alpine。可编程机使用独立的双计数器指令集。</p>
<p>不加载脚本、Wasm 或服务器代码。使用桌面浏览器的标准字体设置。文本分段、字体替换、字距变化或浏览器工作量上限都可能影响结果。</p>
<details class="detail"><summary>客体代码许可</summary><pre style="white-space:pre-wrap;overflow-wrap:anywhere;font-size:12px">{escape(notices)}</pre></details>
</details></section>
</main>
<footer class="wrap spread"><p>当前可运行内核入口片段和独立库函数。完整 Alpine 启动仍是长期目标。</p><span class="mono">NO JS / NO WASM</span></footer>
</body></html>
""",encoding="utf-8")
    print(LAB.name, LAB.stat().st_size, "bytes")


if __name__=="__main__":
    main()
