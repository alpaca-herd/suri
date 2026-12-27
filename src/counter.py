"""A fixed multi-stack interpreter; the input, not the generator, supplies the program.

Each state transition consumes one homogeneous tick. A transition can pop one
projection and prepend at most one mark. A second contextual level ensures
that D observes only the net length change. No runtime callbacks are needed.
"""
from dataclasses import dataclass
from build import compile_font
from engine import FONTS
from pixels import renderer

FONT = FONTS / "Counters.ttf"
OP = {"A":"IncA", "B":"IncB", "a":"DecA", "b":"DecB", "J":"Jump",
      ":":"Digit", ";":"End", "!":"Halt", "R":"Read", "W":"Write",
      "S":"Store", "L":"Load", "|":"Sep"}
STACK = {
    "right": ["r"+op for op in OP.values()],
    "left":  ["l"+op for op in OP.values()],
    "target": ["address"], "a": ["unitA"], "b": ["unitB"],
    "input": ["in0","in1"], "file": ["disk0","disk1"],
    "out": ["out0","out1"], "screen": ["screen0","screen1"],
}
# x,y initialise the two counters; the remaining program alphabet is disjoint.
CMAP = {"@":"qFetch", "x":"unitA", "y":"unitB", "0":"in0", "1":"in1",
        ".":"tick", "~":"block", **{char:"r"+name for char, name in OP.items()}}
BLOCK = 32
TERMINAL = {"Stop":"ok", "Syntax":"bad", "EOF":"eof"}


@dataclass(frozen=True)
class Rule:
    read: str | None
    choices: dict[str, tuple[str, str]]
    default: tuple[str, str]


def program():
    """Finite control. No constants depend on any test program or step bound."""
    rules = {}

    def assign(q, dest, push=""):
        rules[q] = Rule(None, {}, (dest, push))

    def read(q, stack, choices, default=("Syntax","")):
        rules[q] = Rule(stack, choices, default)

    # The PC is the boundary between reversed left and forward right.
    ops = [op for op in OP.values() if op not in {"Digit", "End"}]
    read("Fetch", "right", {"r"+op:(op, "l"+op) for op in ops})
    for reg in ("A","B"):
        assign("Inc"+reg, "Fetch", "unit"+reg)
        read("Dec"+reg, reg.lower(), {"unit"+reg:("Jump","")}, ("NotTaken",""))
    read("Jump", "right", {"rDigit":("Count","lDigit"), "rEnd":("Rewind","lEnd")})
    assign("Count", "Jump", "address")
    read("NotTaken", "right", {"rDigit":("NotTaken","lDigit"), "rEnd":("Fetch","lEnd")})
    rewind = {"l"+op:("Rewind","r"+op) for op in OP.values()}
    rewind["lSep"] = ("Seek", "lSep")  # never rewind across an earlier program
    read("Rewind", "left", rewind, ("Seek",""))
    read("Seek", "target", {"address":("Skip","")}, ("Fetch",""))
    read("Skip", "right", {"r"+op:("SkipArg" if op in ("Jump","DecA","DecB") else "Seek",
                                  "l"+op) for op in ops if op != "Sep"})
    read("SkipArg","right", {"rDigit":("SkipArg","lDigit"), "rEnd":("Seek","lEnd")})

    # Fixed I/O services. One-bit input stream, LIFO file, ordered stdout.
    for q, stack, prefix in [("Read","input","in"), ("Load","file","disk")]:
        read(q, stack, {prefix+"0":("Fetch",""), prefix+"1":("Fetch","unitA")}, ("EOF",""))
    for q, prefix in [("Write","out"), ("Store","disk")]:
        read(q, "a", {"unitA":("Fetch",prefix+"1")}, ("Fetch",prefix+"0"))
    assign("Sep", "Fetch")
    read("Halt","out", {"out"+bit:("Halt","screen"+bit) for bit in "01"}, ("Stop",""))
    return rules


def generate():
    rules = program()
    marks = [glyph for stack in STACK.values() for glyph in stack]
    names = [*marks, "f", "bit0", "bit1", *TERMINAL.values()]
    names += ["q"+q for q in [*rules,*TERMINAL]]
    lines = [
        "@marks = ["+" ".join(marks)+"];",
        "table GDEF { GlyphClassDef , , @marks, ; } GDEF;",
        "@running = ["+" ".join("q"+q for q in rules)+"];",
        "lookup Expand { sub tick by f f; sub block by "+" ".join(["f"]*(2*BLOCK))+"; } Expand;",
    ]
    groups = {stack:[] for stack in STACK}
    burn, fallback, push, commit = [], [], [], []
    for q, rule in rules.items():
        token = "u"+q
        names.append(token)
        burn.append(f"sub q{q} f f by {token};")
        for mark, (dest, out) in [*rule.choices.items(), ("", rule.default)]:
            assert dest in rules or dest in TERMINAL
            assert out == "" or out in marks
            target = "q"+dest
            if out:
                lit = f"v{q}_{mark}"
                names.append(lit)
                push.append(f"sub {lit} by {target} {out};")
                target = lit
            if mark:
                assert mark in STACK[rule.read]
                groups[rule.read].append(f"sub {token} {mark} by {target};")
            else:
                fallback.append(f"sub {token} by {target};")

    def lookup(name, body, flags=""):
        lines.extend([f"lookup {name} {{", *([flags] if flags else []), *body, f"}} {name};"])

    lookup("Burn", burn, "lookupflag IgnoreMarks;")
    calls = ["Burn"]
    for stack, body in groups.items():
        if not body:
            continue
        lines.append(f"@s{stack} = ["+" ".join(STACK[stack])+"];")
        lookup("Pop"+stack, body, f"lookupflag UseMarkFilteringSet @s{stack};")
        calls.append("Pop"+stack)
    lookup("Fallback", fallback)
    lookup("Emit", push)
    calls.extend(["Fallback","Emit"])
    lookup("W", ["sub @running' "+" ".join("lookup "+c for c in calls)+";"])
    lookup("D", ["sub @running' lookup W;"])
    for state, glyph in TERMINAL.items():
        commit.append(f"sub q{state} by {glyph};")
    # A partial flush is internal state. Reveal the screen only after qStop.
    lookup("ShowBit", ["sub screen0 by bit0;", "sub screen1 by bit1;"])
    lookup("Print", ["sub [qStop bit0 bit1] [screen0 screen1]' lookup ShowBit;"])
    lookup("Commit", commit)
    lines.append("feature calt { lookup Expand; lookup D; lookup Print; lookup Commit; } calt;")
    return names, "\n".join(lines)+"\n"


def build(path=FONT):
    names, source = generate()
    labels = {"bit0":"0", "bit1":"1", "ok":"OK ", "bad":"ERR", "eof":"EOF"}
    labels.update({"q"+q:"WAIT" for q in program()})
    labels.update({"q"+q:"FAIL" for q in TERMINAL})
    return compile_font(path, "Glyph Counters", CMAP, names, source, render=renderer(labels))


def decode(glyphs):
    head, *tail = glyphs
    assert head.startswith("q") or head in TERMINAL.values(), head
    known = {g for marks in STACK.values() for g in marks} | {"bit0", "bit1", "f"}
    assert not set(tail) - known, set(tail)-known
    assert tail.count("f") % 2 == 0
    return dict(state=head, a=tail.count("unitA"), b=tail.count("unitB"),
                input="".join(g[-1] for g in tail if g in STACK["input"]),
                file="".join(g[-1] for g in tail if g in STACK["file"]),
                output="".join(g[-1] for g in tail if g in ("bit0","bit1")),
                remaining=tail.count("f")//2)


if __name__ == "__main__":
    print(build())
