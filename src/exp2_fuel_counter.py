#!/usr/bin/env python3
"""
Experiment 2: Fuel/linear computation scaling.

The 'restart' mechanism in Ferristype/Moonotype is NOT mutual recursion.
It is: a lookup chain processes one 'tick' glyph at each buffer position
independently (no cross-tick nesting). Each tick invokes a fresh subroutine
call tree (nesting resets to outer level after each tick completes).

This experiment builds a "counter" font:
  - Input: string of N identical 'tick' glyphs (U+0074 't')
  - Each tick is replaced by the next glyph in a sequence: t0→t1→t2→...→tK→tK
  - A ChainContextSubst lookup at depth D processes each tick independently
  - Total work = N * D (not limited by nesting, because adjacent ticks
    are independent positions; each invocation of the subroutine finishes
    before the outer lookup moves to the next position)

We test:
  2a. N ticks, each triggering a depth-10 chain: does processing succeed for
      N=1,10,100,500,1000,5000? This validates that nesting resets between positions.
  2b. For depth-10 chain: how much fuel does each tick cost?
      Fuel = 4096 * input_len (characters); we vary input length to find the
      fuel-per-tick ratio empirically by finding the N at which processing stops.
  2c. Scan cost: a chain that must look AHEAD over distance K before substituting.
      Demonstrates that scan distance costs fuel even without nesting.

Design for 2a:
  glyphs: tick (input 't') → tickX (output, distinguishable from input)
  d-level chain:  calt: tick->tick'  (via D-deep lookup chain)
  Applied independently at each of N positions.
"""
import sys, os, subprocess
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from font_helpers import hb_shape_names, save_result, sha256, ts, FONTS_DIR

from fontTools.fontBuilder import FontBuilder
from fontTools.ttLib.tables._g_l_y_f import Glyph
from fontTools.ttLib.tables import otTables as ot
from fontTools.ttLib.tables.G_S_U_B_ import table_G_S_U_B_


def build_tick_font(depth, path):
    """
    Single-glyph counter font.
    - glyph 't' (U+0074) is the input tick.
    - glyph 'x' is the output (tick transformed).
    - Feature 'calt': depth-level chain, final SingleSubst t->x.
    Each 't' in the input is independently replaced by 'x'.
    """
    glyphs = [".notdef", "t", "x"]
    fb = FontBuilder(1000, isTTF=True)
    fb.setupGlyphOrder(glyphs)
    fb.setupCharacterMap({0x74: "t"})
    fb.setupGlyf({g: Glyph() for g in glyphs})
    fb.setupHorizontalMetrics({g: (600, 0) for g in glyphs})
    fb.setupHorizontalHeader(ascent=800, descent=-200)
    fb.setupNameTable({'familyName': 'TickFont', 'styleName': 'Regular'})
    fb.setupOS2(sTypoAscender=800, sTypoDescender=-200, sTypoLineGap=0,
                usWinAscent=1000, usWinDescent=200)
    fb.setupPost()
    fb.setupHead(unitsPerEm=1000)
    font = fb.font

    final = ot.Lookup()
    final.LookupType = 1; final.LookupFlag = 0
    fs = ot.SingleSubst(); fs.Format = 2; fs.mapping = {"t": "x"}
    final.SubTable = [fs]; final.SubTableCount = 1

    chain = []
    for i in range(depth):
        lkp = ot.Lookup(); lkp.LookupType = 6; lkp.LookupFlag = 0
        sub = ot.ChainContextSubst(); sub.Format = 3
        sub.BacktrackGlyphCount = 0; sub.BacktrackCoverage = []
        cov = ot.Coverage(); cov.Format = 1; cov.glyphs = ["t"]
        sub.InputGlyphCount = 1; sub.InputCoverage = [cov]
        sub.LookAheadGlyphCount = 0; sub.LookAheadCoverage = []
        rec = ot.SubstLookupRecord(); rec.SequenceIndex = 0
        rec.LookupListIndex = i + 1
        sub.SubstCount = 1; sub.SubstLookupRecord = [rec]
        lkp.SubTable = [sub]; lkp.SubTableCount = 1
        chain.append(lkp)

    all_lookups = chain + [final]

    gsub_obj = ot.GSUB(); gsub_obj.Version = 0x00010000

    def mk_script():
        s = ot.Script(); ls = ot.DefaultLangSys()
        ls.ReqFeatureIndex = 0xFFFF; ls.FeatureIndex = [0]; ls.FeatureCount = 1
        s.DefaultLangSys = ls; s.LangSysCount = 0; s.LangSysRecord = []
        return s

    sl = ot.ScriptList(); sl.ScriptRecord = []
    for tag in ("DFLT", "latn"):
        sr = ot.ScriptRecord(); sr.ScriptTag = tag; sr.Script = mk_script()
        sl.ScriptRecord.append(sr)
    sl.ScriptCount = 2; gsub_obj.ScriptList = sl

    fl = ot.FeatureList(); fr = ot.FeatureRecord(); fr.FeatureTag = "calt"
    feat = ot.Feature(); feat.LookupListIndex = [0]; feat.LookupCount = 1
    fr.Feature = feat; fl.FeatureRecord = [fr]; fl.FeatureCount = 1
    gsub_obj.FeatureList = fl

    ll = ot.LookupList(); ll.Lookup = all_lookups; ll.LookupCount = len(all_lookups)
    gsub_obj.LookupList = ll

    gsub_t = table_G_S_U_B_(); gsub_t.table = gsub_obj; font["GSUB"] = gsub_t
    font.save(path)
    return path


def run_2a():
    """N ticks, depth-10 chain: verify nesting resets between positions."""
    depth = 10
    fp = os.path.join(FONTS_DIR, f"exp2a_tick_d{depth}.otf")
    build_tick_font(depth, fp)

    ns = [1, 2, 5, 10, 20, 50, 100, 200, 500, 1000, 2000, 5000]
    results = []
    for n in ns:
        text = "t" * n
        try:
            out, err, rc = hb_shape_names(fp, text, features="calt=1", timeout=30)
            # count how many x= appear in output
            x_count = out.count("x=")
            t_count = out.count("t=")
            all_applied = (x_count == n and t_count == 0)
            partial = (0 < x_count < n)
            results.append({
                "n": n, "x_count": x_count, "t_count": t_count,
                "all_applied": all_applied, "partial": partial,
                "rc": rc,
                "stderr": err[:200] if err else "",
            })
            print(f"2a n={n:5d} depth={depth} x={x_count}/{n} all={all_applied} partial={partial}")
        except subprocess.TimeoutExpired:
            print(f"2a n={n:5d} TIMEOUT")
            results.append({"n": n, "timeout": True})
            break

    save_result("exp2a_tick_counter_depth10", {
        "experiment": "N ticks each processed by depth-10 chain (independent positions)",
        "depth": depth,
        "engine": "HarfBuzz 15.2.0",
        "timestamp": ts(),
        "font_sha256": sha256(fp),
        "results": results,
    })


def run_2b():
    """Find at what N (input length) the fuel budget runs out for depth-10."""
    depth = 10
    fp = os.path.join(FONTS_DIR, f"exp2b_tick_d{depth}.otf")
    build_tick_font(depth, fp)  # reuse same font

    # Fuel budget = 4096 * len(text), minimum 65536
    # If each tick costs C operations, we expect N_max = floor(fuel / C)
    # We scan up to find partial application point
    results = []
    test_ns = [100, 500, 1000, 2000, 4000, 8000, 10000, 12000, 16000]
    for n in test_ns:
        text = "t" * n
        expected_fuel = max(65536, 4096 * n)
        try:
            out, err, rc = hb_shape_names(fp, text, features="calt=1", timeout=60)
            x_count = out.count("x=")
            t_count = out.count("t=")
            results.append({
                "n": n,
                "expected_fuel": expected_fuel,
                "x_count": x_count,
                "t_count": t_count,
                "all_applied": x_count == n,
                "partial": 0 < x_count < n,
                "stderr": err[:200] if err else "",
            })
            print(f"2b n={n:6d} fuel={expected_fuel:9d} x={x_count}/{n}")
        except subprocess.TimeoutExpired:
            print(f"2b n={n} TIMEOUT"); results.append({"n": n, "timeout": True}); break

    save_result("exp2b_fuel_vs_ticks", {
        "experiment": "fuel vs tick count (depth-10 chain, finding fuel-per-tick)",
        "depth": depth,
        "engine": "HarfBuzz 15.2.0",
        "timestamp": ts(),
        "results": results,
    })


def run_2c():
    """Scan cost: lookahead K glyphs ahead before substituting.
    Chain matches 't' and looks ahead K 't' glyphs, then subs via SingleSubst.
    This tests that scan distance costs fuel independent of nesting depth.
    """
    lookaheads = [0, 1, 5, 10, 20, 50, 100]
    n = 200  # fixed input length
    results = []

    for k in lookaheads:
        glyphs = [".notdef", "t", "x"]
        fb = FontBuilder(1000, isTTF=True)
        fb.setupGlyphOrder(glyphs)
        fb.setupCharacterMap({0x74: "t"})
        fb.setupGlyf({g: Glyph() for g in glyphs})
        fb.setupHorizontalMetrics({g: (600, 0) for g in glyphs})
        fb.setupHorizontalHeader(ascent=800, descent=-200)
        fb.setupNameTable({'familyName': 'ScanFont', 'styleName': 'Regular'})
        fb.setupOS2(sTypoAscender=800, sTypoDescender=-200, sTypoLineGap=0,
                    usWinAscent=1000, usWinDescent=200)
        fb.setupPost(); fb.setupHead(unitsPerEm=1000)
        font = fb.font

        # SingleSubst (final)
        final = ot.Lookup(); final.LookupType = 1; final.LookupFlag = 0
        fs = ot.SingleSubst(); fs.Format = 2; fs.mapping = {"t": "x"}
        final.SubTable = [fs]; final.SubTableCount = 1

        # Chain: input=[t], lookahead=[t]*k, calls final
        lkp = ot.Lookup(); lkp.LookupType = 6; lkp.LookupFlag = 0
        sub = ot.ChainContextSubst(); sub.Format = 3
        sub.BacktrackGlyphCount = 0; sub.BacktrackCoverage = []
        cov = ot.Coverage(); cov.Format = 1; cov.glyphs = ["t"]
        sub.InputGlyphCount = 1; sub.InputCoverage = [cov]

        la_covs = []
        for _ in range(k):
            lc = ot.Coverage(); lc.Format = 1; lc.glyphs = ["t"]
            la_covs.append(lc)
        sub.LookAheadGlyphCount = k; sub.LookAheadCoverage = la_covs

        rec = ot.SubstLookupRecord(); rec.SequenceIndex = 0; rec.LookupListIndex = 1
        sub.SubstCount = 1; sub.SubstLookupRecord = [rec]
        lkp.SubTable = [sub]; lkp.SubTableCount = 1

        gsub_obj = ot.GSUB(); gsub_obj.Version = 0x00010000

        def mk_script():
            s = ot.Script(); ls = ot.DefaultLangSys()
            ls.ReqFeatureIndex = 0xFFFF; ls.FeatureIndex = [0]; ls.FeatureCount = 1
            s.DefaultLangSys = ls; s.LangSysCount = 0; s.LangSysRecord = []
            return s

        sl = ot.ScriptList(); sl.ScriptRecord = []
        for tag in ("DFLT", "latn"):
            sr = ot.ScriptRecord(); sr.ScriptTag = tag; sr.Script = mk_script()
            sl.ScriptRecord.append(sr)
        sl.ScriptCount = 2; gsub_obj.ScriptList = sl

        fl = ot.FeatureList(); fr = ot.FeatureRecord(); fr.FeatureTag = "calt"
        feat = ot.Feature(); feat.LookupListIndex = [0]; feat.LookupCount = 1
        fr.Feature = feat; fl.FeatureRecord = [fr]; fl.FeatureCount = 1
        gsub_obj.FeatureList = fl

        ll = ot.LookupList(); ll.Lookup = [lkp, final]; ll.LookupCount = 2
        gsub_obj.LookupList = ll

        gsub_t = table_G_S_U_B_(); gsub_t.table = gsub_obj; font["GSUB"] = gsub_t
        fp = os.path.join(FONTS_DIR, f"exp2c_scan_la{k:03d}.otf")
        font.save(fp)

        try:
            out, err, rc = hb_shape_names(fp, "t" * n, features="calt=1", timeout=30)
            x_count = out.count("x=")
            t_count = out.count("t=")
            # Last k glyphs won't have k lookahead, so only n-k should be transformed
            # (k-th to last won't have enough lookahead)
            # Actually for position i to match, positions i+1..i+k must all be 't'
            # So i can range from 0 to n-k-1, giving n-k transformations
            expected = max(0, n - k)
            results.append({
                "lookahead_k": k, "n": n, "x_count": x_count,
                "t_count": t_count, "expected": expected,
                "correct": x_count == expected,
                "err": err[:100] if err else "",
            })
            print(f"2c la={k:3d} n={n} x={x_count} expected={expected} correct={x_count==expected}")
        except subprocess.TimeoutExpired:
            print(f"2c la={k} TIMEOUT"); results.append({"lookahead_k": k, "timeout": True})

    save_result("exp2c_scan_lookahead", {
        "experiment": "scan cost: lookahead K, input N=200 't' glyphs, check x_count==n-k",
        "engine": "HarfBuzz 15.2.0",
        "timestamp": ts(),
        "results": results,
    })


if __name__ == "__main__":
    run_2a()
    run_2b()
    run_2c()
