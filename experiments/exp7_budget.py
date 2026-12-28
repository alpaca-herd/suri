"""Check a lookup budget prediction against a separate, read-only observer."""
import subprocess
import paths  # noqa: F401
from engine import Engine, SMALL, RESULTS, ROOT, save_json, version


def measured(engine, inputs):
    proc = subprocess.run([ROOT / ".cache/observe", engine.path], text=True,
                          input="".join(text + "\n" for text in inputs), timeout=25,
                          capture_output=True, check=True)
    lines = iter(proc.stdout.splitlines())
    for text in inputs:
        begin = None
        cost = 0
        for line in lines:
            key, *nums = line.split()
            if key == "start":
                current, length, max_len = map(int, nums)
                if begin is None:
                    begin = current
                    assert length == len(text)
                    assert begin == min(0x3fffffff, max(524288, length*65536))
                    assert max_len == max(65536, 512*length)
            elif key == "end":
                cost += current - int(nums[0])
            elif key == "done":
                assert nums[0] == "1"
                expected = engine.shape(text).require()
                assert expected == tuple(engine.order[int(g)] for g in nums[1:])
                yield {"input_length": len(text), "start": begin, "cost": cost,
                       "max_length": max_len, "output_length": len(expected)}
                break
            else:
                raise AssertionError(line)
        else:
            raise ValueError("Incomplete shape")
    assert next(lines, None) is None


def main():
    samples = list(range(130)) + [256, 512, 1024, 2048]
    with Engine(SMALL / "exp3_selfloop.otf") as font:
        data = list(measured(font, ["Q" + "."*(2*n) for n in samples]))
        for n, row in zip(samples, data, strict=True):
            # n successful legs and one failed burn. The latter skips n marks.
            prediction = 4 + n*(n+8) + (1+2*n)//16 + sum(j//32 for j in range(n+1))
            assert row["cost"] == prediction, (n, row, prediction)
            row["n"] = n
        save_json(RESULTS / "exp7_budget.json", dict(
            instrument="tests/observe.cc + unmodified 15.2.0 harfbuzz.cc, lookup boundaries only",
            stock_library=version, sha256=font.sha, input="Q + 2n dots", cases=len(samples),
            stock_output_cross_check=True, prediction="4+n*(n+8)+floor((1+2n)/16)+sum(floor(j/32),j=0..n)",
            examples=[r for r in data if r["n"] in {0,1,2,8,31,32,33,64,100,128,256,512,1024,2048}]))
        print("exp7:", len(data), "exact matches;", data[-1])


if __name__ == "__main__":
    main()
