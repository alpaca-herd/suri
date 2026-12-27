"""Extract the next original Linux code slices, initial data and real DTB headers."""
import argparse
import gzip
import hashlib
import json

from alpine import archive, require_digest, IMAGE
from engine import ROOT, digest, save_json

FIXTURE = ROOT / "data/alpine-fdt.json"
# Relative to Image._start, with exclusive end. Stop after returning from ro_probe_.
RANGES = [
    ("setup_vm", 0xc079f8, 0xc07a42), ("set_satp_mode", 0xc075d4, 0xc075f2),
    ("__pi_set_satp_mode_from_cmdline", 0xe335dc, 0xe335ea),
    ("__pi_get_early_cmdline", 0xe33568, 0xe33580),
    ("__pi_fdt_path_offset", 0xe35bcc, 0xe35bf4), ("__pi_strlen", 0xaa0c08, 0xaa0c20),
    ("__pi_fdt_path_offset_namelen", 0xe35b0a, 0xe35b2a),
    ("__pi_fdt_ro_probe_", 0xe34ba4, 0xe34c2c), ("__pi_fdt32_ld", 0xe34b70, 0xe34ba4),
]
DATA = [("kernel_map",0x130fc68,56), ("chosen",0xe33e48,8)]
BOARDS = ["starfive/jh7110-starfive-visionfive-2-v1.3b", "spacemit/k1-milkv-jupiter",
          "starfive/jh7100-beaglev-starlight"]


def extract():
    devices = {}
    with archive("uboot") as boot:
        image = gzip.decompress(boot.extractfile("./boot/vmlinuz-lts").read())
        symbols = boot.extractfile("./boot/System.map-7.3.9-0-lts").read().decode()
        for name in BOARDS:
            path = "./boot/dtbs-lts/" + name + ".dtb"
            dtb = boot.extractfile(path).read()
            assert dtb[:4] == bytes.fromhex("d00dfeed")
            assert int.from_bytes(dtb[4:8],"big") == len(dtb)
            devices[name] = dict(path=path,sha256=hashlib.sha256(dtb).hexdigest(),
                                 bytes=len(dtb), header=dtb[:40].hex())
    require_digest(hashlib.sha256(image).hexdigest(), IMAGE)
    mapping = {(row.split()[2],int(row.split()[0],16)) for row in symbols.splitlines()
               if len(row.split())==3}
    base, = (n for key,n in mapping if key=="_start")
    for name,at,_ in [*RANGES,DATA[0]]:
        assert (name,base+at) in mapping
    assert image[0xe33e48:0xe33e50] == b"/chosen\0"
    return dict(image_sha256=IMAGE, devices=devices,
                code=[dict(name=name,offset=a,bytes=image[a:b].hex()) for name,a,b in RANGES],
                data=[dict(name=name,offset=a,bytes=image[a:a+n].hex()) for name,a,n in DATA])


def fixture():
    return json.loads(FIXTURE.read_text())


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--write",action="store_true")
    args = parser.parse_args()
    actual = extract()
    if args.write:
        save_json(FIXTURE,actual)
    if actual!=fixture():
        raise SystemExit("Extracted bytes do not match")
    print("Verified Linux code and device headers",digest(FIXTURE))
