"""Deterministic OpenType compilation for the experiments."""
from fontTools.fontBuilder import FontBuilder
from fontTools.feaLib.builder import addOpenTypeFeaturesFromString
from fontTools.ttLib.tables._g_l_y_f import Glyph


def compile_font(path, family, cmap, names, feature, *, render=None, patch=None):
    order = list(dict.fromkeys([".notdef", *cmap.values(), *names]))
    fb = FontBuilder(1024, isTTF=True)
    fb.setupGlyphOrder(order)
    fb.setupCharacterMap({ord(key): name for key, name in cmap.items()})
    drawings = {g: render(g) if render else (Glyph(), 512, 0) for g in order}
    fb.setupGlyf({name: g for name, (g, _, _) in drawings.items()})
    fb.setupHorizontalMetrics({name: (w, l) for name, (_, w, l) in drawings.items()})
    fb.setupHorizontalHeader(ascent=832, descent=-192)
    fb.setupNameTable({"familyName": family, "styleName": "Regular",
                       "uniqueFontIdentifier": family + "-1.0",
                       "fullName": family, "psName": family.replace(" ", "") + "-Regular",
                       "version": "Version 1.000"})
    fb.setupOS2(sTypoAscender=832, sTypoDescender=-192, sTypoLineGap=0,
                usWinAscent=832, usWinDescent=192)
    fb.setupPost()
    fb.font.recalcTimestamp = False
    fb.font["head"].created = fb.font["head"].modified = 3849984000
    addOpenTypeFeaturesFromString(fb.font, "languagesystem DFLT dflt;\nlanguagesystem latn dflt;\n" + feature)
    if patch:
        patch(fb.font)
    fb.save(str(path))
    return path
