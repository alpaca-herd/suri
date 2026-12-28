"""Read-only, public HarfBuzz API harness. No callbacks or work limit changes."""
from ctypes import (CDLL, POINTER, Structure, byref, c_char_p, c_int, c_int32,
                    c_uint, c_uint32, c_void_p)
from ctypes.util import find_library
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import subprocess

from fontTools.ttLib import TTFont

ROOT = Path(__file__).resolve().parents[1]
FONTS = ROOT / "fonts"
SMALL = FONTS / "experiments"          # fonts that only an experiment needs
RESULTS = ROOT / "results"


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def save_json(path, data):
    Path(path).write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


class Info(Structure):
    _fields_ = [(x, c_uint32) for x in ("codepoint", "mask", "cluster", "var1", "var2")]


class Position(Structure):
    _fields_ = [(x, c_int32) for x in ("advance", "y_advance", "offset", "y_offset", "var")]


class Feature(Structure):
    _fields_ = [(x, c_uint32) for x in ("tag", "value", "start", "end")]


lib = CDLL(find_library("harfbuzz") or "libharfbuzz.so.0")


def bind(name, result, *args):
    func = getattr(lib, "hb_" + name)
    func.argtypes, func.restype = list(args), result
    return func


ptr = c_void_p
version = bind("version_string", c_char_p)().decode()
blob_new = bind("blob_create_from_file_or_fail", ptr, c_char_p)
blob_free = bind("blob_destroy", None, ptr)
face_new = bind("face_create", ptr, ptr, c_uint)
face_free = bind("face_destroy", None, ptr)
font_new = bind("font_create", ptr, ptr)
font_free = bind("font_destroy", None, ptr)
font_ot = bind("ot_font_set_funcs", None, ptr)
buffer_new = bind("buffer_create", ptr)
buffer_free = bind("buffer_destroy", None, ptr)
add_utf8 = bind("buffer_add_utf8", None, ptr, c_char_p, c_int, c_uint, c_int)
guess = bind("buffer_guess_segment_properties", None, ptr)
success = bind("buffer_allocation_successful", c_int, ptr)
shape_full = bind("shape_full", c_int, ptr, ptr, POINTER(Feature), c_uint, POINTER(c_char_p))
infos = bind("buffer_get_glyph_infos", POINTER(Info), ptr, POINTER(c_uint))
positions = bind("buffer_get_glyph_positions", POINTER(Position), ptr, POINTER(c_uint))
shapers = (c_char_p * 2)(b"ot", None)


@dataclass(frozen=True)
class Result:
    shape_return: bool
    buffer_ok: bool
    names: tuple[str, ...]
    advance: int | None

    @property
    def ok(self):
        return self.shape_return and self.buffer_ok

    def require(self):
        if not self.ok or ".notdef" in self.names:
            raise RuntimeError(f"Rejected shape {self.shape_return=} {self.buffer_ok=} {self.names[:10]}")
        return self.names


class Engine:
    """One immutable font. Every invocation creates a fresh, independent buffer."""
    def __init__(self, path):
        self.path = Path(path)
        self.sha = digest(path)
        with TTFont(path) as tt:
            self.order = tuple(tt.getGlyphOrder())
            self.upem = tt["head"].unitsPerEm
        blob = blob_new(bytes(self.path))
        if not blob:
            raise OSError(path)
        face = face_new(blob, 0)
        self.font = font_new(face)
        font_ot(self.font)
        face_free(face)
        blob_free(blob)

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def close(self):
        if self.font:
            font_free(self.font)
            self.font = None

    def shape(self, text, calt=True):
        if not self.font:
            raise ValueError("Closed font")
        buf = buffer_new()
        try:
            raw = text.encode("utf-8")
            add_utf8(buf, raw, len(raw), 0, len(raw))
            guess(buf)
            feature = Feature(int.from_bytes(b"calt", "big"), int(calt), 0, 0xffffffff)
            ret = bool(shape_full(self.font, buf, byref(feature), 1, shapers))
            ok = bool(success(buf))
            n = c_uint()
            info = infos(buf, byref(n))
            # Failed buffers are recorded only as diagnostics, never interpreted as output.
            names = tuple(self.order[info[i].codepoint] if info[i].codepoint < len(self.order)
                          else ".invalid" for i in range(n.value))
            width = None
            if ret and ok:
                pos = positions(buf, byref(n))
                width = sum(pos[i].advance for i in range(n.value))
                ok = bool(success(buf))
            return Result(ret, ok, names, width)
        finally:
            buffer_free(buf)


def trace(font, text):
    """A second run just for the CLI trace, never used to drive the machine."""
    proc = subprocess.run(["hb-shape", "--trace", "--shapers=ot", "--features=calt=1",
                           "--no-positions", "--no-clusters", str(font), text],
                          timeout=8, capture_output=True, text=True, check=True)
    return (proc.stdout + proc.stderr).strip().splitlines()
