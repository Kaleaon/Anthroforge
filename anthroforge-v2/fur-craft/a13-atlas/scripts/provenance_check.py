import hashlib
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
FUR_PROTO = ROOT / "fur-prototype"
_QA_DIR = ROOT / "qa-gauntlet"
if str(_QA_DIR) not in sys.path:
    sys.path.insert(0, str(_QA_DIR))
from validate_glb import parse_glb, read_buffer_view  # noqa: E402

for lod in ("lod0", "lod1", "lod2"):
    p = FUR_PROTO / f"fur_cards_{lod}.glb"
    g, binbuf = parse_glb(p)
    print(lod, "materials:", [(m.get("name"), m.get("alphaMode"), m.get("doubleSided")) for m in g.get("materials", [])])
    for i, im in enumerate(g.get("images", [])):
        raw = read_buffer_view(g, binbuf, im["bufferView"])
        print(f"   image{i} {im.get('name')}: {len(raw)} B sha {hashlib.sha256(raw).hexdigest()[:12]}")
