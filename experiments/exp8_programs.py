"""Two independent oracles: raw multistack transitions and guest-level semantics."""
from collections import deque
import random
from itertools import product
import paths  # noqa: F401
from engine import Engine, RESULTS, save_json, trace, version
from counter import BLOCK, CMAP, FONT, STACK, TERMINAL, build, decode, program


def microtrace(text, limit):
    # Abstract stack machine. There are no glyph positions or lookups in this model.
    stacks = {name:deque() for name in STACK}
    owner = {g:k for k, symbols in STACK.items() for g in symbols}
    for ch in text[1:]:
        g = CMAP[ch]
        stacks[owner[g]].append(g)
    q = "Fetch"
    rules = program()
    for step in range(limit + 1):
        yield TERMINAL.get(q, "q"+q), stacks
        if q in TERMINAL:
            return
        r = rules[q]
        item = stacks[r.read][0] if r.read and stacks[r.read] else ""
        if item in r.choices:
            stacks[r.read].popleft()
        q, push = r.choices.get(item, r.default)
        if push:
            stacks[owner[push]].appendleft(push)


def guest(text, limit=256):
    """Guest oracle intentionally knows no font alphabet, code stacks or clock model."""
    a, b = text.count("x"), text.count("y")
    stdin = deque(c for c in text if c in "01")
    disk, stdout = [], []
    state = "bad"
    steps = 0
    for code in text.lstrip("@xy01").split("|"):
        prog = []
        while code:
            inst, code = code[0], code[1:]
            addr = None
            if inst in "abJ":
                arg, code = code.split(";", 1)
                assert set(arg) <= {":"}
                addr = len(arg)
            prog.append((inst, addr))
        pc = 0
        while pc < len(prog):
            steps += 1
            if steps > limit:
                return None
            op, arg = prog[pc]
            pc += 1
            if op == "A":
                a += 1
            elif op == "B":
                b += 1
            elif op == "a":
                if a:
                    a -= 1
                    pc = arg
            elif op == "b":
                if b:
                    b -= 1
                    pc = arg
            elif op == "J":
                pc = arg
            elif op in "RL":
                if not (stdin if op == "R" else disk):
                    state = "eof"
                    break
                a += int(stdin.popleft() if op == "R" else disk.pop())
            elif op in "SW":
                (disk if op == "S" else stdout).append(str(int(a > 0)))
                a = max(0, a-1)
            elif op == "!":
                state = "ok"
                break
            else:
                raise AssertionError(op)
        if state in {"ok","eof"}:
            break
    return dict(state=state, a=a, b=b, input="".join(stdin),
                file="".join(reversed(disk)), output="".join(stdout) if state=="ok" else "")


def check_prefix(font, text, limit):
    cases = 0
    for k, (q, stacks) in enumerate(microtrace(text, limit)):
        # Start over for every k, and supply no intermediate answers.
        names = font.shape(text+"."*k).require()
        assert names[0] == q, (text, k, q, names[:10])
        assert q == "ok" or not {"bit0","bit1"}.intersection(names)
        body = [g.replace("bit","screen") for g in names[1:]]
        assert len(body) == sum(map(len, stacks.values()))
        for name, letters in STACK.items():
            assert [g for g in body if g in letters] == list(stacks[name]), (text, k, name)
        cases += 1
    return cases


def check_guest(font, text, blocks=12):
    expected = guest(text)
    assert expected is not None
    result = decode(font.shape(text+"~"*blocks).require())
    used = BLOCK*blocks - result.pop("remaining")
    assert result == expected, (text, expected, result)
    return dict(source=text, clocks=blocks*BLOCK, used=used, **result)


def main():
    build()
    rng = random.Random(12627)
    with Engine(FONT) as font:
        prefix = 0
        example = ["@!", "@xS|LW!", "@0110RSRS|LWLW!", "@R!", "@L!",
                   "@01RWRW!", "@xxxBa;!", "@yyyyAb;!", "@xxAa::;J:::;WW!",
                   "@J::;AWW!", "@xxxxABa:;!", "@yxb:;a;!", "@J;", "@AJ;",
                   "@1RS|AAa;LW!", "@xa:;A!", "@a;!", "@b;!", "@A|Ba;!"]
        for text in example:
            prefix += check_prefix(font, text, 150)
        samples = [check_guest(font, text) for text in example if guest(text) is not None]
        for bits in range(1, 6):
            for inputs in product("01", repeat=bits):
                prefix_text = "@"+"".join(inputs)
                samples.append(check_guest(font, prefix_text+"RS"*bits+"|"+"LW"*bits+"!"))
                samples.append(check_guest(font, prefix_text+"RW"*bits+"!"))
        for _ in range(350):
            width = rng.randint(2, 10)
            code = []
            for i in range(width):
                op = rng.choice("AABBabJWSRL")
                suffix = ":"*rng.randint(i+1, width)+";" if op in "abJ" else ""
                code.append(op+suffix)
            text = "@" + "x"*rng.randrange(4) + "y"*rng.randrange(4) + "011010" + "".join(code)+"!"
            samples.append(check_guest(font, text, blocks=24))
        # Both counters grow and shrink, and the branch is tested at zero.
        for n in [0, 1, 2, 4, 16, 32, 64, 100]:
            for init, loop in [("x","Ba;"), ("y","Ab;")]:
                samples.append(check_guest(font, "@"+init*n+loop+"!", blocks=55))
        assert font.shape("@W!~", calt=False).require()[0] == "qFetch"
        for n in [0,1,2,31,32,33,127,256,512,1024,2048]:
            r = decode(font.shape("@AJ;"+"."*n).require())
            assert r["state"].startswith("q") and r["remaining"] == 0
        rejects = {}
        for text in ["@a", "@:", "@J:::;!", "@A", "@R!", "@L!"]:
            state = decode(font.shape(text+"~~").require())["state"]
            assert state in {"bad", "eof"}
            rejects[text] = state
        save_json(RESULTS / "exp8_programs.json", dict(
            harfbuzz=version, font=FONT.name, sha256=font.sha, bytes=FONT.stat().st_size,
            seed=12627, prefix_checks=prefix, guest_checks=len(samples),
            examples=[*samples[:12],*samples[-4:]], rejects=rejects,
            trace_input="@xS|LW!...........", cli=trace(FONT,"@xS|LW!...........")))
        print("exp8:", prefix, "full-prefix checks,", len(samples), "guest checks,", font.sha)


if __name__ == "__main__":
    main()
