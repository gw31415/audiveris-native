#!/usr/bin/env python3
"""Draft transcription of a score with LEGATO 2 (arXiv 2607.05769), system by system.

    python legato_draft.py --repo ~/legato [--out work/legato] page-1.png page-2.png ...
    python legato_draft.py --repo ~/legato score.pdf

Run it with the Python of the LEGATO checkout's virtualenv (see references/legato.md).
Each page is segmented into systems on its own (the official CLI stacks the pages of a
PDF into one tall image, and the detector then misses systems), then all systems are
transcribed as one stream, so that each system is read with the ABC of the earlier ones
as context. Writes to --out:

  systems/NNN.png   each system, in reading order (the images to proofread against)
  systems/NNN.abc   the draft ABC of that system
  systems.json      [{index, page, image, abc}] the same, in one file
  draft.abc         the merged ABC of the whole piece (LEGATO's native output)
  draft.musicxml    the same converted with the checkout's utils/abc2xml.py
                    (absent if the conversion fails; see abc2xml.log)
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time


def render_pdf(pdf, out_dir, dpi):
    """Render every page of a PDF to out_dir/pageNN.png; return the paths."""
    try:
        import fitz  # PyMuPDF
    except ImportError:
        fitz = None
    paths = []
    if fitz is not None:
        for i, page in enumerate(fitz.open(pdf), 1):
            path = os.path.join(out_dir, f"page{i:02d}.png")
            page.get_pixmap(dpi=dpi).save(path)
            paths.append(path)
        return paths
    if not shutil.which("pdftoppm"):
        sys.exit("rendering a PDF needs PyMuPDF (pip install pymupdf) or pdftoppm (poppler-utils)")
    subprocess.run(["pdftoppm", "-r", str(dpi), "-png", pdf, os.path.join(out_dir, "page")], check=True)
    found = [f for f in os.listdir(out_dir) if re.fullmatch(r"page-\d+\.png", f)]
    return [os.path.join(out_dir, f) for f in sorted(found, key=lambda f: int(re.findall(r"\d+", f)[0]))]


def musicxml_systems(path):
    """Number of systems in the first part of a MusicXML file (from <print new-system>)."""
    import xml.etree.ElementTree as ET
    part = ET.parse(path).getroot().find("part")
    if part is None:
        return 0
    return 1 + sum(1 for m in part.findall("measure")[1:] if m.find("print[@new-system='yes']") is not None)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("pages", nargs="+", help="page images in order, or one PDF")
    ap.add_argument("--repo", default=os.environ.get("LEGATO_REPO"),
                    help="the LEGATO code checkout (default: $LEGATO_REPO)")
    ap.add_argument("--model", default=os.environ.get("LEGATO_MODEL", "guang-yang/legato-2"),
                    help="weights: a local directory or a Hugging Face id (default: guang-yang/legato-2)")
    ap.add_argument("--out", default="work/legato", help="output directory (default: work/legato)")
    ap.add_argument("--dpi", type=int, default=300, help="resolution for rendering a PDF")
    ap.add_argument("--beam", type=int, default=1, help="beam size (1 = greedy, the fastest)")
    ap.add_argument("--device", default="cpu", help="cpu (also on Apple silicon) or cuda")
    a = ap.parse_args()
    if not a.repo or not os.path.isdir(os.path.join(a.repo, "legato")):
        sys.exit("give --repo (or LEGATO_REPO): the directory of the LEGATO checkout")
    sys.path.insert(0, os.path.abspath(a.repo))
    from legato.pipeline import Legato2

    sys_dir = os.path.join(a.out, "systems")
    os.makedirs(sys_dir, exist_ok=True)
    pages = []
    for p in a.pages:
        pages += render_pdf(p, a.out, a.dpi) if p.lower().endswith(".pdf") else [p]

    t = time.time()
    omr = Legato2.from_pretrained(a.model, device=a.device)
    print(f"model loaded in {time.time() - t:.0f}s", flush=True)

    segs = []
    with tempfile.TemporaryDirectory() as tmp:
        for n, page in enumerate(pages, 1):
            found = omr.segment(page, os.path.join(tmp, f"p{n}"))
            for path in found:
                dst = os.path.join(sys_dir, f"{len(segs) + 1:03d}.png")
                shutil.copy(path, dst)
                segs.append({"index": len(segs) + 1, "page": n, "image": dst})
            print(f"page {n} ({page}): {len(found)} systems", flush=True)
    if not segs:
        sys.exit("no systems detected")

    t = time.time()
    per_system, merged = omr.transcribe([s["image"] for s in segs], beam_size=a.beam)
    print(f"transcribed {len(segs)} systems in {time.time() - t:.0f}s", flush=True)
    for s, abc in zip(segs, per_system):
        s["abc"] = abc
        with open(os.path.splitext(s["image"])[0] + ".abc", "w", encoding="utf-8") as f:
            f.write(abc)
        s["image"] = os.path.relpath(s["image"], a.out)
    with open(os.path.join(a.out, "systems.json"), "w", encoding="utf-8") as f:
        json.dump(segs, f, ensure_ascii=False, indent=1)
    abc_path = os.path.join(a.out, "draft.abc")
    with open(abc_path, "w", encoding="utf-8") as f:
        f.write(merged)

    r = subprocess.run([sys.executable, os.path.join(a.repo, "utils", "abc2xml.py"), abc_path, "-o", a.out],
                       capture_output=True, text=True)
    with open(os.path.join(a.out, "abc2xml.log"), "w", encoding="utf-8") as f:
        f.write(r.stdout + r.stderr)
    xml = os.path.join(a.out, "draft.xml")
    if not os.path.exists(xml):
        print("abc2xml failed (see abc2xml.log); proofread from draft.abc / systems/NNN.abc", file=sys.stderr)
        return 1
    out = os.path.join(a.out, "draft.musicxml")
    os.replace(xml, out)
    got = musicxml_systems(out)
    print(f"wrote {out}: {got} systems")
    if got != len(segs):
        # merging malformed per-system ABC can drop the systems after the faulty one
        print(f"WARNING: {len(segs)} systems were transcribed but draft.musicxml has {got}; "
              "compare draft.abc with systems/NNN.abc and fix the ABC of the system where it stops",
              file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
