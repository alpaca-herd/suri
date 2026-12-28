"""Work budget needed in shipping browsers, measured with their exact HarfBuzz revision."""
import subprocess

from engine import ROOT

METER = ROOT / ".cache/hb-browser/cost"
PER_CHARACTER = 4096


def measure(font, texts):
    """[(ok, operations, glyphs, milliseconds)], one per text."""
    out = subprocess.run([METER, str(font)], input="".join(t + "\n" for t in texts), capture_output=True, text=True,
                         check=True).stdout.splitlines()
    rows = [line.split() for line in out]
    assert len(rows) == len(texts)
    return [(a == "1", int(b) - int(c), int(d), int(e)) for a, b, c, d, e in rows]


def run(font, text):
    """(ok, operations, milliseconds, final glyph ids) of one text, shaped once."""
    ok, start, left, n, ms, *ids = map(int, subprocess.run([METER, str(font), "glyphs"], input=text + "\n", capture_output=True, text=True, check=True).stdout.split())
    assert len(ids) == n
    return bool(ok), start - left, ms, ids


def characters(operations):
    """Shortest text whose budget covers this much work. The budget may not reach zero."""
    return operations // PER_CHARACTER + 1
