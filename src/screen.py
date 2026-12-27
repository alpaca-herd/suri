"""Read terminal text back from a browser screenshot, by its pixels alone."""
from PIL import Image

import pixels

LETTERS = {bits: c for c, bits in pixels.TERMINAL.items()}


def read(path, size, rows, em=640, cell=384, dot=64, cursor="\u2588"):
    """size: CSS pixels per em. Samples the centre of every dot of every character cell."""
    im = Image.open(path).convert("RGB")
    unit = size / em
    lit = lambda x, y: (lambda p: p[1] > 140 and p[1] - p[0] > 40)(im.getpixel((int(x), int(y))))
    base = size * 4 / 5      # ascent of the font, the first baseline
    out = []
    for row in range(rows):
        text, col = "", 0
        while (col + 1) * cell * unit <= im.width:
            bits = []
            for c in range(5):
                x = (col * cell + dot // 2 + (c + 0.5) * dot) * unit
                bits.append(sum(1 << b for b in range(7) if (y := base + (row * em - (b + 0.5) * dot) * unit) < im.height
                                and y >= 0 and lit(x, y)))
            code = bytes(bits).hex()
            text += LETTERS.get(code, "\ufffd")
            col += 1
        out.append(text.rstrip())
    while out and not out[-1]:
        out.pop()
    return "\n".join(out).replace("_", cursor)
