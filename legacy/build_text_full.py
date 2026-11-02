"""Dump the ENTIRE text table from webroot/design to text_full.json.

The runtime text_subset in design_data.json only carries a handful of ids;
this full dump is a lookup fallback for design.text() so quest/step names
can always be resolved during debugging.

Usage: uv run --with UnityPy python servers/build_text_full.py
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import UnityPy

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DESIGN = os.path.join(ROOT, "webroot", "design")
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "text_full.json")


def main():
    out = {}
    found_files = 0
    for r, _, fs in os.walk(DESIGN):
        for f in sorted(fs):
            p = os.path.join(r, f)
            try:
                env = UnityPy.load(p)
            except Exception:
                continue
            for o in env.objects:
                if o.type.name != "MonoBehaviour":
                    continue
                try:
                    d = o.read_typetree()
                except Exception:
                    continue
                if (d.get("m_Name") or "").lower() != "text":
                    continue
                rows = d.get("_rows") or []
                n0 = len(out)
                for row in rows:
                    tid = row.get("_id")
                    txt = row.get("_text")
                    if tid is not None and txt:
                        out.setdefault(str(tid), txt)
                found_files += 1
                print("merged %d texts from %s (total %d)" % (len(out) - n0, f, len(out)))
    with open(OUT, "w", encoding="utf-8") as fp:
        json.dump(out, fp, ensure_ascii=False, separators=(",", ":"))
    print("TOTAL %d texts from %d table files -> %.2f MB"
          % (len(out), found_files, os.path.getsize(OUT) / 1048576.0))


if __name__ == "__main__":
    main()
