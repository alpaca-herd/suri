#!/usr/bin/env python3
"""Shared helpers: minimal font skeleton + feaLib-based GSUB builder + hb-shape runner."""
import sys
import os, json, subprocess, datetime, hashlib

# fontTools writes the build time into a font. A fixed one makes the same sources give the same bytes.
os.environ.setdefault("SOURCE_DATE_EPOCH", "1767139200")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FONTS_DIR   = os.path.join(ROOT, "fonts", "experiments")
RESULTS_DIR = os.path.join(ROOT, "results")
os.makedirs(FONTS_DIR,   exist_ok=True)
os.makedirs(RESULTS_DIR, exist_ok=True)


def build_font(glyphs, cmap, features, path, num_glyphs_extra=0):
    """
    glyphs: list of glyph names (must include .notdef first)
    cmap: dict unicode -> glyph name
    features: OpenType feature file source (feaLib syntax) defining GSUB,
              including any 'lookup' blocks and feature blocks.
    path: output .otf path
    """
    from fontTools.fontBuilder import FontBuilder
    from fontTools.ttLib.tables._g_l_y_f import Glyph
    from fontTools.feaLib.builder import addOpenTypeFeaturesFromString

    glyphs = list(glyphs)
    assert glyphs[0] == ".notdef"
    # extra glyphs maybe referenced by features but not mapped
    fb = FontBuilder(1000, isTTF=True)
    fb.setupGlyphOrder(glyphs)
    fb.setupCharacterMap(dict(cmap))
    fb.setupGlyf({g: Glyph() for g in glyphs})
    fb.setupHorizontalMetrics({g: (600, 0) for g in glyphs})
    fb.setupHorizontalHeader(ascent=800, descent=-200)
    fb.setupNameTable({'familyName': 'ExpFont', 'styleName': 'Regular'})
    fb.setupOS2(sTypoAscender=800, sTypoDescender=-200, sTypoLineGap=0,
                usWinAscent=1000, usWinDescent=200)
    fb.setupPost()
    fb.setupHead(unitsPerEm=1000)

    if features:
        addOpenTypeFeaturesFromString(fb.font, features)

    fb.font.save(path)
    return path


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        h.update(f.read())
    return h.hexdigest()


def hb_shape(font_path, text, features="", extra=None, timeout=30):
    cmd = ["hb-shape", "--font-file", font_path,
           "--output-format=text",
           f"--text={text}"]
    if features:
        cmd += [f"--features={features}"]
    if extra:
        cmd += extra
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    return r.stdout.strip(), r.stderr.strip(), r.returncode


def hb_shape_names(font_path, text, features="", timeout=30):
    out, err, rc = hb_shape(font_path, text, features=features, timeout=timeout)
    # output like [a=1+600|b=2+600] with glyph names
    return out, err, rc


def save_result(name, data):
    path = os.path.join(RESULTS_DIR, f"{name}.json")
    with open(path, "w") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
    return path


def ts():
    return datetime.datetime.now(datetime.timezone.utc).isoformat().replace("+00:00", "Z")
