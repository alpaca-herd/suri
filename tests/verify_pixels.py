"""Read the 5x7 output from actual browser screenshots, independent of the DOM text."""
from pathlib import Path
import hashlib
import json
import sys

from PIL import Image

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"src"))
from pixels import COLUMNS


def read(path, width, size):
    im = Image.open(path).convert("RGB")
    # Only the central two thirds vertically and inner 24 px horizontally carry text.
    def lit(x,y):
        r,g,b = im.getpixel((int(x),int(y)))
        return g > 143 and g-r > 49 and g>b

    points = [(x,y) for y in range(2,im.height-2) for x in range(23,im.width-23) if lit(x,y)]
    if not points:
        raise ValueError(f"Blank or fallback glyph output: {path}")
    top = min(y for _,y in points)
    scale = size / 1024
    dictionary = {v:k for k,v in COLUMNS.items()}
    best = None
    for dx in (0,-1,1,-2,2):
        for dy in (0,-1,1):
            letters = []
            for i in range(width):
                x0 = (im.width-width*640*scale)/2 + i*640*scale + dx
                cols = []
                for col in range(5):
                    x = x0 + (64+96*col+45)*scale
                    bits = sum(1<<(6-row) for row in range(7)
                               if lit(x,top + (row*96+45)*scale + dy))
                    cols.append(bits)
                letters.append(dictionary.get(bytes(cols).hex(), "�"))
            candidate = "".join(letters)
            if best is None or candidate.count("�") < best.count("�"):
                best = candidate
    return best


if __name__ == "__main__":
    rows = json.loads(sys.stdin.read())
    for row in rows:
        path = Path(row["path"])
        got = read(path,len(row["expected"]),row["size"])
        if got != row["expected"]:
            raise ValueError(f"{path.name}: observed {got!r}, expected {row['expected']!r}")
        row["observed"] = got
        row["image_sha256"] = hashlib.sha256(path.read_bytes()).hexdigest()
        del row["path"], row["expected"]
    print(json.dumps(rows))
