"""Control experiments. All tests run on stock libharfbuzz via its public C API."""
import itertools
import logging

import paths  # noqa: F401
from build import compile_font
from engine import Engine, SMALL, RESULTS, save_json, trace, version
from exp4_cross_range import _attach_gsub, mk_chain_f3, mk_single

PROD = {"A": "BC", "B": "AAA", "C": ""}


def positive_reentry(font):
    # A(a) -> B(a) -> write b -> A(b) -> write c. A is the SAME lookup.
    a = mk_chain_f3(["a"], [(0, 1)])
    a.SubTable.extend(mk_chain_f3(["b"], [(0, 3)]).SubTable)
    a.SubTableCount = len(a.SubTable)
    b = mk_chain_f3(["a"], [(0, 2), (0, 0)])
    _attach_gsub(font, [a, b, mk_single({"a": "b"}), mk_single({"b": "c"}),
                        mk_single({"s": "endmark"})], "calt", [0, 4])


def check(path, text, expect, valid=True):
    with Engine(path) as engine:
        result = engine.shape(text)
        assert result.ok == valid, (path, text, result)
        if valid:
            assert result.require() == tuple(expect.split()), result
        return dict(font=path.name, sha256=engine.sha, input=text,
                    shape_return=result.shape_return, buffer_ok=result.buffer_ok,
                    diagnostic_glyphs=result.names, cli=trace(path, text))


def queue_font():
    lines = ["""@Data = [A B C];
@Hot = [HA HB HC];
table GDEF { GlyphClassDef , , [A B C gap], ; } GDEF;
lookup Expand { sub tick by W W W; } Expand;
lookup Arm { sub @Data by @Hot; } Arm;
lookup Restore { sub @Hot by @Data; } Restore;
lookup Erase { sub [HA HB HC WA WB WC] by gap; } Erase;"""]
    for x in "ABC":
        lines.append(f"lookup Select{x} {{ sub @Data by W{x}; }} Select{x};")
    for x in ["A", "B", "C", "gap"]:
        lines.append(f"lookup Put{x} {{ sub W by {x}; }} Put{x};")
    lines.append("lookup Write { lookupflag IgnoreMarks;")
    for x, rule in PROD.items():
        cells = [*rule, *(["gap"] * (3 - len(rule)))]
        out = " ".join(f"W' lookup Put{v}" for v in cells)
        lines.append(f"  sub W{x}' lookup Erase {out};")
    lines.append("} Write;")
    lines.append("lookup Pair { lookupflag UseMarkFilteringSet @Data;")
    for x in PROD:
        lines.append(f"  sub H{x}' lookup Erase @Data' lookup Select{x} lookup Write;")
    lines.append("""} Pair;
lookup Reserve { lookupflag IgnoreMarks; sub @Hot' lookup Pair W W W; } Reserve;
feature calt {
    lookup Expand;
    sub @Data' lookup Arm lookup Reserve lookup Restore;
} calt;""")
    return compile_font(SMALL / "exp6_tag.ttf", "Tag Queue",
                        {"A": "A", "B": "B", "C": "C", ".": "tick"},
                        "W HA HB HC WA WB WC gap".split(), "\n".join(lines))


def test_queue():
    samples = {}
    total = 0
    with Engine(queue_font()) as engine:
        for length in range(1, 5):
            for word in itertools.product("ABC", repeat=length):
                initial = q = "".join(word)
                consumed = 0
                for n in range(7):
                    text = initial + "."*n
                    names = engine.shape(text).require()
                    actual = "".join(g for g in names if g in PROD)
                    assert not set(names) - {"A","B","C","W","gap"}
                    assert actual == q and names.count("W") == 3*(n-consumed), (text, names, q)
                    assert len(names) == length + 3*n
                    total += 1
                    if initial == "ABA" and n <= 4:
                        samples[text] = dict(observed=actual, glyphs=names, spent=consumed)
                    if len(q) >= 2:
                        q = q[2:] + PROD[q[0]]
                        consumed += 1
        return dict(rules=PROD, font_sha256=engine.sha, cases=total, samples=samples,
                    cli=trace(engine.path, "ABA..."))


def main():
    logging.getLogger("fontTools.ttLib.tables._h_e_a_d").setLevel(logging.ERROR)
    results = {"harfbuzz": version, "calls": []}
    for d in (64, 65):
        results["calls"].append(check(SMALL / f"exp1a_depth{d:03}.otf", "a", "b", d == 64))
    results["calls"].append(check(SMALL / "exp1b_restart_cycle2.otf", "a", "", False))
    p = compile_font(SMALL / "exp6_recurse.ttf", "Recurse", {"a":"a","s":"s"},
                     ["b","c","endmark"], "", patch=positive_reentry)
    results["calls"].append(check(p, "as", "c endmark"))
    p = compile_font(SMALL / "exp6_pair.ttf", "Pair", {"A":"A","B":"B","p":"p"}, ["H","x"], """
table GDEF { GlyphClassDef , , [A p], ; } GDEF;
lookup Mark { sub A by H; } Mark;
lookup First { sub H by x; } First;
lookup Last { sub B by p; } Last;
lookup Child { lookupflag IgnoreMarks; sub H' lookup First B' lookup Last; } Child;
feature calt { sub A' lookup Mark lookup Child; } calt;""")
    results["pairs"] = [check(p, text, " ".join(out)) for text, out in [
        ("AABB", "xxpp"), ("AAABB", "xxHpp"), ("AABBB", "xxppB"),
        ("ApppppB", "xpppppp"), ("BABA", "BxpH")]]
    results["queue"] = test_queue()
    print("exp6: positive recursion, depth, remote writes,", results["queue"]["cases"], "queue cases")
    save_json(RESULTS / "exp6_controls.json", results)


if __name__ == "__main__":
    main()
