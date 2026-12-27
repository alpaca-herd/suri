#!/usr/bin/env python3
"""
Experiment 1 (feaLib version): GSUB nesting depth boundary + restart cycle.

1a. Chain of N contextual lookups calling each other, final single subst a->b.
    calt feature fires lookup chain from glyph 'a'.
1b. Two-lookup cycle A<->B to test recursion guard semantics (does HarfBuzz
    treat re-entering the same lookup while it's still on the stack as new depth,
    and does a completed return reset the counter?).
"""
import sys, os, subprocess
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from font_helpers import build_font, hb_shape, hb_shape_names, save_result, sha256, ts, FONTS_DIR

DEPTHS = [1, 2, 4, 8, 16, 32, 48, 60, 62, 63, 64, 65, 66, 70, 80, 96, 128]


def fea_depth(depth):
    lines = ["languagesystem DFLT dflt;", "languagesystem latn dflt;"]
    # lookup definitions: chainN contextual lookup calling next
    for i in range(depth):
        lines.append(f"lookup chain{i} {{")
        lines.append(f"    sub a' by a; # placeholder keep; real call below")
        lines.append(f"}} chain{i};")
    return "\n".join(lines)


def fea_depth_via_ligature_chain(depth):
    """feaLib syntax for nested lookup invocation:
    lookup N { sub a' lookup-call-next ... } -- not valid fea syntax.
    feaLib supports 'sub a' by b;' plus contextual chains referencing named lookups:
        feature calt { sub a' @lookups... } -- also not direct.
    The correct fea syntax for invoking another lookup from a contextual rule:
        feature calt {
            sub [A]' lookup lk1 [B];
        }
    where lk1 is a named lookup defined earlier. Nesting of such references builds depth.
    """
    pass


def build_depth_font_direct(depth):
    """Build via raw otTables: chain of ChainContextSubst each calling next lookup."""
    import importlib
    fh = importlib.import_module("font_helpers")
    from fontTools.fontBuilder import FontBuilder
    from fontTools.ttLib.tables._g_l_y_f import Glyph
    from fontTools.ttLib.tables import otTables as ot
    from fontTools.ttLib.tables.G_S_U_B_ import table_G_S_U_B_

    glyphs = [".notdef", "a", "b"]
    fb = FontBuilder(1000, isTTF=True)
    fb.setupGlyphOrder(glyphs)
    fb.setupCharacterMap({0x61: "a"})
    fb.setupGlyf({g: Glyph() for g in glyphs})
    fb.setupHorizontalMetrics({g: (600, 0) for g in glyphs})
    fb.setupHorizontalHeader(ascent=800, descent=-200)
    fb.setupNameTable({'familyName': 'ExpFont', 'styleName': 'Regular'})
    fb.setupOS2(sTypoAscender=800, sTypoDescender=-200, sTypoLineGap=0,
                usWinAscent=1000, usWinDescent=200)
    fb.setupPost()
    fb.setupHead(unitsPerEm=1000)
    font = fb.font

    final = ot.Lookup()
    final.LookupType = 1
    final.LookupFlag = 0
    fs = ot.SingleSubst()
    fs.Format = 2
    fs.mapping = {"a": "b"}
    final.SubTable = [fs]
    final.SubTableCount = 1

    chain = []
    for i in range(depth):
        lkp = ot.Lookup()
        lkp.LookupType = 6
        lkp.LookupFlag = 0
        sub = ot.ChainContextSubst()
        sub.Format = 3
        sub.BacktrackGlyphCount = 0
        sub.BacktrackCoverage = []
        cov = ot.Coverage(); cov.Format = 1; cov.glyphs = ["a"]
        sub.InputGlyphCount = 1
        sub.InputCoverage = [cov]
        sub.LookAheadGlyphCount = 0
        sub.LookAheadCoverage = []
        rec = ot.SubstLookupRecord()
        rec.SequenceIndex = 0
        rec.LookupListIndex = i + 1
        sub.SubstCount = 1
        sub.SubstLookupRecord = [rec]
        lkp.SubTable = [sub]
        lkp.SubTableCount = 1
        chain.append(lkp)

    all_lookups = chain + [final]

    gsub_obj = ot.GSUB()
    gsub_obj.Version = 0x00010000

    def mk_script(feat_idxs):
        s = ot.Script()
        ls = ot.DefaultLangSys()
        ls.ReqFeatureIndex = 0xFFFF
        ls.FeatureIndex = list(feat_idxs)
        ls.FeatureCount = len(feat_idxs)
        s.DefaultLangSys = ls
        s.LangSysCount = 0
        s.LangSysRecord = []
        return s

    sl = ot.ScriptList()
    sl.ScriptRecord = []
    for tag in ("DFLT", "latn"):
        sr = ot.ScriptRecord()
        sr.ScriptTag = tag
        sr.Script = mk_script([0])
        sl.ScriptRecord.append(sr)
    sl.ScriptCount = 2
    gsub_obj.ScriptList = sl

    fl = ot.FeatureList()
    fr = ot.FeatureRecord()
    fr.FeatureTag = "calt"
    feat = ot.Feature()
    feat.LookupListIndex = [0]
    feat.LookupCount = 1
    fr.Feature = feat
    fl.FeatureRecord = [fr]
    fl.FeatureCount = 1
    gsub_obj.FeatureList = fl

    ll = ot.LookupList()
    ll.Lookup = all_lookups
    ll.LookupCount = len(all_lookups)
    gsub_obj.LookupList = ll

    gsub_t = table_G_S_U_B_()
    gsub_t.table = gsub_obj
    font["GSUB"] = gsub_t

    path = os.path.join(FONTS_DIR, f"exp1a_depth{depth:03d}.otf")
    font.save(path)
    return path


def run_1a():
    results = []
    for d in DEPTHS:
        try:
            fp = build_depth_font_direct(d)
            out, err, rc = hb_shape_names(fp, "a", features="calt=1")
            applied = ("b=" in out) or ("b+" in out)
            results.append({"depth": d, "out": out, "rc": rc,
                            "applied": applied, "stderr": err[:200]})
            print(f"1a depth={d:3d} applied={applied} out={out[:50]}")
        except Exception as e:
            print(f"1a depth={d:3d} ERROR {type(e).__name__}: {e}")
            results.append({"depth": d, "error": str(e)})
    save_result("exp1a_nesting_depth", {
        "experiment": "chain-of-N ChainContextSubst each calling next; final SingleSubst a->b; input 'a'",
        "engine": "HarfBuzz 15.2.0 hb-shape CLI, Linux",
        "timestamp": ts(),
        "results": results,
    })


def build_restart_font_direct():
    """Two-lookup cycle: L0 calls L1, L1 calls L0. Watch recursion counter."""
    from fontTools.fontBuilder import FontBuilder
    from fontTools.ttLib.tables._g_l_y_f import Glyph
    from fontTools.ttLib.tables import otTables as ot
    from fontTools.ttLib.tables.G_S_U_B_ import table_G_S_U_B_

    glyphs = [".notdef", "a", "b"]
    fb = FontBuilder(1000, isTTF=True)
    fb.setupGlyphOrder(glyphs)
    fb.setupCharacterMap({0x61: "a"})
    fb.setupGlyf({g: Glyph() for g in glyphs})
    fb.setupHorizontalMetrics({g: (600, 0) for g in glyphs})
    fb.setupHorizontalHeader(ascent=800, descent=-200)
    fb.setupNameTable({'familyName': 'ExpFont', 'styleName': 'Regular'})
    fb.setupOS2(sTypoAscender=800, sTypoDescender=-200, sTypoLineGap=0,
                usWinAscent=1000, usWinDescent=200)
    fb.setupPost()
    fb.setupHead(unitsPerEm=1000)
    font = fb.font

    def mk_chain_ctx(called_index, glyphs_covered):
        lkp = ot.Lookup()
        lkp.LookupType = 6
        lkp.LookupFlag = 0
        sub = ot.ChainContextSubst()
        sub.Format = 3
        sub.BacktrackGlyphCount = 0; sub.BacktrackCoverage = []
        cov = ot.Coverage(); cov.Format = 1; cov.glyphs = list(glyphs_covered)
        sub.InputGlyphCount = 1; sub.InputCoverage = [cov]
        sub.LookAheadGlyphCount = 0; sub.LookAheadCoverage = []
        rec = ot.SubstLookupRecord()
        rec.SequenceIndex = 0
        rec.LookupListIndex = called_index
        sub.SubstCount = 1; sub.SubstLookupRecord = [rec]
        lkp.SubTable = [sub]
        lkp.SubTableCount = 1
        return lkp

    l0 = mk_chain_ctx(1, ["a"])  # L0 calls L1
    l1 = mk_chain_ctx(0, ["a"])  # L1 calls L0 -- CYCLE

    gsub_obj = ot.GSUB()
    gsub_obj.Version = 0x00010000

    def mk_script():
        s = ot.Script()
        ls = ot.DefaultLangSys()
        ls.ReqFeatureIndex = 0xFFFF
        ls.FeatureIndex = [0]
        ls.FeatureCount = 1
        s.DefaultLangSys = ls
        s.LangSysCount = 0; s.LangSysRecord = []
        return s

    sl = ot.ScriptList()
    sl.ScriptRecord = []
    for tag in ("DFLT", "latn"):
        sr = ot.ScriptRecord()
        sr.ScriptTag = tag; sr.Script = mk_script()
        sl.ScriptRecord.append(sr)
    sl.ScriptCount = 2
    gsub_obj.ScriptList = sl

    fl = ot.FeatureList()
    fr = ot.FeatureRecord(); fr.FeatureTag = "calt"
    feat = ot.Feature(); feat.LookupListIndex = [0]; feat.LookupCount = 1
    fr.Feature = feat
    fl.FeatureRecord = [fr]; fl.FeatureCount = 1
    gsub_obj.FeatureList = fl

    ll = ot.LookupList(); ll.Lookup = [l0, l1]; ll.LookupCount = 2
    gsub_obj.LookupList = ll

    gsub_t = table_G_S_U_B_(); gsub_t.table = gsub_obj
    font["GSUB"] = gsub_t

    path = os.path.join(FONTS_DIR, "exp1b_restart_cycle2.otf")
    font.save(path)
    return path


def run_1b():
    fp = build_restart_font_direct()
    try:
        out, err, rc = hb_shape_names(fp, "a", features="calt=1", timeout=20)
        print(f"1b cycle2 out={out[:60]} err={err[:120]} rc={rc}")
        res = {"stdout": out, "stderr": err[:500], "rc": rc, "timeout": False}
    except subprocess.TimeoutExpired:
        print("1b cycle2: TIMEOUT after 20s")
        res = {"timeout": True}
    save_result("exp1b_restart_cycle", {
        "experiment": "2-lookup mutual-call cycle L0<->L1 (both ChainContextSubst calling each other), input 'a'",
        "engine": "HarfBuzz 15.2.0 hb-shape CLI, Linux",
        "timestamp": ts(),
        "font_sha256": sha256(fp),
        "result": res,
    })


if __name__ == "__main__":
    run_1a()
    run_1b()
