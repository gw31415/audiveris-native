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
  draft.repaired.abc  only when draft.abc had to be repaired before it would convert
                    (text lines in the header, an unbalanced %%score line or one naming
                    undefined voices); draft.abc itself is left as LEGATO wrote it
  abc2xml.log       the converter's messages, and the parse error when it failed

To convert an ABC again after fixing it by hand (no model needed):

    python legato_draft.py --repo ~/legato --from-abc work/legato/draft.abc [--out work/legato]

Exits non-zero when no draft.musicxml could be made.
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
    ap.add_argument("pages", nargs="*", help="page images in order, or one PDF")
    ap.add_argument("--repo", default=os.environ.get("LEGATO_REPO"),
                    help="the LEGATO code checkout (default: $LEGATO_REPO)")
    ap.add_argument("--model", default=os.environ.get("LEGATO_MODEL", "guang-yang/legato-2"),
                    help="weights: a local directory or a Hugging Face id (default: guang-yang/legato-2)")
    ap.add_argument("--out", default="work/legato", help="output directory (default: work/legato)")
    ap.add_argument("--dpi", type=int, default=300, help="resolution for rendering a PDF")
    ap.add_argument("--beam", type=int, default=1, help="beam size (1 = greedy, the fastest)")
    ap.add_argument("--device", default="cpu", help="cpu (also on Apple silicon) or cuda")
    ap.add_argument("--from-abc", metavar="ABC", help="only convert this ABC (e.g. a hand-fixed draft.abc) "
                    "to --out/draft.musicxml; no model is loaded and no page is given")
    a = ap.parse_args()
    if not a.repo or not os.path.isdir(os.path.join(a.repo, "legato")):
        sys.exit("give --repo (or LEGATO_REPO): the directory of the LEGATO checkout")
    if a.from_abc:
        if a.pages:
            sys.exit("--from-abc takes no page images")
        os.makedirs(a.out, exist_ok=True)
        return convert(a.repo, a.from_abc, a.out)
    if not a.pages:
        sys.exit("give the page images (or one PDF)")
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
    return convert(a.repo, abc_path, a.out, len(segs))


# ---------------------------------------------------------------- ABC -> MusicXML

FIELD_RE = re.compile(r"^(?:[A-Za-z+]:|%|\[[A-Za-z]:)")


def clean_header(text):
    """Comment out the lines of the tune header (up to the first K:) that are
    neither fields nor comments, e.g. a part name LEGATO wrote as ":Violine I",
    which abc2xml would otherwise read as music. Returns (text, [removed lines])."""
    lines = text.split("\n")
    removed = []
    for i, line in enumerate(lines):
        if line.startswith("K:"):
            break
        if line.strip() and not FIELD_RE.match(line):
            removed.append(line)
            lines[i] = "% removed by legato_draft (not an ABC field): " + line
    return "\n".join(lines), removed


def repair_score_line(text):
    """Rewrite the %%score (or %%staves) line so that its brackets balance and it
    names only voices that have a V: line. Returns (text, old line, new line) or
    (text, None, None) when there is nothing to change."""
    m = re.search(r"^%%(score|staves)\b(.*)$", text, re.M)
    if not m:
        return text, None, None
    defined = set(re.findall(r"^V:\s*(\w+)", text, re.M))
    tokens = re.findall(r"\{\*|[()\[\]{}|]|\w+", m.group(2))
    # what may contain what in abc2xml's grammar: [ ] holds anything, { } holds
    # voices, ( ) groups and |, ( ) holds voices and |
    level = {"[": 3, "{": 2, "{*": 2, "(": 1}
    close = {"[": "]", "{": "}", "{*": "}", "(": ")"}
    out, stack = [], []
    for tok in tokens:
        if tok in level:
            while stack and (level[stack[-1]] < level[tok] or stack[-1] == tok == "("):
                out.append(close[stack.pop()])
            out.append(tok)
            stack.append(tok)
        elif tok in (")", "}", "]"):
            if any(close[s] == tok for s in stack):
                while stack and close[stack[-1]] != tok:
                    out.append(close[stack.pop()])
                out.append(close[stack.pop()])
            # a closing bracket with no opening one is dropped
        elif tok == "|":
            out.append(tok)
        elif tok in defined:
            out.append(tok)
    while stack:
        out.append(close[stack.pop()])
    # drop groups left empty (or holding only |) and | next to a bracket
    s = " ".join(out)
    while True:
        new = re.sub(r"(\{\*|[({\[])(?:\s*\|)*\s*(?:\|\s*)*[)}\]]", "", s)
        new = re.sub(r"([({\[])\s*\|", r"\1", new)
        new = re.sub(r"\|\s*([)}\]])", r"\1", new)
        new = re.sub(r"\s+", " ", new).strip()
        if new == s:
            break
        s = new
    old_line = m.group(0)
    # nothing left: drop the line (abc2xml then puts every voice on its own staff)
    new_line = f"%%{m.group(1)} {s}" if s else "% removed by legato_draft (no defined voices): " + old_line
    if new_line.split() == old_line.split():
        return text, None, None
    return text[:m.start()] + new_line + text[m.end():], old_line, new_line


def parse_error(repo, abc_text):
    """The parse error abc2xml hit (its getXmlDocs swallows it), or None."""
    import warnings
    sys.path.insert(0, os.path.join(os.path.abspath(repo), "utils"))
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            import abc2xml
            from pyparsing import ParseException
            fragments = re.split(r"^\s*X:", abc_text, flags=re.M)
            tune = "X:" + fragments[1] if len(fragments) > 1 else abc_text
            try:
                abc2xml.mxm.parse(tune, False, False, False)
            except ParseException as e:
                msg = e.msg if len(e.msg) < 120 else e.msg[:120] + "..."
                return f"{msg} at line {e.lineno}, column {e.col}: {e.line.strip()}"
            except Exception as e:  # noqa: BLE001 - report whatever stopped it
                return f"{type(e).__name__}: {e}"
    except ImportError as e:
        return f"(could not load abc2xml to find the error: {e})"
    finally:
        sys.path.pop(0)
    return None


def run_abc2xml(repo, abc_path, out_dir, log):
    """Convert abc_path; return the path of the MusicXML written, or None."""
    env = dict(os.environ, PYTHONWARNINGS="ignore")
    r = subprocess.run([sys.executable, os.path.join(repo, "utils", "abc2xml.py"), abc_path, "-o", out_dir],
                       capture_output=True, text=True, env=env)
    log.write(f"$ abc2xml {abc_path}\n{r.stdout}{r.stderr}")
    xml = os.path.join(out_dir, os.path.splitext(os.path.basename(abc_path))[0] + ".xml")
    return xml if r.returncode == 0 and os.path.exists(xml) else None


def convert(repo, abc_path, out_dir, n_systems=None):
    """draft.abc -> out_dir/draft.musicxml, repairing the ABC once if needed.
    Returns the exit status (0 = draft.musicxml written)."""
    with open(abc_path, encoding="utf-8") as f:
        original = f.read()
    repaired_path = os.path.splitext(abc_path)[0] + ".repaired.abc"
    out = os.path.join(out_dir, "draft.musicxml")
    if os.path.exists(out):
        os.remove(out)
    notes = []
    text, removed = clean_header(original)
    for line in removed:
        notes.append(f"header line {line!r} is not ABC (abc2xml would read it as notes): commented out")
    with open(os.path.join(out_dir, "abc2xml.log"), "w", encoding="utf-8") as log:
        for attempt in (1, 2):
            src = abc_path
            if text != original:
                with open(repaired_path, "w", encoding="utf-8") as f:
                    f.write(text)
                src = repaired_path
            for n in notes:
                print(f"repair: {n}", file=sys.stderr)
                log.write(f"repair: {n}\n")
            notes = []
            xml = run_abc2xml(repo, src, out_dir, log)
            if xml:
                os.replace(xml, out)
                break
            err = parse_error(repo, text) or "abc2xml wrote nothing and reported no parse error"
            msg = f"abc2xml failed on {src}: {err}"
            print(msg, file=sys.stderr)
            log.write(msg + "\n")
            if attempt == 2:
                break
            text, old, new = repair_score_line(text)
            if old is None:
                break
            notes.append(f"{old!r} -> {new!r} (brackets balanced, undefined voices dropped); retrying")
    if not os.path.exists(out):
        print(f"ERROR: no draft.musicxml. Fix the ABC at the error above (in a copy of {abc_path}), then run "
              f"legato_draft.py --repo {repo} --from-abc <that file> --out {out_dir}; meanwhile proofread from "
              "draft.abc and systems/NNN.abc", file=sys.stderr)
        return 2
    if src != abc_path:
        print(f"converted the repaired copy {src}; {abc_path} is unchanged", file=sys.stderr)
    got = musicxml_systems(out)
    print(f"wrote {out}: {got} systems")
    if n_systems and got != n_systems:
        # merging malformed per-system ABC can drop the systems after the faulty one
        print(f"WARNING: {n_systems} systems were transcribed but draft.musicxml has {got}; "
              "compare draft.abc with systems/NNN.abc and fix the ABC of the system where it stops",
              file=sys.stderr)
    return 0

if __name__ == "__main__":
    sys.exit(main())
