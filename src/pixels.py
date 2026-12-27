"""Original 5 x 7 monospaced outlines. The font contains no system font data."""
from fontTools.pens.ttGlyphPen import TTGlyphPen

# Five columns, top bit at the top. Empty columns retain a fixed cell width.
COLUMNS = {
    " ": "0000000000", "-":"0808080808", ".":"0000030300", ":":"0036360000",
    "+":"08083e0808", "/":"0102040810", "?":"2040454830", "!":"00007d0000",
    "0":"3e4549513e", "1":"00217f0100", "2":"2143454931", "3":"2241494936",
    "4":"0c14247f04", "5":"7249494946", "6":"1e29494906", "7":"4040474850",
    "8":"3649494936", "9":"3049494a3c",
    "A":"3f4848483f", "B":"7f49494936", "C":"3e41414122", "D":"7f4141221c",
    "E":"7f49494941", "F":"7f48484840", "G":"3e4141492e", "H":"7f0808087f",
    "I":"00417f4100", "J":"0201417e40", "K":"7f08142241", "L":"7f01010101",
    "M":"7f2010207f", "N":"7f1008047f", "O":"3e4141413e", "P":"7f48484830",
    "Q":"3e4145423d", "R":"7f484c4a31", "S":"3249494926", "T":"40407f4040",
    "U":"7e0101017e", "V":"7c0201027c", "W":"7e0106017e", "X":"6314081463",
    "Y":"60100f1060", "Z":"4345495161", "=":"1414141414", "|":"00007f0000",
    ">":"0041221408", "<":"0008142241", "_":"0101010101", "#":"147f147f14",
}


def letters(word):
    pen = TTGlyphPen(None)
    left = None
    for i, char in enumerate(word):
        for col, bits in enumerate(bytes.fromhex(COLUMNS[char.upper()])):
            x = 640*i + 64 + col*96
            for row in range(7):
                if bits & (1 << row):
                    if left is None:
                        left = x
                    y = 32 + 96*row
                    pen.moveTo((x, y))
                    pen.lineTo((x, y+90))
                    pen.lineTo((x+90, y+90))
                    pen.lineTo((x+90, y))
                    pen.closePath()
    return pen.glyph(), 640*len(word), left or 0


def renderer(labels):
    def draw(name):
        return letters(labels.get(name, "?" if name == ".notdef" else ""))
    return draw
