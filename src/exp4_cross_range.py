#!/usr/bin/env python3
"""
Experiment 4: Cross-range sub-lookup access (orthogonal to re-entry).

Tests whether a child (nested) lookup called from a parent ChainContextSubst
can match glyphs BEYOND the parent's input sequence, modify them in-place
(equal-length substitution), and return while the parent cursor only advances
past its own input.

Design (item 1 from independent review):
  Glyph types:
    A   : input base glyph (parent matches here)
    B   : another base glyph (beyond parent's match, in lookahead / buffer tail)
    H   : transient after parent marks A
    p   : padding (GDEF: skip-mark class — invisible to IgnoreMarks lookups)
    x   : output: B replaced by child

  GDEF: p = Mark (class 3), so IgnoreMarks lookups skip over p.

  Parent (calt feature, flag=0, sees everything):
    sub A' lookup LChild B;    # input=[A], calls LChild, lookahead=[B]
    # parent only advances past A; B is NOT consumed by parent.

  LChild (Type 5, IgnoreMarks — skips p):
    sub H B by x p;            # or Type4 ligature: H B -> x p (equal length via Type2)
    # Actually we want equal-length: use separate lookups.
    # child step 1 (LH): A -> H  (mark it)
    # child step 2 (LX): H B -> x B_gone (but Type4 consumes both...)
    # Cleaner: parent=Type6, child=Type6 that matches H+B and subs each in-place.

  Cleaner equal-length design:
    Parent Type6:
      sub A' lookup LSub;    # calls LSub on the A, no lookahead in parent rule
    LSub (Type6, flag=0):
      sub H' B by x;         # This is wrong - Type6 is contextual...

  SIMPLEST equal-length design:
    Parent Type6 (flag=0):
      sub [A]' lookup LMark;      # mark A -> H
    LMark (Type1, flag=0):
      sub A by H;
    Then separate lookup (or W-wrapper):
      sub H' B by ...  -- but Type6 ChainCtx can substitute input[0] only

  ACTUAL cleanest approach:
    Use TWO substitution records in one ChainContextSubst parent:
      Parent matches [A], calls two lookups at positions 0 and 1:
        record 0: (seqIdx=0, lookup=LMarkA)   # A -> H at position 0
        record 1: (seqIdx=1, lookup=LMarkB)   # B -> x at position 1 (beyond parent input if InputCount=1)
      Wait: if InputGlyphCount=1 (just A), then seqIdx=1 is beyond the match.
      According to OpenType spec: seqIdx < InputGlyphCount only.
      But HarfBuzz apply_lookup uses the passed count. Let's test!

  Test variants:
    4a: Parent InputCount=1 matches [A], two SubstLookupRecords at seqIdx 0 and 1.
        seqIdx=1 refers to position *after* the matched A, which is B.
        Expected if works: A B -> H x (A becomes H, B becomes x).
    4b: Parent InputCount=2 matches [A B], two records at 0 and 1.
        Standard — both within match. Expected: A B -> H x (control).
    4c: Parent InputCount=1, record at seqIdx=0 only, calls LSub which
        itself is ChainCtx matching [A B] in lookahead — the sub-lookup
        can reach B. Expected: A B -> (sub-lookup modifies both).

  Input stream: A B  (simple: 2 glyphs)
  With p interleaved: A p B  (parent sees A, skip p, sees B; child can reach B)
"""
import sys, os, subprocess
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from font_helpers import save_result, sha256, ts, FONTS_DIR

from fontTools.fontBuilder import FontBuilder
from fontTools.ttLib.tables._g_l_y_f import Glyph
from fontTools.ttLib.tables import otTables as ot
from fontTools.ttLib.tables.G_S_U_B_ import table_G_S_U_B_
from fontTools.ttLib.tables.G_D_E_F_ import table_G_D_E_F_


def _make_font(glyphs, cmap_map, marks=()):
    fb = FontBuilder(1000, isTTF=True)
    fb.setupGlyphOrder(glyphs)
    fb.setupCharacterMap(cmap_map)
    fb.setupGlyf({g: Glyph() for g in glyphs})
    fb.setupHorizontalMetrics({g: (600, 0) for g in glyphs})
    fb.setupHorizontalHeader(ascent=800, descent=-200)
    fb.setupNameTable({'familyName': 'XRange', 'styleName': 'Regular'})
    fb.setupOS2(sTypoAscender=800, sTypoDescender=-200, sTypoLineGap=0,
                usWinAscent=1000, usWinDescent=200)
    fb.setupPost(); fb.setupHead(unitsPerEm=1000)
    font = fb.font
    if marks:
        gdef = table_G_D_E_F_()
        obj = ot.GDEF(); obj.Version = 0x00010000
        cd = ot.ClassDef()
        cd.classDefs = {m: 3 for m in marks if m in set(glyphs)}
        obj.GlyphClassDef = cd
        obj.MarkAttachClassDef = None; obj.AttachList = None; obj.LigCaretList = None
        gdef.table = obj; font["GDEF"] = gdef
    return font


def _attach_gsub(font, all_lookups, feature_tag, lookup_indices):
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
    fl = ot.FeatureList(); fr = ot.FeatureRecord(); fr.FeatureTag = feature_tag
    feat = ot.Feature(); feat.LookupListIndex = list(lookup_indices); feat.LookupCount = len(lookup_indices)
    fr.Feature = feat; fl.FeatureRecord = [fr]; fl.FeatureCount = 1; gsub_obj.FeatureList = fl
    ll = ot.LookupList(); ll.Lookup = all_lookups; ll.LookupCount = len(all_lookups)
    gsub_obj.LookupList = ll
    t = table_G_S_U_B_(); t.table = gsub_obj; font["GSUB"] = t


def mk_single(mapping, flag=0):
    lkp = ot.Lookup(); lkp.LookupType = 1; lkp.LookupFlag = flag
    s = ot.SingleSubst(); s.Format = 2; s.mapping = dict(mapping)
    lkp.SubTable = [s]; lkp.SubTableCount = 1
    return lkp


def mk_chain_f3(input_glyphs, records, flag=0, backtrack=None, lookahead=None):
    """ChainContextSubst Format 3. records = [(seqIdx, lkpIdx)]"""
    lkp = ot.Lookup(); lkp.LookupType = 6; lkp.LookupFlag = flag
    sub = ot.ChainContextSubst(); sub.Format = 3
    sub.BacktrackGlyphCount = len(backtrack) if backtrack else 0
    sub.BacktrackCoverage = list(backtrack) if backtrack else []
    def cov(glyphs):
        c = ot.Coverage(); c.Format = 1; c.glyphs = list(glyphs)
        return c
    sub.InputGlyphCount = len(input_glyphs)
    sub.InputCoverage = [cov([g]) for g in input_glyphs]
    sub.LookAheadGlyphCount = len(lookahead) if lookahead else 0
    sub.LookAheadCoverage = list(lookahead) if lookahead else []
    recs = []
    for si, li in records:
        r = ot.SubstLookupRecord(); r.SequenceIndex = si; r.LookupListIndex = li
        recs.append(r)
    sub.SubstCount = len(recs); sub.SubstLookupRecord = recs
    lkp.SubTable = [sub]; lkp.SubTableCount = 1
    return lkp


def hbs(fp, text, timeout=30):
    r = subprocess.run(["hb-shape", "--font-file", fp, "--output-format=text",
                        "--features=calt=1", f"--text={text}"],
                       capture_output=True, text=True, timeout=timeout)
    out = r.stdout.strip()
    err = r.stderr.strip()
    names = []
    import re
    m = re.match(r"\[(.*)\]", out)
    if m:
        names = [tok.split("=")[0] for tok in m.group(1).split("|")]
    return names, out, err


def exp4a():
    """
    4a: Parent InputCount=1 [A], SubstLookupRecords at seqIdx=0 (A->H) AND seqIdx=1 (B->x).
    seqIdx=1 is OUTSIDE parent's InputCount=1 — tests if HarfBuzz allows child access beyond match.
    Expected if allowed: A B -> H x
    Expected if blocked: A B -> H B  (seqIdx=1 record skipped)
    Test with and without interleaved p mark.
    """
    glyphs = [".notdef", "A", "B", "H", "x", "p"]
    cmap = {0x41: "A", 0x42: "B", 0x48: "H", 0x78: "x", 0x70: "p"}
    font = _make_font(glyphs, cmap, marks=["p"])

    # Lookup 0: A -> H  (SingleSubst)
    l0 = mk_single({"A": "H"})
    # Lookup 1: B -> x  (SingleSubst)
    l1 = mk_single({"B": "x"})
    # Lookup 2: Parent ChainCtx, InputCount=1 [A], records at (0,L0) and (1,L1)
    l2 = mk_chain_f3(["A"], [(0, 0), (1, 1)])

    _attach_gsub(font, [l0, l1, l2], "calt", [2])
    fp = os.path.join(FONTS_DIR, "exp4a_xrange_seqidx1.otf")
    font.save(fp)

    results = {}
    for text, label in [("AB", "AB plain"), ("ApB", "ApB with mark")]:
        names, raw, err = hbs(fp, text)
        results[label] = {"glyphs": names, "raw": raw, "err": err[:100]}
        print(f"4a [{label}]: {' '.join(names)}  raw={raw[:40]}")
    return results


def exp4b():
    """
    4b: Control — Parent InputCount=2 [A B], both seqIdx 0 and 1 within match.
    Expected: A B -> H x  (both substitutions within input sequence, definitely legal).
    """
    glyphs = [".notdef", "A", "B", "H", "x", "p"]
    cmap = {0x41: "A", 0x42: "B", 0x48: "H", 0x78: "x", 0x70: "p"}
    font = _make_font(glyphs, cmap)

    l0 = mk_single({"A": "H"})
    l1 = mk_single({"B": "x"})
    # Parent InputCount=2 [A, B], records at (0,0) and (1,1)
    l2 = mk_chain_f3(["A", "B"], [(0, 0), (1, 1)])

    _attach_gsub(font, [l0, l1, l2], "calt", [2])
    fp = os.path.join(FONTS_DIR, "exp4b_control_2input.otf")
    font.save(fp)

    results = {}
    for text, label in [("AB", "AB"), ("AAB", "AAB"), ("ABB", "ABB")]:
        names, raw, err = hbs(fp, text)
        results[label] = {"glyphs": names, "raw": raw}
        print(f"4b [{label}]: {' '.join(names)}")
    return results


def exp4c():
    """
    4c: Child ChainCtx matching *beyond* parent's match range.
    Parent matches [A], calls LChild.
    LChild (ChainCtx flag=0): input=[H], lookahead=[B], substs: (0, LMarkH), (lookahead triggers nothing directly)
    But to modify B: LChild must put B in its *input* sequence.
    So LChild matches [H B] (InputCount=2), subs (0,LH->I) and (1, LB->x).
    Parent input was just A (1 glyph). Child extends to A+1=B position.
    After A->H (LMarkA inside parent's first record), second record calls LChild on H.
    LChild tries to match [H B] starting at H's position.
    H is at original A position; B is at original A+1 position (outside parent's input).
    Key question: does LChild.match_positions[1] = A+1 work?

    Design:
      L0: A->H (SingleSubst)
      L1: B->x (SingleSubst)
      L2 (LChild, flag=0): ChainCtx InputCount=2 [H, B], records: (0, L0_noop), (1, L1)
         But we need H->H (noop) or just (1, L1).
         Simpler: ChainCtx InputCount=2 [H,B], record (1, L1) only → B->x.
      L3 (Parent, flag=0): ChainCtx InputCount=1 [A], records: (0, L0), (then) call L2 at pos 0 on H.
         But pos 0 after L0 fires is now H. We want L2 to fire on H.
         So parent records: (0, L0) [A->H], (0, L2) [match H B from pos 0].
         L2 InputCount=2 [H, B] → match H at pos 0 and B at pos 1.
         This extends parent's InputCount=1 boundary.
    """
    glyphs = [".notdef", "A", "B", "H", "x", "p"]
    cmap = {0x41: "A", 0x42: "B", 0x48: "H", 0x78: "x", 0x70: "p"}
    font = _make_font(glyphs, cmap)

    l0 = mk_single({"A": "H"})            # idx 0: A -> H
    l1 = mk_single({"B": "x"})            # idx 1: B -> x
    # LChild (idx 2): InputCount=2 [H, B], record (1, 1) = sub B->x at pos 1
    l2 = mk_chain_f3(["H", "B"], [(1, 1)])
    # Parent (idx 3): InputCount=1 [A], record (0, 0) then (0, 2)
    # First record at seqIdx=0: L0 (A->H)
    # Second record at seqIdx=0: L2 (match H,B starting at same position)
    l3 = mk_chain_f3(["A"], [(0, 0), (0, 2)])

    _attach_gsub(font, [l0, l1, l2, l3], "calt", [3])
    fp = os.path.join(FONTS_DIR, "exp4c_child_extends.otf")
    font.save(fp)

    results = {}
    for text, label in [("AB","AB"), ("AAB","AAB"), ("ABB","ABB"), ("AABB","AABB"), ("AAABB","AAABB")]:
        names, raw, err = hbs(fp, text)
        results[label] = {"glyphs": names, "raw": raw}
        # Expected per item1: AB->Hx, AAB->AHx (only last A matches), ABB->HxB
        print(f"4c [{label}]: {' '.join(names)}")
    return results


def exp4d():
    """
    4d: Classic item1 test: parent matches A, calls child that changes B.
    With GDEF p as mark. Input AABB:
      Expected if cross-range works: H H x x  (each A triggers child to flip paired B)
      Expected if doesn't: H H B B
    Uses: parent InputCount=1 [A], child SubstRecord at seqIdx=1 (beyond input).
    This is exactly exp4a but with longer inputs to show chain effect.
    """
    glyphs = [".notdef", "A", "B", "H", "x"]
    cmap = {0x41: "A", 0x42: "B", 0x48: "H", 0x78: "x"}
    font = _make_font(glyphs, cmap)

    l0 = mk_single({"A": "H"})  # idx 0
    l1 = mk_single({"B": "x"})  # idx 1
    # parent: InputCount=1 [A], records (0,L0) + (1,L1)
    l2 = mk_chain_f3(["A"], [(0, 0), (1, 1)])
    _attach_gsub(font, [l0, l1, l2], "calt", [2])

    fp = os.path.join(FONTS_DIR, "exp4d_xrange_multi.otf")
    font.save(fp)

    results = {}
    for text, label in [("AB","AB"), ("AABB","AABB"), ("AAABB","AAABB"), ("AABBB","AABBB")]:
        names, raw, err = hbs(fp, text)
        results[label] = {"glyphs": names, "raw": raw}
        print(f"4d [{label}]: {' '.join(names)}")
    return results


if __name__ == "__main__":
    print("=== Exp 4: Cross-range sub-lookup access ===")
    print()
    all_results = {}

    print("--- 4b (control: InputCount=2, seqIdx 0+1 within match) ---")
    all_results["4b_control"] = exp4b()
    print()
    print("--- 4a (seqIdx=1 beyond InputCount=1 parent match) ---")
    all_results["4a_seqidx_beyond"] = exp4a()
    print()
    print("--- 4c (child InputCount=2 called from parent InputCount=1) ---")
    all_results["4c_child_extends"] = exp4c()
    print()
    print("--- 4d (item1 exact: AABB with per-A seqIdx=1 record) ---")
    all_results["4d_multi"] = exp4d()

    save_result("exp4_cross_range", {
        "experiment": "cross-range sub-lookup access via seqIdx beyond parent InputCount",
        "question": "Can child lookup modify glyphs beyond parent's InputGlyphCount boundary?",
        "engine": "HarfBuzz 15.2.0 hb-shape --features=calt=1",
        "timestamp": ts(),
        "results": all_results,
    })
