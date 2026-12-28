"""Do browsers accept the extended layout tables, which lift the limit of 64 KB for the lookup list?

HarfBuzz knows version 1.2 of GSUB with 32-bit offsets. It would allow ten times as many lookups. The rules of
CPM.ttf are written once more in that form, unchanged. Whoever understands the table boots CP/M with it.
"""
from struct import pack
import tempfile
from pathlib import Path

import paths  # noqa: F401
import cpm
import cpm_font
import cpm_web
import otl
import terminal_web
from cost import measure
from engine import RESULTS, ROOT, save_json, version
from exp15_cpm import expected_screen, guest
from gm8080 import SCRIPTS


def layout(lookups, order, feature, extension=7, narrow=otl.layout):
    """otl.layout with every lookup behind a 32-bit offset, followed by its own extension records."""
    if extension != 7:
        return narrow(lookups, order, feature, extension)
    u16, (tag, active) = otl.u16, feature
    pool, area, size = {}, [], 0
    for _, _, subs in lookups:
        for _, raw in subs:
            if raw not in pool:
                pool[raw] = size
                area.append(raw + b"\0" * (len(raw) % 2))
                size += len(area[-1])
    starts, at = [], 2 + 4 * len(order)
    for _, marks, subs in lookups:
        starts.append(at)
        at += 6 + 10 * len(subs) + 2 * (marks is not None)
    data, body = at + -at % 4, bytearray()
    for start, (flag, marks, subs) in zip(starts, lookups):
        n = 6 + 2 * len(subs) + 2 * (marks is not None)
        body += u16([extension, flag | 0x10 * (marks is not None), len(subs), *(n + 8 * k for k in range(len(subs))), *([] if marks is None else [marks])])
        for k, (kind, raw) in enumerate(subs):
            body += pack(">HHI", 1, kind, data + pool[raw] - (start + n + 8 * k))
    listing = pack(f">H{len(order)}I", len(order), *(starts[k] for k in order)) + bytes(body)
    listing += bytes(data - len(listing)) + b"".join(area)
    scripts = u16([2]) + b"DFLT" + u16([14]) + b"latn" + u16([14]) + u16([4, 0, 0, 0xffff, 1, 0])
    features = u16([1]) + tag.encode() + u16([8, 0, len(active), *active])
    features += bytes(-(26 + len(scripts) + len(features)) % 4)
    a = 26
    return pack(">5H4I", 1, 2, a, a + len(scripts), 0, 0, 0, 0, a + len(scripts) + len(features)) + scripts + features + listing


def main():
    import sys
    sys.path.insert(0, str(ROOT / "tests"))
    import screen
    import terminal
    otl.layout = layout
    keys = cpm_web.SHIPPED
    cpu = cpm.machine(guest(keys), columns=cpm_web.WIDTH)
    assert cpm.run(cpu) == "waiting for a key"
    want = expected_screen(cpu.ports.screen)
    with tempfile.TemporaryDirectory() as tmp:
        font, page = Path(tmp) / "wide.ttf", Path(tmp) / "wide.html"
        cpm_font.machine().build(font, "CPM")
        text = [cpm_font.text_for(keys, 3000)]
        same = [r[:3] for r in measure(font, text)] == [r[:3] for r in measure(cpm_font.FONT, text)]
        terminal_web.page(page, font=font, title="wide", typed=keys, lead="", columns=cpm_web.WIDTH, padding=cpm_font.PAD * cpm_web.PADDING + SCRIPTS,
                          rows=cpm_web.ROWS, label="wide", notes="", rights="", texts=[])
        browsers = {}
        for name in ("chrome", "firefox"):
            release, (row,) = terminal.drive(name, page, [None], 60)
            seen = screen.read(row["shot"], row["size"], cpm_web.ROWS)
            assert seen in (want, "")           # it boots, or the whole table is ignored
            browsers[name] = dict(version=release, boots=seen == want)
            print(name, release, "boots" if seen == want else "ignores the table")
    assert same
    print("the library that both browsers are built from does the same work as with the ordinary table")
    save_json(RESULTS / "exp17_wide.json", dict(table="GSUB 1.2 with LookupList2", library=version, browser_revision_accepts=same, browsers=browsers))


if __name__ == "__main__":
    main()
