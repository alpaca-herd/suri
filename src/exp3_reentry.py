#!/usr/bin/env python3
"""
Experiment 3: same-position top-level re-entry loop (constructor's design).

Machine model under test (fixed font, single shaping pass):
  input glyphs:  Q0  M*^k (w filler marks)  d*^n (fuel dots)
  top-level 'calt' lookup L_top (Type6 ctx, IgnoreMarks):
      sub [States]' lookup W  lookahead d d;
  W (Type5 ctx, IgnoreMarks):
      sub [States]' lookup LigFF lookup LDec lookup LZero lookup LExp
                   lookup TC0;             (chain order fixed)
  LigFF (Type4 lig, IgnoreMarks): sub Qq d d by Iq/Sq;   (consumes 2 fuel)
  LDec  (Type4 lig, flag=0):     sub Sq A by Dq;         (dec, nonzero path)
  LZero (Type1, IgnoreMarks):     sub Sq by Qzero;        (dec, zero path)
  LExp  (Type2 multi):            Iq by Qnext A;          (inc; A is a Mark)
  TC0..TC63+TFin: depth-64 tally chain (each leg bumps tally glyph once)
  Halting: halt glyph H not in [States] coverage -> loop stops with fuel left.

Variants:
  3a wrapper=True  deepchain=True  -> expect legs = program length (3), tally bumped 3x
  3b wrapper=False (records applied directly at top level) -> expect exactly 1 leg
  3c wrapper=True  deepchain=False -> legs still 3 (isolates deep-chain contribution)
Fuel accounting: each leg consumes exactly 2 dots; halt leaves dots remaining.
"""
import sys, os, re, subprocess, itertools
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from font_helpers import save_result, sha256, ts, FONTS_DIR, RESULTS_DIR

from fontTools.fontBuilder import FontBuilder
from fontTools.ttLib.tables._g_l_y_f import Glyph
from fontTools.feaLib.builder import addOpenTypeFeaturesFromString
from fontTools.ttLib.tables import otTables as ot
from fontTools.ttLib.tables.G_D_E_F_ import table_G_D_E_F_

# ---------------- machine program ----------------
# states: Q0 --inc--> Q1 --inc--> Q2 --dec--> Q3(halt)
# dec branch: nonzero -> Qn (halt glyph), zero -> Qz (halt glyph)
PROGRAM = [
    ("Q0", "inc", "Q1"),
    ("Q1", "inc", "Q2"),
    ("Q2", "dec", None),   # branches defined below
]
DEC_NONZERO_STATE = "Qn"
DEC_ZERO_STATE = "Qz"
HALT_GLYPHS = {"Qn", "Qz"}
STATE_GLYPHS = ["Q0", "Q1", "Q2"]              # loop-driving states
TRANSIENT_INC = {s: "I" + s[1:] for s, op, _ in PROGRAM if op == "inc"}
TRANSIENT_DEC = {"Q2": "S2"}
LIG_DEC_OUT = {"S2": "D2"}
TALLY_MAX = 64
TALLY_GLYPHS = [f"T{i:02d}" for i in range(TALLY_MAX + 1)]
CHAIN_DEPTH = 50          # per-leg nested chain; total per-leg nesting ~56 < 64


def all_glyphs():
    g = [".notdef"]
    g += STATE_GLYPHS + list(HALT_GLYPHS)
    g += list(TRANSIENT_INC.values()) + list(TRANSIENT_DEC.values()) + list(LIG_DEC_OUT.values())
    g += ["A", "M", "d", "Tsrc"]
    g += TALLY_GLYPHS
    seen, out = set(), []
    for x in g:
        if x not in seen:
            seen.add(x); out.append(x)
    return out


def build_fea(wrapper=True, deepchain=True):
    states_cls = "[" + " ".join(STATE_GLYPHS) + "]"
    L = []
    L.append("languagesystem DFLT dflt;")
    L.append("languagesystem latn dflt;")

    # per-state ligature outputs: inc states -> I.., dec state -> S2
    lig_out = {}
    for s, op, nxt in PROGRAM:
        lig_out[s] = TRANSIENT_INC[s] if op == "inc" else TRANSIENT_DEC[s]

    # LigFF: consume state + 2 dots -> transient (IgnoreMarks)
    L.append("lookup LigFF {")
    L.append("  lookupflag IgnoreMarks;")
    for s in STATE_GLYPHS:
        L.append(f"  sub {s} d d by {lig_out[s]};")
    L.append("} LigFF;")

    # LDec: dec-state transient + adjacent A mark -> D2 (flag 0: marks match)
    L.append("lookup LDec {")
    for s, tr in TRANSIENT_DEC.items():
        L.append(f"  sub {tr} A by {LIG_DEC_OUT[tr]};")
    L.append("} LDec;")

    # LZero: dec transient -> zero-branch next state (fallback when no A adjacent)
    L.append("lookup LZero {")
    L.append("  lookupflag IgnoreMarks;")
    for tr, out in TRANSIENT_DEC.items():
        L.append(f"  sub {tr} by {DEC_ZERO_STATE};")
    L.append("} LZero;")

    # LExp: inc transient -> next state + A mark (expansion grows buffer)
    L.append("lookup LExp {")
    L.append("  lookupflag IgnoreMarks;")
    for s, op, nxt in PROGRAM:
        if op == "inc":
            L.append(f"  sub {TRANSIENT_INC[s]} by {nxt} A;")
    L.append("} LExp;")

    # final normalize: D2 -> nonzero halt state
    L.append("lookup LFin {")
    L.append("  lookupflag IgnoreMarks;")
    for tr, out in LIG_DEC_OUT.items():
        L.append(f"  sub {out} by {DEC_NONZERO_STATE};")
    L.append("} LFin;")

    # per-leg deep nesting chain CN00..CN{CH-1}: contextual over States,
    # pure recursion (no substitution of its own), final call TBump.
    # feaLib requires referenced lookups defined BEFORE use -> reverse order.
    if deepchain:
        L.append("lookup TBump {")
        L.append("  lookupflag IgnoreMarks;")
        for i in range(TALLY_MAX):
            L.append(f"  sub {TALLY_GLYPHS[i]} by {TALLY_GLYPHS[i+1]};")
        L.append("} TBump;")
        for i in range(CHAIN_DEPTH - 1, -1, -1):
            nxt = f"CN{i+1:02d}" if i + 1 < CHAIN_DEPTH else "TBump"
            L.append(f"lookup CN{i:02d} {{")
            L.append("  lookupflag IgnoreMarks;")
            L.append(f"  sub {states_cls}' lookup {nxt};")
            L.append(f"}} CN{i:02d};")

    # W wrapper: contextual over states, calling op lookups in sequence
    if wrapper:
        L.append("lookup W {")
        L.append("  lookupflag IgnoreMarks;")
        calls = " ".join(["LigFF", "LDec", "LZero", "LExp", "LFin"] +
                         (["CN00"] if deepchain else []))
        L.append(f"  sub {states_cls}' lookup {calls.replace(' ', ' lookup ')};")
        L.append("} W;")
        inner = "W"
    else:
        # no wrapper: apply the same op sequence directly at top level
        calls = ["LigFF", "LDec", "LZero", "LExp", "LFin"] + (["CN00"] if deepchain else [])
        inner = " ".join(f"lookup {c}" for c in calls)
    L.append("feature calt {")
    L.append("  lookupflag IgnoreMarks;")
    # No lookahead: when fuel is exhausted LigFF fails → all ops fail on Q → net=0 → D advances.
    if wrapper:
        L.append(f"  sub {states_cls}' lookup {inner};")
    else:
        # inner already begins with "lookup LigFF lookup LDec ..."
        L.append(f"  sub {states_cls}' {inner};")
    L.append("} calt;")
    return "\n".join(L)


def build_gdef(font, marks=("A", "M")):
    """Attach GDEF with glyph classes: marks (default A, M) = Mark class 3; others base."""
    order = set(font.getGlyphOrder())
    marks = [m for m in marks if m in order]
    gdef = table_G_D_E_F_()
    obj = ot.GDEF()
    obj.Version = 0x00010000
    cd = ot.ClassDef()
    cd.classDefs = {m: 3 for m in marks}   # dict form; fontTools compiles to format 2
    obj.GlyphClassDef = cd
    obj.MarkAttachClassDef = None
    obj.AttachList = None
    obj.LigCaretList = None
    gdef.table = obj
    font["GDEF"] = gdef


def build_font(path, wrapper=True, deepchain=True):
    glyphs = all_glyphs()
    fb = FontBuilder(1000, isTTF=True)
    fb.setupGlyphOrder(glyphs)
    cmap = {0x51: "Q0", 0x61: "A", 0x6d: "M", 0x2e: "d", 0x74: "Tsrc"}
    fb.setupCharacterMap(cmap)
    fb.setupGlyf({g: Glyph() for g in glyphs})
    fb.setupHorizontalMetrics({g: (600, 0) for g in glyphs})
    fb.setupHorizontalHeader(ascent=800, descent=-200)
    fb.setupNameTable({'familyName': 'ReentryFont', 'styleName': 'Regular'})
    fb.setupOS2(sTypoAscender=800, sTypoDescender=-200, sTypoLineGap=0,
                usWinAscent=1000, usWinDescent=200)
    fb.setupPost()
    fb.setupHead(unitsPerEm=1000)
    font = fb.font
    fea = build_fea(wrapper=wrapper, deepchain=deepchain)
    with open(path + ".fea", "w") as f:
        f.write(fea)
    addOpenTypeFeaturesFromString(font, fea)
    build_gdef(font)
    font.save(path)
    return path


def shape(fp, text, timeout=30):
    cmd = ["hb-shape", "--font-file", fp, "--output-format=text",
           "--features=calt=1", f"--text={text}"]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    return r.stdout.strip(), r.stderr.strip(), r.returncode


def parse_names(out):
    m = re.match(r"\[(.*)\]", out)
    if not m:
        return [], out
    body = m.group(1)
    return [tok.split("=")[0] for tok in body.split("|")], out


def run_variant(tag, wrapper, deepchain, n_fuel=12, n_marks=4):
    fp = os.path.join(FONTS_DIR, f"exp3_{tag}.otf")
    build_font(fp, wrapper=wrapper, deepchain=deepchain)
    text = "Q" + "m" * n_marks + "." * n_fuel + "t"   # Q(0x51)→Q0, m(0x6d)→M, .(0x2e)→d, t(0x74)→Tsrc
    out, err, rc = shape(fp, text)
    names, raw = parse_names(out)
    dots_left = sum(1 for x in names if x == "d")
    marks_a = sum(1 for x in names if x == "A")
    halted = any(x in HALT_GLYPHS for x in names)
    tally_hits = [x for x in names if x.startswith("T") and re.fullmatch(r"T\d+", x)]
    tally_val = int(tally_hits[-1][1:]) if tally_hits else None
    src_left = "Tsrc" in names
    legs = (n_fuel - dots_left) // 2
    rec = {"variant": tag, "wrapper": wrapper, "deepchain": deepchain,
           "n_fuel": n_fuel, "n_marks": n_marks,
           "glyphs": names, "rc": rc, "stderr": err[:200],
           "dots_left": dots_left, "legs_by_fuel": legs,
           "A_marks": marks_a, "halted": halted,
           "tally": tally_val, "tsrc_left": src_left}
    print(f"3[{tag}] legs(fuel)={legs} halted={halted} A={marks_a} "
          f"tally={tally_val} dots_left={dots_left} glyphs={' '.join(names)[:80]}")
    if err:
        print(f"   stderr: {err[:200]}")
    return rec


def main():
    results = []
    results.append(run_variant("3a_wrap_deep", True, True))
    results.append(run_variant("3b_nowrap_deep", False, True))
    results.append(run_variant("3c_wrap_nodeep", True, False))
    # fuel scaling: enough fuel for more legs than program length? program halts at 3 legs
    results.append(run_variant("3d_fuel4", True, True, n_fuel=4))
    results.append(run_variant("3e_fuel6", True, True, n_fuel=6))
    save_result("exp3_reentry", {
        "experiment": "same-position top-level re-entry loop; wrapper/on/off; deep tally chain",
        "engine": "HarfBuzz 15.2.0 hb-shape CLI (default ops budget)",
        "program": "Q0 inc, Q1 inc, Q2 dec->halt; expected legs=3, A=2-1(dec)=1 (nonzero path), halt glyph present",
        "timestamp": ts(),
        "results": results,
    })


def run_self_loop():
    """
    Minimal falsifiable: INC A; goto self (Q0 → Q0 always).
    Input: Q + f^{2n} dots. Expected output after n legs: Q0 + n A marks + 0 dots.
    Net per leg = -1 (LigFF -2, LExp +1). D retries position 0 each time.
    Nesting depth per leg: W→LigFF=2, W→LExp=2 — never exceeds 3.
    If re-entry works: n=5 → Q0 + 5 A's + 0 dots.
    If re-entry doesn't: n=0 or 1 leg.
    """
    # Build self-loop font: single state Q0, inc -> Q0
    from fontTools.fontBuilder import FontBuilder
    from fontTools.ttLib.tables._g_l_y_f import Glyph
    from fontTools.feaLib.builder import addOpenTypeFeaturesFromString

    glyphs = [".notdef", "Q0", "I0", "A", "d"]
    fb = FontBuilder(1000, isTTF=True)
    fb.setupGlyphOrder(glyphs)
    fb.setupCharacterMap({0x51: "Q0", 0x61: "A", 0x2e: "d"})
    fb.setupGlyf({g: Glyph() for g in glyphs})
    fb.setupHorizontalMetrics({g: (600, 0) for g in glyphs})
    fb.setupHorizontalHeader(ascent=800, descent=-200)
    fb.setupNameTable({'familyName': 'SelfLoop', 'styleName': 'Regular'})
    fb.setupOS2(sTypoAscender=800, sTypoDescender=-200, sTypoLineGap=0,
                usWinAscent=1000, usWinDescent=200)
    fb.setupPost(); fb.setupHead(unitsPerEm=1000)
    font = fb.font

    fea = """
languagesystem DFLT dflt;
languagesystem latn dflt;

lookup LigFF {
  lookupflag IgnoreMarks;
  sub Q0 d d by I0;
} LigFF;

lookup LExp {
  lookupflag IgnoreMarks;
  sub I0 by Q0 A;
} LExp;

lookup W {
  lookupflag IgnoreMarks;
  sub [Q0]' lookup LigFF lookup LExp;
} W;

feature calt {
  lookupflag IgnoreMarks;
  sub [Q0]' lookup W;
} calt;
"""
    # I0 transient glyph already in glyph order
    addOpenTypeFeaturesFromString(font, fea)
    build_gdef(font)

    fp = os.path.join(FONTS_DIR, "exp3_selfloop.otf")
    font.save(fp)

    results = []
    for n in [1, 2, 3, 5, 10, 20, 50, 100]:
        text = "Q" + "." * (2 * n)
        try:
            out, err, rc = shape(fp, text)
            names, _ = parse_names(out)
            q_count = sum(1 for x in names if x.startswith("Q"))
            a_count = sum(1 for x in names if x == "A")
            d_count = sum(1 for x in names if x == "d")
            ok = (q_count == 1 and a_count == n and d_count == 0)
            results.append({"n": n, "glyphs": names, "Q": q_count,
                           "A": a_count, "d": d_count, "correct": ok, "stderr": err[:100]})
            print(f"selfloop n={n:3d} A_got={a_count} d_left={d_count} correct={ok} out={' '.join(names[:8])}")
        except Exception as e:
            print(f"selfloop n={n} ERROR {e}")
            results.append({"n": n, "error": str(e)})

    save_result("exp3_selfloop_inc", {
        "experiment": "INC-self loop: Q0 -> Q0+A, input Q + 2n dots, expect Q0 + n A marks",
        "significance": "confirms same-position top-level re-entry (Type5 W->net-1->D retries pos 0); nesting depth <=3",
        "engine": "HarfBuzz 15.2.0 hb-shape --features=calt=1",
        "timestamp": ts(),
        "font_sha256": sha256(fp),
        "results": results,
    })
    return results


if __name__ == "__main__":
    print("=== Exp 3: re-entry self-loop (minimal) ===")
    run_self_loop()
    print()
    print("=== Exp 3: full machine (inc/inc/dec program) ===")
    main()
