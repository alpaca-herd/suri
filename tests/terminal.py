"""Type into a terminal page in both browsers and compare the screen, read from pixels, with
the independent reference machine. Page scripting is disabled and the network is off."""
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "experiments")]
import screen  # noqa: E402
from engine import digest, save_json  # noqa: E402


def drive(name, page, keys, timeout):
    """[driver row], one per entry of keys. None means the page as shipped."""
    env = dict(os.environ)
    env.setdefault("PLAYWRIGHT_BROWSERS_PATH", str(ROOT / ".cache/pw"))
    lines = "".join(json.dumps(dict(id=i, keys=k)) + "\n" for i, k in enumerate(keys))
    run = subprocess.run(["node", "tests/terminal.mjs", name, str(page)], input=lines, cwd=ROOT, env=env,
                         capture_output=True, text=True, timeout=timeout)
    if run.returncode:
        raise RuntimeError(f"{name}: {run.stderr[-800:]}")
    version, *rows = map(json.loads, run.stdout.splitlines())
    assert len(rows) == len(keys)
    return version["version"], rows


def check(page, shipped, typed, expect, rows, timeout=150):
    """expect(keys) -> the screen of the reference machine."""
    keys = [None, *typed]
    out = {}
    with ThreadPoolExecutor(2) as pool:
        jobs = {n: pool.submit(drive, n, page, keys, timeout) for n in ("chrome", "firefox")}
        for name, job in jobs.items():
            version, got = job.result()
            checks = []
            for k, row in zip(keys, got):
                text = shipped if k is None else k.replace("\n", "")   # Enter must be harmless
                assert row["typed"].replace("\u00a0", " ") == text and row["fonts"] == ["loaded"] and not row["requests"], (name, row)
                seen, want = screen.read(row["shot"], row["size"], rows), expect(text)
                if seen != want:
                    raise AssertionError(f"{name} {text!r}, see {row['shot']}\n{seen}\n--- expected\n{want}")
                checks.append(dict(keys=shipped if k is None else k, typed_by_keyboard=k is not None, screen=seen, seconds=row["seconds"],
                                   image_sha256=sha256(Path(row["shot"]).read_bytes()).hexdigest()))
            out[name] = dict(version=version, checks=checks)
            print(name, version, len(checks), "screens equal;", [c["seconds"] for c in checks], "s", flush=True)
    return dict(page=page.name, page_sha256=digest(page), page_scripting=False, network=False, browsers=out)


def cpm():
    import cpm as guest
    from cpm_web import SHIPPED, ROWS, WIDTH
    from exp15_cpm import expected_screen

    def expect(keys):
        cpu = guest.machine(keys.replace("!", "\r").encode(), columns=WIDTH)
        assert guest.run(cpu) == "waiting for a key"
        return expected_screen(cpu.ports.screen)
    return check(ROOT / "web/cpm.html", SHIPPED, ["DIR!", "USER 1!dir!nosuch!", "TYPE HOW.TXT!", "", "DIR   HO\nW.*!"], expect, ROWS)


def shell():
    from arm_guest import Reference
    from exp16_shell import expected_screen, guest
    from shell_survey import ready
    from shell_web import SHIPPED, ROWS, WIDTH

    def expect(keys):
        ref = Reference(guest(keys), ready(WIDTH))
        assert ref.run() == "waiting for a key"
        return expected_screen(ref.screen)
    return check(ROOT / "web/alpine-shell.html", SHIPPED,
                 ["echo typed here`", "f() { echo got $1; }`f 5`", "nosuch`echo $?`", "", "for i in 1 2 3; do echo $((i*i)); done`",
                  "echo The quick brown fox jumps over the lazy dog and does not stop at the edge`", "umask 022; umask; ulimit -n`", "printf '%5.2s|%-5d|%05x|%o|%c|%%\\n' abc 42 255 8 z`"], expect, ROWS)


def linux():
    from exp18_linux import FIRST, expected_screen, guest
    from linux_guest import Machine, ready
    from linux_web import SHIPPED, ROWS, WIDTH

    def expect(keys):
        ref = Machine(guest(keys), ready(WIDTH))
        why, text = ref.run(), bytes(ref.screen)
        assert why in ("waiting for a key", "halted")
        return expected_screen(text[text.index(FIRST):], why == "waiting for a key")
    return check(ROOT / "web/linux.html", SHIPPED,
                 ["echo typed here`", "echo hi >/tmp/a; read x </tmp/a; echo $x`", "read x </etc/alpine-release; echo $x`", "", "cd /etc; echo *`",
                  "echo The quick brown fox jumps over the lazy dog and does not stop at the edge`", "nosuch`echo $?`", "exit`"], expect, ROWS, timeout=300)


GUESTS = {"linux": linux, "shell": shell, "cpm": cpm}                   # the slowest first


def run(name):
    save_json(ROOT / f"results/terminal_{name}.json", GUESTS[name]())


if __name__ == "__main__":
    with ProcessPoolExecutor(2) as pool:                                # two pages at a time, each in both browsers
        list(pool.map(run, sys.argv[1:] or GUESTS))
