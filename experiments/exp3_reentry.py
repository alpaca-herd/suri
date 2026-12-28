"""Positive/negative controls for same-position re-entry. See exp3_before_fix.json."""
import paths  # noqa: F401
from build import compile_font
from engine import Engine, SMALL, RESULTS, save_json, trace, version


def build_fea(wrapper=True, deepchain=True):
    # The counter is after the last clock. A mark set lets only Burn see clocks.
    lines = ["""@states = [Q0 Q1 Q2];
@transient = [I0 I1 S2];
@marks = [A M d];
@fuel = [d];
table GDEF { GlyphClassDef , , @marks, ; } GDEF;
lookup Burn {
    lookupflag UseMarkFilteringSet @fuel;
    sub Q0 d d by I0;
    sub Q1 d d by I1;
    sub Q2 d d by S2;
} Burn;
lookup Pop { sub S2 A by Qn; } Pop;
lookup Empty { sub S2 by Qz; } Empty;
lookup Push { sub I0 by Q1 A; sub I1 by Q2 A; } Push;"""]
    calls = ["Burn"]
    if deepchain:
        lines.append("""lookup Bump {
    sub T0 by T1;
    sub T1 by T2;
    sub T2 by T3;
} Bump;
lookup Count {
    lookupflag IgnoreMarks;
    sub @transient' [T0 T1 T2]' lookup Bump;
} Count;""")
        next_name = "Count"
        for i in reversed(range(50)):
            lines.append(f"lookup C{i} {{ sub @transient' lookup {next_name}; }} C{i};")
            next_name = f"C{i}"
        calls.append(next_name)
    calls.extend(["Pop", "Empty", "Push"])
    action = " ".join("lookup " + name for name in calls)
    if wrapper:
        lines.append(f"lookup W {{ sub @states' {action}; }} W;")
        action = "lookup W"
    lines.append(f"feature calt {{ sub @states' {action}; }} calt;")
    return "\n".join(lines) + "\n"


def build_font(path, wrapper=True, deepchain=True):
    src = build_fea(wrapper, deepchain)
    path.with_suffix(".otf.fea").write_text(src)
    compile_font(path, "Reentry",
                 {"Q": "Q0", "D": "Q2", "a": "A", "m": "M", ".": "d", "t": "T0"},
                 "Q1 Qn Qz I0 I1 S2 T1 T2 T3".split(), src)


def run_variant(name, wrapper, deepchain, n_fuel, head, expected):
    path = SMALL / f"exp3_{name}.otf"
    build_font(path, wrapper, deepchain)
    text = head + "mmmm" + "." * n_fuel + "t"
    with Engine(path) as engine:
        names = engine.shape(text).require()
        used = (n_fuel - names.count("d")) // 2
        tally = int(names[-1][1:])
        assert (names[0], names.count("A"), used, tally) == expected, (name, names)
        assert names == ((expected[0],) + ("A",)*expected[1] + ("M",)*4 +
                         ("d",)*(n_fuel - 2*used) + (f"T{tally}",))
        return dict(variant=name, wrapper=wrapper, deepchain=deepchain, input=text,
                    font_sha256=engine.sha, glyphs=names, tally=tally, legs_by_fuel=used,
                    halted=names[0] in {"Qn", "Qz"}, trace=trace(path, text))


def run_self_loop():
    path = SMALL / "exp3_selfloop.otf"
    compile_font(path, "SelfLoop", {"Q": "Q0", "a": "A", ".": "d"}, ["I0"], """
table GDEF { GlyphClassDef , , [A], ; } GDEF;
lookup Burn { lookupflag IgnoreMarks; sub Q0 d d by I0; } Burn;
lookup Push { sub I0 by Q0 A; } Push;
lookup W { sub Q0' lookup Burn lookup Push; } W;
feature calt { sub Q0' lookup W; } calt;
""")
    checks = []
    with Engine(path) as engine:
        for n in [*range(101), 128, 256, 512, 1024, 2048]:
            text = "Q" + "." * (2*n)
            names = engine.shape(text).require()
            assert names == ("Q0",) + ("A",) * n
            checks.append([n, names.count("A")])
        assert engine.shape("Q....", calt=False).require() == ("Q0","d","d","d","d")
        save_json(RESULTS / "exp3_selfloop_inc.json", dict(
            engine=version, font_sha256=engine.sha, input="Q + 2n dots",
            columns=["n", "A (complete glyph list checked)"], checks=checks,
            example=trace(path, "Q......")))


def main():
    cases = [
        ("3a_wrap_deep", True, True, 12, "Q", ("Qn", 1, 3, 3)),
        ("3b_nowrap_deep", False, True, 12, "Q", ("Q1", 1, 1, 1)),
        ("3c_wrap_nodeep", True, False, 12, "Q", ("Qn", 1, 3, 0)),
        ("3d_fuel4", True, True, 4, "Q", ("Q2", 2, 2, 2)),
        ("3e_fuel6", True, True, 6, "Q", ("Qn", 1, 3, 3)),
        ("3f_empty", True, True, 2, "D", ("Qz", 0, 1, 1)),
        ("3g_odd", True, True, 1, "D", ("Q2", 0, 0, 0)),
    ]
    results = [run_variant(*case) for case in cases]
    save_json(RESULTS / "exp3_reentry.json", dict(
        engine=version, results=results,
        correction="Empty applies only to S2 after Burn, never to unfunded Q2. Count acts on T0..T2."))
    run_self_loop()
    print("exp3:", [(r["variant"], r["glyphs"][0], r["tally"]) for r in results])


if __name__ == "__main__":
    main()
