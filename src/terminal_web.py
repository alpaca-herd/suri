"""Write a standalone terminal page: one font, one editable line, no script.

The typed text sits between a start glyph and inert padding, both supplied by CSS, so that
all three are shaped as one run. Browsers add <br> or <div> when a line is emptied or Enter is
pressed. Those must not split the run, so CSS hides or flattens them, and collapsible white space keeps
Chrome from inserting real newlines. Repeated spaces arrive as no-break spaces. Editing the line makes the browser shape it again from the
start. That is the whole input loop.
"""
from base64 import b64encode
from html import escape

from engine import ROOT
from gm import COLUMNS

STYLE = """
:root{color-scheme:dark;--bg:#101412;--panel:#0a0d0b;--ink:#d9e4dc;--dim:#8fa096;--line:#26302a;--glow:#8ff0a4}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--ink);font:16px/1.65 system-ui,"Noto Sans CJK SC",sans-serif}
main{max-width:900px;margin:0 auto;padding:32px 16px 64px}
h1{font-size:26px;line-height:1.3;margin:0 0 6px;font-weight:650}
p{margin:0 0 14px;max-width:44em}
.sub{color:var(--dim)}
.tube{--size:min(20px,calc((100vw - 64px) / WIDTH));height:calc(var(--size) * ROWS + 40px);overflow:hidden;margin:20px 0 10px;
 padding:20px 16px;background:var(--panel);border:1px solid var(--line);border-radius:10px;cursor:text}
.tube:focus-within{border-color:#4d7a5a}
.line{display:block;height:100%;outline:0;white-space:nowrap;caret-color:transparent;color:var(--glow);
 font:400 var(--size)/1 Guest;letter-spacing:0;word-spacing:0;font-kerning:auto;font-feature-settings:"calt" 1;
 font-synthesis:none;-webkit-user-select:text;user-select:text}
.line::selection{background:transparent}
.line>*{display:inline}
.line br{display:none}
.line::before{content:"START"}
.line::after{content:"PADDING"}
.hint{color:var(--dim);font-size:14px}
code,kbd{font:14px/1.5 ui-monospace,"DejaVu Sans Mono",monospace;color:#bfe8c9;overflow-wrap:anywhere}
kbd{border:1px solid var(--line);border-radius:4px;padding:1px 6px}
dl{display:grid;grid-template-columns:max-content 1fr;gap:4px 18px;margin:18px 0}
dt{color:var(--dim)}dd{margin:0}
h2{font-size:18px;margin:28px 0 8px}
details{margin-top:28px;color:var(--dim);font-size:14px}
pre{white-space:pre-wrap;font:12px/1.5 ui-monospace,"DejaVu Sans Mono",monospace}
@media(max-width:520px){dl{grid-template-columns:1fr}dd{margin-bottom:8px}}
"""


def page(path, *, font, title, lead, typed, columns, padding, rows, notes, label, rights, texts):
    """columns: the screen width that the font shall use. Every glyph is 0.6 em wide, and the cursor may stand
    behind the last column. rights: who owns what. texts: licence files, shown in full."""
    face = b64encode(font.read_bytes()).decode()
    style = STYLE.replace("ROWS", str(rows)).replace("WIDTH", f"{0.6 * (columns + 1):.1f}").replace("START", COLUMNS[columns]).replace("PADDING", padding)
    legal = "\n".join(f"<pre>{escape((ROOT / t).read_text())}</pre>" for t in texts)
    html = f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{escape(title)}</title>
<style>@font-face{{font-family:Guest;src:url(data:font/ttf;base64,{face}) format("truetype");font-display:block}}
{style}</style></head>
<body><main>
<h1>{escape(title)}</h1>
<p class="sub">{lead}</p>
<div class="tube"><span class="line" id="line" contenteditable="true" spellcheck="false" autocapitalize="off"
 autocomplete="off" role="textbox" aria-label="{escape(label)}">{escape(typed)}</span></div>
{notes}
<details><summary>许可证与源码</summary>
{rights}
{legal}
</details>
</main></body></html>
"""
    path.write_text(html, encoding="utf-8")
    return path


WEB = ROOT / "web"
