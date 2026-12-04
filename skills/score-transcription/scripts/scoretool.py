#!/usr/bin/env python3
"""Helpers for proofreading an OMR draft (LEGATO 2 or audiveris-native MusicXML) against the score image.

Standard library only (cropping uses Pillow when present, else ImageMagick).

  scoretool.py pages    SCORE.pdf OUT.png [--dpi 30] [--cols 8]
  scoretool.py summary  SCORE.musicxml [--part P1] [--measures 3-8] [--system N]
  scoretool.py systems  SCORE.musicxml [--part P1] [--printed 0,5,10,...] [--last N]
  scoretool.py check    SCORE.musicxml
  scoretool.py diff     A.musicxml B.musicxml [--brief]
  scoretool.py crops    DEBUG_DIR OUT_DIR IMAGE... [--split N] [--pad K]
  scoretool.py zoom     SYSTEMS_DIR OUT_DIR [--split N] [--score DRAFT.musicxml] [--grid treble]
  scoretool.py extract  SCORE.musicxml --measures 3-4 [--part P1]
  scoretool.py replace  SCORE.musicxml --part P1 --measure 3 FRAGMENT.xml [-o OUT]
  scoretool.py insert   SCORE.musicxml --part P1 --after 3 FRAGMENT.xml [-o OUT]
  scoretool.py delete   SCORE.musicxml --part P1 --measure 3 [-o OUT]
  scoretool.py delete-part SCORE.musicxml --part P6 [--part P7] [--staff N] [-o OUT]
  scoretool.py time     SCORE.musicxml --measures 111-end --time 6/8 [--part P1] [-o OUT]
  scoretool.py graft    SCORE.musicxml --part P3 --measure 37 [--staff 1] OTHER.musicxml
                        --from-part P4 --from-measure 81 [--from-staff N] [--with-notations] [-o OUT]
  scoretool.py split    SCORE.musicxml --measure 3 --at 2 [--part P1] [-o OUT]
  scoretool.py merge    SCORE.musicxml --measure 3 [--part P1] [-o OUT]
  scoretool.py renumber SCORE.musicxml [-o OUT]

Run "scoretool.py COMMAND -h" for details.
"""

import argparse
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import textwrap
import xml.etree.ElementTree as ET
from fractions import Fraction

# ---------------------------------------------------------------- reading

TYPE_ABBR = {
    "maxima": "max", "long": "long", "breve": "brv", "whole": "w", "half": "h",
    "quarter": "q", "eighth": "8", "16th": "16", "32nd": "32", "64th": "64",
    "128th": "128", "256th": "256",
}
ALTER = {-2: "bb", -1: "b", 0: "", 1: "#", 2: "x"}
ACC = {
    "sharp": "#", "flat": "b", "natural": "n", "double-sharp": "x",
    "flat-flat": "bb", "sharp-sharp": "x", "natural-sharp": "n#", "natural-flat": "nb",
}
ARTIC = {
    "staccato": "stacc", "staccatissimo": "staccmo", "accent": "acc",
    "strong-accent": "marc", "tenuto": "ten", "detached-legato": "port",
    "spiccato": "spicc", "breath-mark": "breath", "caesura": "caes",
}


def parse_range(text):
    """'3-8' -> (3, 8), '5' -> (5, 5), None -> None."""
    if not text:
        return None
    a, _, b = text.partition("-")
    return int(a), int(b or a)


def measure_no(m):
    try:
        return int(re.match(r"-?\d+", m.get("number", "")).group())
    except (AttributeError, ValueError):
        return None


def in_range(m, rng):
    if rng is None:
        return True
    n = measure_no(m)
    return n is not None and rng[0] <= n <= rng[1]


def load(path):
    try:
        return ET.parse(path).getroot()
    except ET.ParseError as e:
        sys.exit(f"{path}: not well-formed XML: {e}")


def part_names(root):
    names = {}
    for sp in root.iter("score-part"):
        names[sp.get("id")] = (sp.findtext("part-name") or "").strip()
    return names


def note_token(n):
    if n.find("rest") is not None:
        r = n.find("rest")
        tok = "R" + ("(measure)" if r.get("measure") == "yes" else "")
        ds, do = r.findtext("display-step"), r.findtext("display-octave")
        if ds:
            tok += f"@{ds}{do}"
    elif n.find("unpitched") is not None:
        tok = "X"
    else:
        p = n.find("pitch")
        alter = int(round(float(p.findtext("alter") or 0)))
        tok = f"{p.findtext('step')}{ALTER.get(alter, '?')}{p.findtext('octave')}"
    acc = n.findtext("accidental")
    if acc:
        tok += "!" + ACC.get(acc, acc)
    if any(t.get("type") == "start" for t in n.findall("tie")):
        tok += "~"
    return tok


def note_suffix(n):
    t = n.findtext("type")
    s = TYPE_ABBR.get(t, t or "?")
    s += "." * len(n.findall("dot"))
    tm = n.find("time-modification")
    if tm is not None:
        s += f"[{tm.findtext('actual-notes')}:{tm.findtext('normal-notes')}]"
    extra = []
    nt = n.find("notations")
    if nt is not None:
        for sl in nt.findall("slur"):
            extra.append("(" if sl.get("type") == "start" else ")" if sl.get("type") == "stop" else "")
        for a in nt.findall("articulations/*"):
            extra.append("." + ARTIC.get(a.tag, a.tag))
        for o in nt.findall("ornaments/*"):
            if o.tag != "accidental-mark":
                extra.append("." + o.tag)
        if nt.find("fermata") is not None:
            extra.append(".ferm")
        if nt.find("arpeggiate") is not None:
            extra.append(".arp")
        for tu in nt.findall("tuplet"):
            extra.append("{" if tu.get("type") == "start" else "}")
        tr = nt.find("ornaments/tremolo")
        if tr is not None:
            extra.append(f".trem{tr.text}")
    for ly in n.findall("lyric"):
        txt = ly.findtext("text") or ""
        syl = ly.findtext("syllabic") or "single"
        if syl in ("begin", "middle"):
            txt += "-"
        if syl in ("middle", "end"):
            txt = "-" + txt
        extra.append(f'"{txt}"' if ly.get("number", "1") == "1" else f'"{ly.get("number")}:{txt}"')
    return s + "".join(extra)


def describe_attributes(a):
    out = []
    key = a.find("key")
    if key is not None:
        out.append(f"key={key.findtext('fifths')}")
    time = a.find("time")
    if time is not None:
        sym = time.get("symbol")
        out.append(f"time={time.findtext('beats')}/{time.findtext('beat-type')}"
                   + (f"({sym})" if sym else ""))
    st = a.findtext("staves")
    if st:
        out.append(f"staves={st}")
    for c in a.findall("clef"):
        oct_ = c.findtext("clef-octave-change")
        out.append(f"clef{c.get('number', '')}={c.findtext('sign')}{c.findtext('line') or ''}"
                   + (f"{int(oct_):+d}" if oct_ else ""))
    ms = a.find("measure-style/multiple-rest")
    if ms is not None:
        out.append(f"multirest={ms.text}")
    return out


def describe_direction(d):
    out = []
    for dt in d.findall("direction-type"):
        for c in dt:
            if c.tag == "dynamics":
                out.append("dyn:" + "".join(x.tag for x in c))
            elif c.tag == "words":
                out.append(f'words:"{(c.text or "").strip()}"')
            elif c.tag == "wedge":
                out.append(f"wedge:{c.get('type')}")
            elif c.tag == "octave-shift":
                out.append(f"8va:{c.get('type')}{c.get('size', '')}")
            elif c.tag == "pedal":
                out.append(f"ped:{c.get('type')}")
            elif c.tag in ("segno", "coda"):
                out.append(c.tag)
            elif c.tag == "metronome":
                out.append(f"metro:{c.findtext('beat-unit')}={c.findtext('per-minute')}")
            else:
                out.append(c.tag)
    snd = d.find("sound")
    if snd is not None and snd.attrib:
        out.append("sound:" + ",".join(f"{k}={v}" for k, v in snd.attrib.items()))
    st = d.findtext("staff")
    pl = d.get("placement")
    return " ".join(out) + (f" (staff{st})" if st else "") + (f" [{pl}]" if pl else "")


def cmd_summary(args):
    root = load(args.score)
    names = part_names(root)
    rng = parse_range(args.measures)
    title = root.findtext("work/work-title") or root.findtext("movement-title") or ""
    if not args.part and rng is None and not args.system:
        print(f"title: {title}")
        for c in root.findall("identification/creator"):
            print(f"{c.get('type')}: {c.text}")
        print("parts: " + ", ".join(f"{k}={v!r}" for k, v in names.items()))
    for part in root.findall("part"):
        pid = part.get("id")
        if args.part and pid != args.part:
            continue
        system = 0
        for m in part.findall("measure"):
            if m.find("print[@new-system='yes']") is not None or system == 0:
                system += 1
            if not in_range(m, rng) or (args.system and system != args.system):
                continue
            head = [f"{pid} m{m.get('number')}", f"S{system}"]
            if m.get("implicit") == "yes":
                head.append("implicit")
            lines = []
            voices = {}
            order = []
            prev_key = None
            for el in m:
                if el.tag == "attributes":
                    head += describe_attributes(el)
                elif el.tag == "direction":
                    lines.append("  dir " + describe_direction(el))
                elif el.tag == "barline":
                    bits = [el.get("location", "right")]
                    if el.findtext("bar-style"):
                        bits.append(el.findtext("bar-style"))
                    r = el.find("repeat")
                    if r is not None:
                        bits.append(f"repeat-{r.get('direction')}")
                    e = el.find("ending")
                    if e is not None:
                        bits.append(f"ending{e.get('number')}-{e.get('type')}")
                    lines.append("  bar " + " ".join(bits))
                elif el.tag == "note":
                    key = (el.findtext("staff") or "1", el.findtext("voice") or "1")
                    if key not in voices:
                        voices[key] = []
                        order.append(key)
                    tok = note_token(el)
                    suf = note_suffix(el)
                    grace = el.find("grace") is not None
                    if el.find("chord") is not None and voices[key] and prev_key == key:
                        voices[key][-1][0].append(tok)
                    else:
                        voices[key].append([[tok], suf, grace])
                    prev_key = key
            print(" ".join(head))
            for key in order:
                toks = []
                for pitches, suf, grace in voices[key]:
                    body = "+".join(pitches)
                    if len(pitches) > 1:
                        body = f"<{body}>"
                    toks.append(("g:" if grace else "") + body + (":" + suf if suf != "?" else ""))
                print(f"  st{key[0]} v{key[1]}: " + " ".join(toks))
            for line in lines:
                print(line)


def systems_of(part):
    """[(system number, [measure numbers])] from <print new-system>."""
    out = []
    for m in part.findall("measure"):
        if not out or m.find("print[@new-system='yes']") is not None:
            out.append((len(out) + 1, []))
        out[-1][1].append(m.get("number"))
    return out


def cmd_systems(args):
    root = load(args.score)
    part = root.find(f"part[@id='{args.part}']") if args.part else root.find("part")
    if part is None:
        sys.exit(f"part {args.part} not found")
    systems = systems_of(part)
    printed = [int(x) for x in args.printed.split(",")] if args.printed else None
    if printed and len(printed) != len(systems):
        print(f"note: {len(printed)} printed numbers for {len(systems)} draft systems; compared in order "
              "(if the whole list was given, the draft split or missed a system)")
    off = 0
    for i, (no, nums) in enumerate(systems):
        line = f"S{no:02d}: draft m{nums[0]}-m{nums[-1]} ({len(nums)})"
        if printed and i < len(printed):
            first = printed[i]
            last = printed[i + 1] - 1 if i + 1 < len(printed) else args.last
            if last is not None:
                want = last - first + 1
                diff = len(nums) - want
                off += diff
                line += f"  image m{first}-m{last} ({want})"
                if diff:
                    line += f"  {'+' if diff > 0 else ''}{diff}: draft has {abs(diff)} measure(s) " \
                            f"{'too many (extra barline)' if diff > 0 else 'too few (missed barline)'}"
                if off:
                    line += f"; later draft numbers are off by {off:+d}"
        print(line)


def cmd_pages(args):
    """Contact sheet of a PDF's pages, labelled with page numbers, to find
    the pages of one part or movement; also the resolution of scanned pages."""
    try:
        from PIL import Image, ImageDraw
    except ImportError:
        sys.exit("pages needs Pillow (pip install pillow)")
    import tempfile
    if not shutil.which("pdftoppm"):
        sys.exit("pages needs pdftoppm (poppler-utils)")
    with tempfile.TemporaryDirectory() as tmp:
        subprocess.run(["pdftoppm", "-r", str(args.dpi), "-png", args.pdf, os.path.join(tmp, "p")], check=True)
        files = sorted(os.listdir(tmp), key=lambda f: int(re.search(r"(\d+)\.png$", f).group(1)))
        thumbs = [Image.open(os.path.join(tmp, f)).convert("L") for f in files]
        w = max(t.width for t in thumbs)
        h = max(t.height for t in thumbs)
        cols = min(args.cols, len(thumbs))
        rows = -(-len(thumbs) // cols)
        sheet = Image.new("L", (cols * w, rows * (h + 24)), 255)
        draw = ImageDraw.Draw(sheet)
        for i, t in enumerate(thumbs):
            x, y = (i % cols) * w, (i // cols) * (h + 24)
            sheet.paste(t, (x, y + 24))
            draw.text((x + 4, y + 4), f"p{i + 1}", fill=0)
            draw.rectangle([x, y + 24, x + w - 1, y + 24 + h - 1], outline=160)
        sheet.save(args.out, optimize=True)
    print(f"{args.out}: {len(thumbs)} pages, {cols} per row")
    if shutil.which("pdfimages"):
        out = subprocess.run(["pdfimages", "-list", args.pdf], capture_output=True, text=True).stdout
        ppi = {}
        for line in out.splitlines()[2:]:
            f = line.split()
            if len(f) > 13 and f[2] == "image":
                ppi[int(f[0])] = max(ppi.get(int(f[0]), 0), int(f[12]))
        if ppi:
            vals = sorted(set(ppi.values()))
            print(f"scanned pages: embedded images of {vals[0]}-{vals[-1]} ppi; render at 300 dpi "
                  f"(pdftoppm -r 300 -f FIRST -l LAST); more than the scan does not add detail")


# ---------------------------------------------------------------- checking

def cmd_check(args):
    root = load(args.score)
    problems = []
    counts = {}
    first_time = None
    times = {}  # part -> [(measure number, "beats/beat-type")]
    for part in root.findall("part"):
        pid = part.get("id")
        measures = part.findall("measure")
        counts[pid] = len(measures)
        divisions, beats, beat_type = None, None, None
        if measures and measures[0].find("attributes/time") is None:
            problems.append(f"{pid} m{measures[0].get('number')}: no <time> in the first measure"
                            + (" (checking with the first part's)" if first_time else ""))
            if first_time:
                beats, beat_type = first_time
        seen_numbers = set()
        open_ties = {}
        for idx, m in enumerate(measures):
            num = m.get("number")
            if num in seen_numbers:
                problems.append(f"{pid} m{num}: duplicate measure number")
            seen_numbers.add(num)
            pos = Fraction(0)
            voice_end = {}
            max_pos = Fraction(0)
            for el in m:
                if el.tag == "attributes":
                    if el.findtext("divisions"):
                        divisions = int(el.findtext("divisions"))
                    t = el.find("time")
                    if t is not None and t.findtext("beats"):
                        times.setdefault(pid, []).append(
                            (num, f"{t.findtext('beats')}/{t.findtext('beat-type')}"))
                        try:
                            beats = Fraction(sum(int(x) for x in t.findtext("beats").split("+")))
                            beat_type = int(t.findtext("beat-type"))
                        except ValueError:
                            pass
                elif el.tag == "backup":
                    pos -= int(el.findtext("duration") or 0)
                elif el.tag == "forward":
                    pos += int(el.findtext("duration") or 0)
                    v = el.findtext("voice")
                    if v:
                        voice_end[v] = max(voice_end.get(v, 0), pos)
                elif el.tag == "note":
                    if el.find("grace") is not None:
                        continue
                    d = int(el.findtext("duration") or 0)
                    v = el.findtext("voice") or "1"
                    if el.find("chord") is None:
                        pos += d
                    voice_end[v] = max(voice_end.get(v, 0), pos)
                    if el.find("chord") is None and el.find("rest") is None and divisions:
                        # nominal duration from type/dots/tuplet vs encoded duration
                        nominal = nominal_duration(el, divisions)
                        if nominal is not None and nominal != d:
                            problems.append(f"{pid} m{num} v{v}: duration {d} does not match "
                                            f"type {note_token(el)} {note_suffix(el)} (= {nominal})")
                    p = el.find("pitch")
                    if p is not None:
                        key = (el.findtext("staff") or "1", p.findtext("step"),
                               p.findtext("octave"), p.findtext("alter") or "0")
                        types = {t.get("type") for t in el.findall("tie")}
                        if "stop" in types:
                            open_ties.pop(key, None)
                        if "start" in types:
                            open_ties[key] = num
                if pos < 0:
                    problems.append(f"{pid} m{num}: backup before the start of the measure")
                    pos = Fraction(0)
                max_pos = max(max_pos, pos)
            if divisions and beats and beat_type:
                expected = beats * 4 * divisions / beat_type
                multirest = m.find("attributes/measure-style/multiple-rest") is not None
                for v, end in sorted(voice_end.items()):
                    if end > expected:
                        problems.append(f"{pid} m{num} v{v}: overfull "
                                        f"({fmt_beats(end, divisions)} of {fmt_beats(expected, divisions)} quarters)")
                    elif end < expected and not multirest:
                        first_or_last = idx == 0 or idx == len(measures) - 1
                        tag = " (pickup/last measure?)" if first_or_last or m.get("implicit") == "yes" else ""
                        problems.append(f"{pid} m{num} v{v}: underfull "
                                        f"({fmt_beats(end, divisions)} of {fmt_beats(expected, divisions)} quarters){tag}")
            elif idx == 0 and not divisions:
                problems.append(f"{pid}: no <divisions> in the first measure")
            if idx == 0 and first_time is None and beats:
                first_time = (beats, beat_type)
        for key, num in open_ties.items():
            problems.append(f"{pid} m{num}: tie on {key[1]}{key[2]} (staff {key[0]}) never stopped")
    if len(set(counts.values())) > 1:
        problems.append("measure counts differ between parts: "
                        + ", ".join(f"{k}={v}" for k, v in counts.items()))
    for p in problems:
        print(p)
    # One line per distinct time-signature sequence (normally all parts agree).
    seqs = {}
    for pid, seq in times.items():
        seqs.setdefault(tuple(seq), []).append(pid)
    for seq, pids in seqs.items():
        label = "time signatures" + (f" ({','.join(pids)})" if len(seqs) > 1 else "")
        print(f"{label}: " + ", ".join(f"{t} from m{n}" for n, t in seq))
    flagged = {re.match(r"\S+ m(\S+?):?(?: |$)", p).group(1) for p in problems
               if re.match(r"\S+ m\S+", p)}
    print(f"{len(problems)} issue(s) in {len(flagged)} measure(s); measures per part: "
          + ", ".join(f"{k}={v}" for k, v in counts.items()))
    return 1 if problems else 0


TYPE_QUARTERS = {
    "maxima": Fraction(32), "long": Fraction(16), "breve": Fraction(8), "whole": Fraction(4),
    "half": Fraction(2), "quarter": Fraction(1), "eighth": Fraction(1, 2), "16th": Fraction(1, 4),
    "32nd": Fraction(1, 8), "64th": Fraction(1, 16), "128th": Fraction(1, 32), "256th": Fraction(1, 64),
}


def nominal_duration(n, divisions):
    q = TYPE_QUARTERS.get(n.findtext("type") or "")
    if q is None:
        return None
    total, add = q, q
    for _ in n.findall("dot"):
        add /= 2
        total += add
    tm = n.find("time-modification")
    if tm is not None:
        total = total * int(tm.findtext("normal-notes")) / int(tm.findtext("actual-notes"))
    d = total * divisions
    return int(d) if d.denominator == 1 else None


def fmt_beats(d, divisions):
    q = Fraction(d) / divisions
    return str(q.numerator) if q.denominator == 1 else f"{q.numerator}/{q.denominator}"


# ---------------------------------------------------------------- comparing

STEP_SEMITONE = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}
PC_NAME = ["C", "C#", "D", "Eb", "E", "F", "F#", "G", "Ab", "A", "Bb", "B"]


def staff_streams(root):
    """The sounding notes of every staff, in score order (parts, then staves):
    [{"label", "part", "staff", "bars": [(measure number, Counter((onset, midi, dur)))]}].
    Onsets and durations are in quarter notes; rests, grace and cue notes are left out,
    so voices, divisions and layout do not matter."""
    from collections import Counter
    names = part_names(root)
    out = []
    for part in root.findall("part"):
        pid = part.get("id")
        measures = part.findall("measure")
        nstaves = max([int(s.text) for s in part.iter("staves") if (s.text or "").isdigit()]
                      + [int(s.text) for s in part.iter("staff") if (s.text or "").isdigit()] + [1])
        streams = [[] for _ in range(nstaves)]
        divisions = 1
        for m in measures:
            bars = [Counter() for _ in range(nstaves)]
            pos = last_onset = Fraction(0)
            for el in m:
                if el.tag == "attributes" and el.findtext("divisions"):
                    divisions = Fraction(el.findtext("divisions"))
                elif el.tag == "backup":
                    pos -= Fraction(el.findtext("duration") or 0)
                elif el.tag == "forward":
                    pos += Fraction(el.findtext("duration") or 0)
                elif el.tag == "note":
                    if el.find("grace") is not None:
                        continue
                    d = Fraction(el.findtext("duration") or 0)
                    if el.find("chord") is not None:
                        onset = last_onset
                    else:
                        onset = last_onset = pos
                        pos += d
                    p = el.find("pitch")
                    if p is None or el.find("cue") is not None:
                        continue
                    midi = (12 * (int(p.findtext("octave")) + 1) + STEP_SEMITONE[p.findtext("step")]
                            + Fraction(p.findtext("alter") or 0))
                    st = int(el.findtext("staff") or 1)
                    bars[min(st, nstaves) - 1][(onset / divisions, midi, d / divisions)] += 1
            for i in range(nstaves):
                streams[i].append((m.get("number"), bars[i]))
        name = names.get(pid) or pid
        for i, bars in enumerate(streams):
            label = f"{pid} {name}" + (f" st{i + 1}" if nstaves > 1 else "")
            out.append({"label": label, "part": pid, "staff": i + 1, "bars": bars})
    return out


def fmt_q(q):
    """Quarter-note amount as 1.5 or 2/3."""
    if q.denominator == 1:
        return str(q.numerator)
    if q.denominator in (2, 4, 8, 16):
        return f"{float(q):g}"
    return f"{q.numerator}/{q.denominator}"


def fmt_dur(q):
    for base, name in ((8, "brv"), (4, "w"), (2, "h"), (1, "q"), (Fraction(1, 2), "8"),
                       (Fraction(1, 4), "16"), (Fraction(1, 8), "32"), (Fraction(1, 16), "64")):
        for factor, dots in ((1, ""), (Fraction(3, 2), "."), (Fraction(7, 4), "..")):
            if q == base * factor:
                return name + dots
    return fmt_q(q)


def fmt_pitch(midi):
    if midi.denominator != 1:
        return f"midi{float(midi):g}"
    midi = int(midi)
    return f"{PC_NAME[midi % 12]}{midi // 12 - 1}"


def describe_bar_diff(a, b, limit=8):
    """One line on how bar a differs from bar b (Counters of (onset, midi, dur))."""
    only_a, only_b = a - b, b - a
    parts = []
    durs = []
    for (on, midi, d) in sorted(only_a):
        match = next((k for k in sorted(only_b) if k[0] == on and k[1] == midi), None)
        if match:
            durs.append(f"{fmt_pitch(midi)}@{fmt_q(on)} {fmt_dur(d)} vs {fmt_dur(match[2])}")
            only_a[(on, midi, d)] -= 1
            only_b[match] -= 1
    only_a, only_b = +only_a, +only_b

    def notes(c):
        items = [f"{fmt_pitch(m)}@{fmt_q(on)}:{fmt_dur(d)}" for on, m, d in sorted(c.elements())]
        return " ".join(items[:limit]) + (f" …(+{len(items) - limit})" if len(items) > limit else "")
    if durs:
        parts.append("dur " + " ".join(durs[:limit]) + (f" …(+{len(durs) - limit})" if len(durs) > limit else ""))
    if only_a:
        parts.append("A only " + notes(only_a))
    if only_b:
        parts.append("B only " + notes(only_b))
    return "; ".join(parts)


def bar_similarity(a, b):
    """Jaccard similarity of two bars given as sets; 1 for two empty bars."""
    if not a and not b:
        return 1.0
    return len(a & b) / len(a | b)


def align(n, m, sim, gap):
    """Global alignment of two sequences of length n and m maximizing the summed
    similarity sim(i, j) of matched pairs, each unmatched item costing gap.
    Returns [(i or None, j or None)] in order."""
    score = [[0.0] * (m + 1) for _ in range(n + 1)]
    move = [[None] * (m + 1) for _ in range(n + 1)]
    for i in range(1, n + 1):
        score[i][0], move[i][0] = -gap * i, "a"
    for j in range(1, m + 1):
        score[0][j], move[0][j] = -gap * j, "b"
    for i in range(1, n + 1):
        for j in range(1, m + 1):
            best = (score[i - 1][j - 1] + sim(i - 1, j - 1), "ab")
            best = max(best, (score[i - 1][j] - gap, "a"), (score[i][j - 1] - gap, "b"))
            score[i][j], move[i][j] = best
    out, i, j = [], n, m
    while i or j:
        mv = move[i][j]
        if mv == "ab":
            out.append((i - 1, j - 1))
            i, j = i - 1, j - 1
        elif mv == "a":
            out.append((i - 1, None))
            i -= 1
        else:
            out.append((None, j - 1))
            j -= 1
    return out[::-1]


def pair_staves(sa, sb):
    """Pairs of staff indices. In order when the counts agree; otherwise an
    order-keeping alignment by the similarity of the staves' pitch content."""
    if len(sa) == len(sb):
        return [(i, i) for i in range(len(sa))]
    from collections import Counter

    def hist(s):
        h = Counter()
        for _, bar in s["bars"]:
            for (_, midi, d), k in bar.items():
                h[midi] += k * d
        return h
    ha, hb = [hist(s) for s in sa], [hist(s) for s in sb]

    def cos(i, j):
        x, y = ha[i], hb[j]
        num = sum(float(x[k] * y[k]) for k in x)
        den = (sum(float(v * v) for v in x.values()) * sum(float(v * v) for v in y.values())) ** 0.5
        return num / den if den else 0.0
    return [(i, j) for i, j in align(len(sa), len(sb), cos, 0.0) if i is not None and j is not None]


def cmd_diff(args):
    sa, sb = staff_streams(load(args.a)), staff_streams(load(args.b))
    print(f"A: {args.a}: {len(sa)} staves, bars " + ", ".join(str(len(s["bars"])) for s in sa))
    print(f"B: {args.b}: {len(sb)} staves, bars " + ", ".join(str(len(s["bars"])) for s in sb))
    if not sa or not sb:
        sys.exit("no parts to compare")
    pairs = pair_staves(sa, sb)
    if len(sa) != len(sb):
        print(f"WARNING: staff counts differ ({len(sa)} in A, {len(sb)} in B); paired by content: "
              + ", ".join(f"{sa[i]['label']} = {sb[j]['label']}" for i, j in pairs))
        for k, s in enumerate(sa):
            if k not in {i for i, _ in pairs}:
                print(f"  A {s['label']}: no counterpart in B")
        for k, s in enumerate(sb):
            if k not in {j for _, j in pairs}:
                print(f"  B {s['label']}: no counterpart in A")
    # the longest paired staff of each side numbers the bars (a staff can be
    # shorter, e.g. an extra part that stops early or starts on a later page)
    ra = max((sa[i] for i, _ in pairs), key=lambda s: len(s["bars"]))
    rb = max((sb[j] for _, j in pairs), key=lambda s: len(s["bars"]))
    na, nb = len(ra["bars"]), len(rb["bars"])
    for side, streams, idx, n in (("A", sa, [i for i, _ in pairs], na), ("B", sb, [j for _, j in pairs], nb)):
        for k in idx:
            if len(streams[k]["bars"]) < n:
                print(f"WARNING: {side} {streams[k]['label']} has {len(streams[k]['bars'])} bars, "
                      f"fewer than the {n} of {(ra if side == 'A' else rb)['label']}; its missing bars count as empty")

    from collections import Counter

    def bar(s, k):
        return s["bars"][k][1] if k < len(s["bars"]) else Counter()
    if na == nb:
        bar_pairs = [(k, k) for k in range(na)]
    else:
        # one bar = all paired staves together, as a set of (staff, onset, pitch)
        def keys(streams, side, k):
            return {(n, on, midi) for n, (i, j) in enumerate(pairs)
                    for on, midi, _ in bar(streams[(i, j)[side]], k)}
        ka = [keys(sa, 0, k) for k in range(na)]
        kb = [keys(sb, 1, k) for k in range(nb)]
        bar_pairs = align(na, nb, lambda i, j: bar_similarity(ka[i], kb[j]), 0.5)
        print(f"WARNING: bar counts differ ({na} in A, {nb} in B); bars aligned by content, "
              "unmatched bars (an extra or missed barline, a multi-measure rest counted differently):")
        for side, other, s, k in (("A", "B", ra, 0), ("B", "A", rb, 1)):
            run = []
            for p in bar_pairs + [(-1, -1)]:
                if p[1 - k] is None:
                    run.append(p[k])
                    continue
                if run:
                    first, last = s["bars"][run[0]][0], s["bars"][run[-1]][0]
                    where = f"m{first}" + (f"-m{last} ({len(run)} bars)" if len(run) > 1 else "")
                    print(f"  {side} {where}: no counterpart in {other}")
                    run = []

    def num(s, k):
        ref = ra if any(s is x for x in sa) else rb
        return (s["bars"] if k < len(s["bars"]) else ref["bars"])[k][0]
    shifted = any(num(ra, x) != num(rb, y)
                  for x, y in bar_pairs if x is not None and y is not None)
    compared = [(x, y) for x, y in bar_pairs if x is not None and y is not None]
    any_bad = set()
    for i, j in pairs:
        a, b = sa[i], sb[j]
        bad = [(x, y) for x, y in compared if bar(a, x) != bar(b, y)]

        def label(x, y):
            return f"m{num(a, x)}" + (f"(B m{num(b, y)})" if num(a, x) != num(b, y) else "")
        print(f"\n{a['label']}  vs  {b['label']}: {len(bad)} of {len(compared)} bars differ")
        if bad:
            print("  " + " ".join(label(x, y) for x, y in bad))
        if not args.brief:
            for x, y in bad:
                print(f"  {label(x, y)}: {describe_bar_diff(bar(a, x), bar(b, y))}")
        any_bad.update(bad)
    print(f"\nbars that differ in any staff: {len(any_bad)} of {len(compared)} compared"
          + (" (numbers are A's; B's in parentheses where they differ)" if shifted else ""))
    return 0


# ---------------------------------------------------------------- cropping

def staff_bounds(staff, x0, x1):
    ys = []
    for line in (staff["lines"][0], staff["lines"][-1]):
        for x in (x0, (x0 + x1) / 2, x1):
            t = (x - line["x0"]) / line["xs"]
            c = line["c"]
            ys.append(c[0] + c[1] * t + c[2] * t * t)
    return min(ys), max(ys)


def image_size(path):
    try:
        from PIL import Image
        with Image.open(path) as im:
            return im.size
    except ImportError:
        pass
    tool = shutil.which("magick") or shutil.which("identify")
    if not tool:
        sys.exit("cropping needs Pillow (pip install pillow) or ImageMagick")
    cmd = [tool] + (["identify"] if tool.endswith("magick") else []) + ["-format", "%w %h", path + "[0]"]
    w, h = subprocess.run(cmd, check=True, capture_output=True, text=True).stdout.split()
    return int(w), int(h)


def save_crop(image_path, box, out_path, upscale, shrink=1):
    """Grayscale crop (box None: whole image), zoomed by upscale or reduced by shrink."""
    try:
        from PIL import Image
        with Image.open(image_path) as im:
            c = im.convert("L")
            if box:
                c = c.crop(box)
            if upscale > 1:
                c = c.resize((c.width * upscale, c.height * upscale), Image.LANCZOS)
            if shrink > 1:
                c = c.resize((max(1, c.width // shrink), max(1, c.height // shrink)), Image.LANCZOS)
            c.save(out_path, optimize=True)
        return
    except ImportError:
        pass
    tool = shutil.which("magick") or shutil.which("convert")
    if not tool:
        sys.exit("cropping needs Pillow (pip install pillow) or ImageMagick")
    cmd = [tool, image_path, "-colorspace", "Gray"]
    if box:
        x0, y0, x1, y1 = box
        cmd += ["-crop", f"{x1 - x0}x{y1 - y0}+{x0}+{y0}", "+repage"]
    if upscale > 1:
        cmd += ["-resize", f"{upscale * 100}%"]
    if shrink > 1:
        cmd += ["-resize", f"{100 / shrink:.2f}%"]
    subprocess.run(cmd + [out_path], check=True)


def cmd_crops(args):
    os.makedirs(args.out, exist_ok=True)
    index = []
    sys_no = 0
    for page_no, image in enumerate(args.images, 1):
        stem = os.path.splitext(os.path.basename(image))[0]
        jpath = os.path.join(args.debug, stem + ".json")
        if not os.path.exists(jpath):
            sys.exit(f"{jpath} missing: run audiveris-native with --debug {args.debug} on {image}")
        with open(jpath) as f:
            d = json.load(f)
        inter = d["scale"]["interline"]
        upscale = args.upscale or (2 if inter < 16 else 1)
        width, height = image_size(image)
        pad = int(args.pad * inter)
        overview = f"page-{page_no}.png"
        save_crop(image, None, os.path.join(args.out, overview), 1, max(1, -(-width // 1600)))
        print(f"{overview}: page {page_no} overview ({image})")
        for system in d["systems"]:
            sys_no += 1
            staves = [d["staves"][i] for i in system["staves"]]
            left, right = system["left"], system["right"]
            top = min(staff_bounds(s, left, right)[0] for s in staves)
            bottom = max(staff_bounds(s, left, right)[1] for s in staves)
            y0, y1 = max(0, int(top) - pad), min(height, int(bottom) + pad)
            bars = [b["x0"] for b in system["boundaries"]]
            # header (clef/key/time) sits between the system start and the first bar
            if not bars or bars[0] - left > 2 * inter:
                bars = [left] + bars
            measures = max(0, len(bars) - 1)
            name = f"S{sys_no:02d}.png"
            box = (max(0, left - 2 * inter), y0, min(width, right + 2 * inter), y1)
            save_crop(image, box, os.path.join(args.out, name), 1)
            entry = {"system": sys_no, "page": page_no, "image": image, "file": name,
                     "box": box, "measures_detected": measures, "staves": len(staves),
                     "parts": [len(p) for p in system["parts"]], "pieces": []}
            if args.split and measures > 0:
                for k in range(0, measures, args.split):
                    j = min(measures, k + args.split)
                    bx0 = max(0, bars[k] - inter)
                    bx1 = min(width, bars[j] + inter)
                    piece = f"S{sys_no:02d}-{k + 1}-{j}.png"
                    save_crop(image, (bx0, y0, bx1, y1), os.path.join(args.out, piece), upscale)
                    entry["pieces"].append({"file": piece, "measures_in_system": [k + 1, j]})
            index.append(entry)
    with open(os.path.join(args.out, "index.json"), "w") as f:
        json.dump(index, f, indent=1)
    for e in index:
        pieces = ", ".join(p["file"] for p in e["pieces"])
        print(f"{e['file']}: page {e['page']}, {e['staves']} staves, "
              f"{e['measures_detected']} measures detected" + (f" -> {pieces}" if pieces else ""))


def column_ink(img, x0, x1, top, bottom):
    """Fraction of ink (0) per column x0..x1-1 between rows top..bottom-1 of a binary image."""
    from PIL import Image
    w, h = img.size
    x0, x1 = max(0, int(x0)), min(w, int(x1))
    top, bottom = max(0, int(top)), min(h, int(bottom))
    if x1 <= x0 or bottom <= top:
        return [0.0] * max(0, x1 - x0)
    cols = img.crop((x0, top, x1, bottom)).resize((x1 - x0, 1), Image.BOX).tobytes()
    return [1 - v / 255 for v in cols]


def row_ink(img, x0=0, x1=None):
    from PIL import Image
    w, h = img.size
    x1 = w if x1 is None else x1
    return [1 - v / 255 for v in img.crop((x0, 0, x1, h)).resize((1, h), Image.BOX).tobytes()]


def skew_slope(ink):
    """The slope (dy/dx) of the staff lines of a binarized system image, found as
    the shear that makes the row profile sharpest. Scans are often rotated by a
    few pixels over the width, which spreads each staff line over several rows
    and hides it from a plain row profile."""
    w, h = ink.size
    n = 24
    strips = []
    for k in range(n):
        x0, x1 = k * w // n, (k + 1) * w // n
        strips.append(((x0 + x1) / 2, row_ink(ink, x0, x1)))
    best = (-1.0, 0.0)
    for step in range(-60, 61):
        s = step * 0.0004                          # up to about 1.4 degrees
        comb = [0.0] * h
        for xc, prof in strips:
            d = round(s * xc)
            lo, hi = max(0, -d), min(h, h - d)
            for y in range(lo, hi):
                comb[y] += prof[y + d]
        score = sum(v * v for v in comb)
        if score > best[0]:
            best = (score, s)
    return best[1]


STRIP = 48


def unwarp(img, slope, offsets):
    """Apply what straighten() found to a binary or grayscale image of the system."""
    from PIL import Image
    if slope:
        img = img.transform(img.size, Image.AFFINE, (1, 0, 0, slope, 1, 0), resample=Image.NEAREST,
                            fillcolor=255)
    if not any(offsets):
        return img
    out = Image.new("L", img.size, 255)
    for i, d in enumerate(offsets):
        x0 = i * STRIP
        out.paste(img.crop((x0, 0, min(img.width, x0 + STRIP), img.height)), (x0, -d))
    return out


def straighten(ink):
    """Straighten the staff lines of a binarized system image: shear it by the
    skew, then shift narrow vertical strips up or down where the scan is bowed
    or wavy. Returns (slope, strip offsets) for unwarp()."""
    slope = skew_slope(ink)
    img = unwarp(ink, slope, [])
    w, h = img.size
    n = -(-w // STRIP)
    prof = row_ink(img)
    peak = max(prof) if prof else 0
    lines = [y for y in range(h) if prof[y] >= 0.5 * peak] if peak >= 0.2 else []
    if not lines:
        return slope, [0] * n
    reach = 6
    offsets = []
    for x0 in range(0, w, STRIP):
        p = row_ink(img, x0, min(w, x0 + STRIP))
        best = (-1.0, 0)
        for d in range(-reach, reach + 1):
            score = sum(p[y + d] for y in lines if 0 <= y + d < h)
            # prefer no shift on a tie (blank margins)
            if score > best[0] + 1e-9 or (abs(score - best[0]) <= 1e-9 and abs(d) < abs(best[1])):
                best = (score, d)
        offsets.append(best[1] if best[0] >= 0.3 * len(lines) else None)
    if all(d is None for d in offsets):
        return slope, [0] * n
    # strips without staff lines (margins) take the nearest known offset; then a median of 3
    filled = []
    for i, d in enumerate(offsets):
        if d is None:
            d = min((abs(i - j), offsets[j]) for j in range(n) if offsets[j] is not None)[1]
        filled.append(d)
    return slope, [sorted(filled[max(0, i - 1):i + 2])[len(filled[max(0, i - 1):i + 2]) // 2] for i in range(n)]


def find_staves(ink):
    """[(top, bottom)] of the five-line staves of a straightened binary system
    image (0 = ink), and the interline."""
    prof = row_ink(ink)
    peak = max(prof) if prof else 0
    if peak < 0.2:
        return [], 0
    lines, run = [], []
    for y, v in enumerate(prof + [0]):
        if v >= 0.5 * peak:
            run.append(y)
        elif run:
            lines.append((run[0] + run[-1]) / 2)
            run = []
    if len(lines) < 4:
        return [], 0
    gaps = sorted(b - a for a, b in zip(lines, lines[1:]))
    inter = gaps[len(gaps) // 2]
    groups, group = [], [lines[0]]
    for a, b in zip(lines, lines[1:]):
        if 0.7 * inter <= b - a <= 1.4 * inter:
            group.append(b)
        else:
            groups.append(group)
            group = [b]
    groups.append(group)
    staves = []
    for g in groups:
        while len(g) >= 4:                      # a ledger-like extra line: keep 5 evenly spaced
            take = g[:5]
            staves.append((int(take[0]) - 1, int(take[-1]) + 2))
            g = g[5:]
    if not staves:
        return [], 0
    inter = (staves[0][1] - staves[0][0] - 3) / 4 if len(groups[0]) >= 5 else inter
    return staves, inter


def staff_extent(ink, staff, inter):
    """x range over which the staff's lines are drawn."""
    top, bottom = staff
    w, _ = ink.size
    prof = row_ink(ink, 0, w)
    peak = max(prof[top:bottom])
    rows, run = [], []
    for y in range(top, bottom + 1):
        if y < bottom and prof[y] >= 0.5 * peak:
            run.append(y)
        elif run:
            rows.append((run[0] + run[-1]) // 2)
            run = []
    present = None
    for y in rows:
        cols = column_ink(ink, 0, w, y - 1, y + 2)
        on = [v > 0.3 for v in cols]
        present = on if present is None else [a + b for a, b in zip(present, on)]
    present = [p >= 3 for p in present]
    win = max(2, int(inter))
    runs, x = [], 0
    # the longest stretch of columns with the lines present, bridging gaps under inter
    left = right = None
    gap = 0
    for x, p in enumerate(present):
        if p:
            if left is None:
                left = x
            right = x
            gap = 0
        elif left is not None:
            gap += 1
            if gap > win:
                runs.append((left, right))
                left, gap = None, 0
    if left is not None:
        runs.append((left, right))
    if not runs:
        return 0, w - 1
    return max(runs, key=lambda r: r[1] - r[0])


FULL = 0.97


def find_barlines(ink, staves, inter, extent=None):
    """x ranges (x0, x1) of the barlines of a straightened binary system image:
    vertical strokes that fill every staff from its top line to its bottom line,
    have nearly blank staff on both sides (unlike time-signature digits and note
    stems with heads) and do not run on beyond the staff, except into the
    neighbouring staff of the same system (unlike stems)."""
    w, h = ink.size
    x_lo, x_hi = extent or (0, w)
    per_staff = []
    for si, (top, bottom) in enumerate(staves):
        cols = column_ink(ink, 0, w, top + 1, bottom - 1)
        cands, run = [], []
        for x, v in enumerate(cols + [0]):
            if v >= 0.8 and x_lo - inter <= x <= x_hi + inter:
                run.append(x)
            elif run:
                # a barline is ink from the top line to the bottom line in some column;
                # stems, digits and slurs crossing the staff leave a few rows blank
                if max(cols[run[0]:run[-1] + 1]) >= FULL:
                    if cands and run[0] - cands[-1][1] <= 0.8 * inter:   # thick or double barline
                        cands[-1] = (cands[-1][0], run[-1])
                    else:
                        cands.append((run[0], run[-1]))
                run = []

        def frac(x0, x1, t, b):
            c = column_ink(ink, x0, x1, t, b)
            return max(c) if c else 0.0

        def area(x0, x1, t, b):
            c = column_ink(ink, x0, x1, t, b)
            return sum(c) / len(c) if c else 0.0
        keep = []
        for x0, x1 in cands:
            if x1 - x0 > 1.5 * inter:            # a beam or a solid block, not a line
                continue
            sides = (area(x0 - 0.6 * inter, x0 - 0.15 * inter, top, bottom),
                     area(x1 + 0.15 * inter, x1 + 0.6 * inter, top, bottom))
            # barlines are drawn thicker than stems; a barline may have an accidental,
            # a time signature or repeat dots right after it, so one blank side is enough
            heavy = sum(1 for v in cols[x0:x1 + 1] if v >= FULL) >= 0.18 * inter
            if (min(sides) if heavy else max(sides)) >= 0.4:
                continue
            # a stem has its notehead or beam at one end, on one side; a barline
            # has only staff lines in all four corners
            half = 0.6 * inter
            corners = [area(xa, xb, ya, yb)
                       for xa, xb in ((x0 - 0.7 * inter, x0 - 0.1 * inter), (x1 + 0.1 * inter, x1 + 0.7 * inter))
                       for ya, yb in ((top, top + half), (bottom - half, bottom))]
            if not heavy and max(corners) >= 0.55:
                continue
            ok = True
            for direction in (-1, 1):
                if direction < 0:
                    t, b = top - 0.8 * inter, top - 0.25 * inter
                    nb = staves[si - 1] if si > 0 else None
                    gap = (nb[1], top) if nb else None
                else:
                    t, b = bottom + 0.25 * inter, bottom + 0.8 * inter
                    nb = staves[si + 1] if si + 1 < len(staves) else None
                    gap = (bottom, nb[0]) if nb else None
                # running on towards another staff of the system is fine (a system
                # barline; it must then be found in every staff); beyond the outer
                # staves it is a stem
                # (a rehearsal letter sitting on a barline is a wide blob, not a thin line)
                if not gap and frac(x0, x1 + 1, t, b) > 0.75 \
                        and area(x0 - 0.6 * inter, x1 + 0.6 * inter, t, b) < 0.45:
                    ok = False
            if ok:
                keep.append((x0, x1))
        per_staff.append(keep)
    if not per_staff:
        return []
    out = []
    for x0, x1 in per_staff[0]:
        if all(any(abs((a + b) / 2 - (x0 + x1) / 2) <= inter for a, b in other) for other in per_staff[1:]):
            out.append((x0, x1))
    return out


def measure_edges(ink, staves, inter):
    """x positions that bound the measures of a system: the start of the staff
    lines, every barline, and the end of the staff lines."""
    exts = [staff_extent(ink, s, inter) for s in staves]
    left, right = min(e[0] for e in exts), max(e[1] for e in exts)
    bars = find_barlines(ink, staves, inter, (left, right))
    edges = [(a + b) / 2 for a, b in bars]
    if not edges or edges[0] - left > 2 * inter:
        edges = [left] + edges
    else:
        edges[0] = min(edges[0], left)
    # after a double barline at the end of a system there may be only a courtesy
    # key or time signature, not a measure
    courtesy = bars and bars[-1][1] - bars[-1][0] >= 0.5 * inter and right - bars[-1][1] < 6 * inter
    if right - edges[-1] > 2 * inter and not courtesy:
        edges.append(right)
    # a measure narrower than two interlines is a double barline split in two
    out = [edges[0]]
    for x in edges[1:]:
        if x - out[-1] >= 2 * inter:
            out.append(x)
        else:
            out[-1] = x if len(out) > 1 else out[-1]
    return out


CLEF_BOTTOM = {"treble": ("E", 4), "bass": ("G", 2), "alto": ("F", 3), "tenor": ("D", 3)}


def draw_pitch_grid(piece, staves, y0, scale, clef):
    """Label every line and space of each staff, and 4 ledger lines above and
    below (dashed), with its pitch name for the clef, on an RGB copy of piece."""
    from PIL import ImageDraw
    steps = "CDEFGAB"
    name, octave = CLEF_BOTTOM[clef]
    base = octave * 7 + steps.index(name)
    img = piece.convert("RGB")
    d = ImageDraw.Draw(img)
    for top, bottom in staves:
        y_top, y_bot = (top + 1 - y0) * scale, (bottom - 2 - y0) * scale
        step = (y_bot - y_top) / 8
        for pos in range(-8, 17):
            y = y_bot - pos * step
            if not 0 <= y < img.height:
                continue
            n = base + pos
            label = f"{steps[n % 7]}{n // 7}"
            color = (200, 0, 0) if pos % 2 == 0 else (0, 90, 200)
            if pos % 2 == 0 and not 0 <= pos <= 8:
                for x in range(0, img.width, 12):
                    d.line([(x, y), (x + 5, y)], fill=(150, 150, 150))
            for x in range(2, img.width, 360):
                d.text((x, y - 6), label, fill=color)
    return img


def cmd_zoom(args):
    """Zoomed views of N measures from system images without Audiveris debug output
    (e.g. LEGATO's systems/NNN.png), split at barlines found in the image. When the
    barlines found disagree with the draft's measure count for the system, or no
    staff is found, the system is cut into equal overlapping slices marked as
    approximate instead, so that no crop carries a wrong measure number."""
    try:
        from PIL import Image
    except ImportError:
        sys.exit("zoom needs Pillow (pip install pillow)")
    files = sorted(f for f in os.listdir(args.systems) if re.fullmatch(r"\d+\.png", f))
    if not files:
        sys.exit(f"no NNN.png system images in {args.systems}")
    drafted = None
    if args.score:
        part = load(args.score).find("part")
        drafted = [len(nums) for _, nums in systems_of(part)] if part is not None else None
        if drafted and len(drafted) != len(files):
            print(f"note: {len(files)} system images, {len(drafted)} systems in {args.score}")
    os.makedirs(args.out, exist_ok=True)
    index = []
    exact = 0
    for k, f in enumerate(files, 1):
        with Image.open(os.path.join(args.systems, f)) as im:
            gray = im.convert("L")
        ink = gray.point(lambda p: 0 if p < 160 else 255)
        slope, offsets = straighten(ink)
        flat = unwarp(ink, slope, offsets)
        staves, inter = find_staves(flat)
        name = f"S{k:02d}.png"
        gray.save(os.path.join(args.out, name), optimize=True)
        w, h = gray.size
        want = drafted[k - 1] if drafted and k <= len(drafted) else None
        edges = measure_edges(flat, staves, inter) if staves else []
        measures = max(0, len(edges) - 1)
        entry = {"system": k, "image": os.path.join(args.systems, f), "file": name,
                 "staves": len(staves), "measures_detected": measures, "draft_measures": want,
                 "approximate": False, "pieces": []}
        if not staves:
            line = f"{name}: no staves found"
            entry["approximate"] = True
        elif want is not None and measures != want:
            line = (f"{name}: {len(staves)} {'staff' if len(staves) == 1 else 'staves'}, {measures} measures found in the image but the draft "
                    f"has {want}: check the barlines in the image")
            entry["approximate"] = True
        else:
            line = f"{name}: {len(staves)} {'staff' if len(staves) == 1 else 'staves'}, {measures} measures detected"
            exact += want is not None
        if staves:
            y0 = max(0, int(staves[0][0] - args.pad * inter))
            y1 = min(h, int(staves[-1][1] + args.pad * inter))
        else:
            y0, y1 = 0, h
        upscale = args.upscale or (max(1, -(-40 // int(inter))) if staves else 2)
        straight = unwarp(gray, slope, offsets)

        def save_piece(box, piece_name):
            c = straight.crop(box)
            if upscale > 1:
                c = c.resize((c.width * upscale, c.height * upscale), Image.LANCZOS)
            if args.grid and staves:
                c = draw_pitch_grid(c, staves, box[1], upscale, args.grid)
            c.save(os.path.join(args.out, piece_name), optimize=True)
        if args.split and not entry["approximate"]:
            for a in range(0, measures, args.split):
                b = min(measures, a + args.split)
                box = (max(0, int(edges[a] - inter)), y0, min(w, int(edges[b] + inter)), y1)
                piece = f"S{k:02d}-{a + 1}-{b}.png"
                save_piece(box, piece)
                entry["pieces"].append({"file": piece, "measures_in_system": [a + 1, b]})
        elif args.split:
            # equal slices, each overlapping its neighbours by a quarter of its width
            left, right = (edges[0], edges[-1]) if len(edges) > 1 else (0, w)
            n = max(1, -(-(want or measures or 4) // args.split))
            step = (right - left) / n
            for i in range(n):
                box = (max(0, int(left + (i - 0.25) * step)), y0, min(w, int(left + (i + 1.25) * step)), y1)
                piece = f"S{k:02d}-approx-{i + 1}of{n}.png"
                save_piece(box, piece)
                entry["pieces"].append({"file": piece, "approx_x": [box[0], box[2]], "measures_in_system": None})
            line += f"; {n} overlapping slices, not cut at barlines (count the measures yourself)"
        index.append(entry)
        if entry["pieces"]:
            line += " -> " + ", ".join(p["file"] for p in entry["pieces"])
        print(line)
    with open(os.path.join(args.out, "index.json"), "w") as fh:
        json.dump(index, fh, indent=1)
    if drafted:
        print(f"barlines agree with the draft in {exact} of {len(files)} systems")


# ---------------------------------------------------------------- editing

PART_RE = r'<part\s+id="{}"\s*>'
MEASURE_RE = r'<measure(?=[\s>])[^>]*\bnumber="{}"[^>]*>'


def part_span(text, pid):
    m = re.search(PART_RE.format(re.escape(pid)), text)
    if not m:
        sys.exit(f"part {pid} not found")
    end = text.index("</part>", m.end())
    return m.end(), end


def measure_span(text, pid, number):
    p0, p1 = part_span(text, pid)
    m = re.compile(MEASURE_RE.format(re.escape(str(number)))).search(text, p0, p1)
    if not m:
        sys.exit(f"measure {number} not found in part {pid}")
    end = text.index("</measure>", m.end()) + len("</measure>")
    # include the indentation and the newline so the file stays tidy
    start = text.rfind("\n", 0, m.start()) + 1
    if text[start:m.start()].strip():
        start = m.start()
    if text[end:end + 1] == "\n":
        end += 1
    return start, end


def read_fragment(path):
    with open(path) if path != "-" else sys.stdin as f:
        frag = f.read().strip("\n")
    try:
        wrapper = ET.fromstring(f"<wrap>{frag}</wrap>")
    except ET.ParseError as e:
        sys.exit(f"fragment is not well-formed: {e}")
    if not len(wrapper) or any(el.tag != "measure" for el in wrapper):
        sys.exit("fragment must contain one or more <measure> elements")
    frag = textwrap.dedent(frag)
    return "".join("    " + line if line.strip() else line for line in frag.splitlines(True)) + "\n"


def write_checked(args, text):
    try:
        ET.fromstring(text.split("?>", 1)[-1] if text.startswith("<?xml") else text)
    except ET.ParseError:
        try:
            ET.fromstring(re.sub(r"<!DOCTYPE[^>]*>", "", text.split("?>", 1)[-1]))
        except ET.ParseError as e:
            sys.exit(f"result is not well-formed, nothing written: {e}")
    out = args.output or args.score
    with open(out, "w", encoding="utf-8") as f:
        f.write(text)
    print(f"wrote {out}")


def read_text(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def cmd_extract(args):
    text = read_text(args.score)
    rng = parse_range(args.measures)
    pids = [args.part] if args.part else re.findall(r'<part\s+id="([^"]+)"', text)
    for pid in pids:
        p0, p1 = part_span(text, pid)
        print(f"<!-- part {pid} -->")
        for m in re.finditer(r"<measure(?=[\s>])[^>]*>", text[p0:p1]):
            num = re.search(r'number="(-?\d+)', m.group())
            if num and rng[0] <= int(num.group(1)) <= rng[1]:
                s, e = measure_span(text, pid, re.search(r'number="([^"]+)"', m.group()).group(1))
                sys.stdout.write(text[s:e])


def cmd_replace(args):
    text = read_text(args.score)
    s, e = measure_span(text, args.part, args.measure)
    write_checked(args, text[:s] + read_fragment(args.fragment) + text[e:])


def cmd_insert(args):
    text = read_text(args.score)
    _, e = measure_span(text, args.part, args.after)
    write_checked(args, text[:e] + read_fragment(args.fragment) + text[e:])


def cmd_delete(args):
    text = read_text(args.score)
    s, e = measure_span(text, args.part, args.measure)
    write_checked(args, text[:s] + text[e:])


def renumber_text(text):
    out, pos = [], 0
    for pm in re.finditer(r'<part\s+id="[^"]+"\s*>', text):
        p1 = text.index("</part>", pm.end())
        first = re.compile(r'<measure(?=[\s>])[^>]*\bnumber="(-?\d+)').search(text, pm.end(), p1)
        n = int(first.group(1)) if first else 1
        for mm in re.compile(r'(<measure(?=[\s>])[^>]*\bnumber=")([^"]*)(")').finditer(text, pm.end(), p1):
            out.append(text[pos:mm.start()])
            out.append(f"{mm.group(1)}{n}{mm.group(3)}")
            pos = mm.end()
            n += 1
    out.append(text[pos:])
    return "".join(out)


def cmd_renumber(args):
    write_checked(args, renumber_text(read_text(args.score)))


def timed_items(measure):
    """(onset in divisions, element) for the children of a <measure>, without
    <backup>/<forward> (positions are rebuilt by rebuild_measure), and the end."""
    items, pos, last_onset, end = [], 0, 0, 0
    for el in measure:
        if el.tag == "backup":
            pos -= int(el.findtext("duration") or 0)
        elif el.tag == "forward":
            pos += int(el.findtext("duration") or 0)
        elif el.tag == "note":
            if el.find("chord") is not None:
                items.append((last_onset, el))
            else:
                items.append((pos, el))
                last_onset = pos
                if el.find("grace") is None:
                    pos += int(el.findtext("duration") or 0)
        else:
            items.append((pos, el))
        end = max(end, pos)
    return items, end


def rebuild_measure(attrib, items):
    """A <measure> holding items (onset, element), with <backup>/<forward>
    inserted wherever the next element does not start at the current position."""
    m = ET.Element("measure", attrib)
    pos = 0
    for onset, el in items:
        chord = el.tag == "note" and el.find("chord") is not None
        if not chord and onset != pos:
            gap = ET.SubElement(m, "forward" if onset > pos else "backup")
            ET.SubElement(gap, "duration").text = str(abs(onset - pos))
            pos = onset
        m.append(el)
        if el.tag == "note" and not chord and el.find("grace") is None:
            pos += int(el.findtext("duration") or 0)
    return m


def measure_xml(m):
    ET.indent(m, space="  ", level=2)
    return "    " + ET.tostring(m, encoding="unicode", short_empty_elements=False).rstrip() + "\n"


def divisions_at(text, pid, number):
    """Last <divisions> of the part up to and including measure NUMBER."""
    p0, _ = part_span(text, pid)
    _, e = measure_span(text, pid, number)
    found = re.findall(r"<divisions>(\d+)</divisions>", text[p0:e])
    return int(found[-1]) if found else 1


def part_ids(text, part):
    return [part] if part else re.findall(r'<part\s+id="([^"]+)"', text)


def cmd_split(args):
    text = read_text(args.score)
    at_q = Fraction(args.at or 0)
    for pid in part_ids(text, args.part):
        s, e = measure_span(text, pid, args.measure)
        m = ET.fromstring(text[s:e])
        items, _ = timed_items(m)
        if args.before_note:
            onsets = sorted({o for o, el in items if el.tag == "note"
                             and el.find("chord") is None and el.find("grace") is None})
            if not 1 <= args.before_note <= len(onsets):
                sys.exit(f"{pid} m{args.measure}: only {len(onsets)} note positions")
            at = onsets[args.before_note - 1]
        else:
            at = at_q * divisions_at(text, pid, args.measure)
            if at.denominator != 1:
                sys.exit(f"{pid}: --at {args.at} is not a whole number of divisions")
            at = int(at)
        first, second = [], []
        side_of_onset = {}
        for onset, el in items:
            if el.tag == "barline" and el.get("location") == "right":
                second.append((0, el))
            elif el.tag in ("attributes", "print") or (el.tag == "barline" and onset == 0):
                first.append((onset, el))
            elif onset < at or (el.tag == "note" and el.find("chord") is not None
                               and side_of_onset.get(onset) == "first"):
                if el.tag == "note" and el.find("grace") is None and el.find("chord") is None \
                        and onset + int(el.findtext("duration") or 0) > at:
                    print(f"{pid} m{args.measure}: note at {onset} crosses the split; "
                          "left in the first measure, fix it by hand", file=sys.stderr)
                side_of_onset[onset] = "first"
                first.append((onset, el))
            else:
                second.append((onset - at, el))
        attrib = dict(m.attrib)
        attrib.pop("implicit", None)
        a = rebuild_measure(dict(m.attrib), first)
        b = rebuild_measure(dict(attrib, number=f"{args.measure}X"), second)
        text = text[:s] + measure_xml(a) + measure_xml(b) + text[e:]
    write_checked(args, renumber_text(text))


def cmd_merge(args):
    text = read_text(args.score)
    for pid in part_ids(text, args.part):
        s, e = measure_span(text, pid, args.measure)
        m1 = ET.fromstring(text[s:e])
        nxt = re.compile(r"<measure(?=[\s>])[^>]*>").search(text, e, part_span(text, pid)[1])
        if not nxt:
            sys.exit(f"{pid} m{args.measure}: no next measure to merge")
        number = re.search(r'number="([^"]+)"', nxt.group()).group(1)
        s2, e2 = measure_span(text, pid, number)
        m2 = ET.fromstring(text[s2:e2])
        items1, end1 = timed_items(m1)
        items2, _ = timed_items(m2)
        items = [(o, el) for o, el in items1 if not (el.tag == "barline" and el.get("location") == "right")]
        for o, el in items2:
            if el.tag == "print" or (el.tag == "barline" and el.get("location") == "left"):
                continue
            items.append((o + end1, el))
        text = text[:s] + measure_xml(rebuild_measure(dict(m1.attrib), items)) + text[e2:]
    write_checked(args, renumber_text(text))


def staff_count(text, pid):
    p0, p1 = part_span(text, pid)
    found = [int(x) for x in re.findall(r"<staves>(\d+)</staves>", text[p0:p1])]
    return max(found + [1])


def measure_spans(text, pid):
    """[(start, end, number)] of the <measure> elements of a part, in order."""
    p0, p1 = part_span(text, pid)
    out = []
    for m in re.compile(r"<measure(?=[\s>])[^>]*>").finditer(text, p0, p1):
        number = re.search(r'number="([^"]*)"', m.group()).group(1)
        end = text.index("</measure>", m.end()) + len("</measure>")
        start = text.rfind("\n", 0, m.start()) + 1
        if text[start:m.start()].strip():
            start = m.start()
        if text[end:end + 1] == "\n":
            end += 1
        out.append((start, end, number))
    return out


def rewrite_measures(text, pid, fn):
    """Apply fn(measure element, index) to every measure of a part; fn returns
    the new element, or None to leave the measure's text untouched."""
    out, pos = [], 0
    for i, (s, e, _) in enumerate(measure_spans(text, pid)):
        new = fn(ET.fromstring(text[s:e]), i)
        if new is not None:
            out.append(text[pos:s])
            out.append(measure_xml(new))
            pos = e
    out.append(text[pos:])
    return "".join(out)


def cmd_delete_part(args):
    """Delete a whole part (an extra part the OMR invented), or one staff of a
    multi-staff part (--staff)."""
    text = read_text(args.score)
    for pid in args.part:
        part_span(text, pid)                     # exits if missing
        if args.staff:
            text = delete_staff(text, pid, args.staff)
            continue
        m = re.search(r'[ \t]*<score-part\s+id="{}"[\s\S]*?</score-part>\n?'.format(re.escape(pid)), text)
        if m:
            text = text[:m.start()] + text[m.end():]
        m = re.search(r'[ \t]*<part\s+id="{}"\s*>[\s\S]*?</part>\n?'.format(re.escape(pid)), text)
        text = text[:m.start()] + text[m.end():]
        print(f"deleted part {pid}")
    # part groups left with no part inside
    while True:
        m = re.search(r'[ \t]*<part-group\b[^>]*type="start"[^>]*(?:/>|>[\s\S]*?</part-group>)\s*'
                      r'<part-group\b[^>]*type="stop"[^>]*(?:/>|>[\s\S]*?</part-group>)\n?', text)
        if not m:
            break
        text = text[:m.start()] + text[m.end():]
    if not re.search(r"<part\s+id=", text):
        sys.exit("that would delete every part; nothing written")
    write_checked(args, text)


def delete_staff(text, pid, staff):
    nst = staff_count(text, pid)
    if nst < 2 or not 1 <= staff <= nst:
        sys.exit(f"part {pid} has {nst} staff(s); --staff {staff} cannot be deleted")
    removed = [0]

    def num_of(el, tag="staff"):
        v = el.findtext(tag)
        return int(v) if v and v.isdigit() else 1

    def fix(m, _):
        items, _ = timed_items(m)
        kept = []
        for onset, el in items:
            if el.tag in ("note", "direction", "harmony", "figured-bass"):
                n = num_of(el)
                if n == staff:
                    removed[0] += el.tag == "note"
                    continue
                if n > staff and el.find("staff") is not None:
                    el.find("staff").text = str(n - 1)
            elif el.tag == "attributes":
                st = el.find("staves")
                if st is not None:
                    left = int(st.text) - 1
                    if left > 1:
                        st.text = str(left)
                    else:
                        el.remove(st)
                for c in list(el):
                    if c.tag in ("clef", "staff-details", "measure-style", "transpose") and c.get("number"):
                        n = int(c.get("number"))
                        if n == staff:
                            el.remove(c)
                        elif n > staff:
                            c.set("number", str(n - 1))
                        if nst == 2 and c in list(el):
                            c.attrib.pop("number", None)
                if not len(el):
                    continue
            elif el.tag == "print":
                for c in list(el):
                    if c.tag == "staff-layout" and c.get("number") and int(c.get("number")) >= staff:
                        el.remove(c)
            kept.append((onset, el))
        return rebuild_measure(dict(m.attrib), kept)
    text = rewrite_measures(text, pid, fix)
    print(f"{pid}: deleted staff {staff} of {nst} ({removed[0]} notes and rests)")
    return text


def parse_time(s):
    m = re.fullmatch(r"(\d+(?:\+\d+)*)/(\d+)", s.strip())
    if not m:
        sys.exit(f"--time {s}: give it as BEATS/BEAT-TYPE, e.g. 6/8 or 3+2/8")
    return m.group(1), m.group(2)


ATTR_ORDER = ["footnote", "level", "divisions", "key", "time", "staves", "part-symbol", "instruments",
              "clef", "staff-details", "transpose", "for-part", "directive", "measure-style"]


def put_in_attributes(m, el):
    """Insert el into the measure's first <attributes> (made if needed) in schema order."""
    attrs = m.find("attributes")
    if attrs is None:
        attrs = ET.Element("attributes")
        lead = 0
        for i, c in enumerate(m):
            if c.tag == "print" or (c.tag == "barline" and c.get("location") == "left"):
                lead = i + 1
            else:
                break
        m.insert(lead, attrs)
    rank = ATTR_ORDER.index(el.tag)
    at = len(attrs)
    for i, c in enumerate(attrs):
        if c.tag in ATTR_ORDER and ATTR_ORDER.index(c.tag) > rank:
            at = i
            break
    attrs.insert(at, el)


def cmd_time(args):
    """Set the time signature of a measure range: the first measure gets it, every
    other time signature inside the range goes, and the measure after the range
    gets back the time that was in effect there (unless it is the same)."""
    text = read_text(args.score)
    beats, beat_type = parse_time(args.time)
    first, _, last = args.measures.partition("-")
    for pid in part_ids(text, args.part):
        spans = measure_spans(text, pid)
        numbers = [n for _, _, n in spans]
        if first not in numbers:
            sys.exit(f"{pid}: measure {first} not found")
        if last in ("", None):
            last_i = numbers.index(first)
        elif last == "end":
            last_i = len(numbers) - 1
        elif last in numbers:
            last_i = numbers.index(last)
        else:
            sys.exit(f"{pid}: measure {last} not found (use 'end' for the last measure)")
        first_i = numbers.index(first)
        # the time in effect at every measure, before the change
        effective, cur = [], None
        for s, e, _ in spans:
            t = ET.fromstring(text[s:e]).find("attributes/time")
            if t is not None:
                cur = t
            effective.append(cur)

        def sig(t):
            return (t.findtext("beats"), t.findtext("beat-type"), t.get("symbol")) if t is not None else None
        new = ET.Element("time")
        ET.SubElement(new, "beats").text = beats
        ET.SubElement(new, "beat-type").text = beat_type
        before = effective[first_i - 1] if first_i > 0 else None
        after = effective[last_i + 1] if last_i + 1 < len(spans) else None
        changes = []

        def fix(m, i):
            if i < first_i or i > last_i + 1:
                return None
            if i == last_i + 1:
                own = m.find("attributes/time") is not None
                if own or sig(after) == sig(new) or after is None:
                    return None
                restored = ET.fromstring(ET.tostring(after))
                put_in_attributes(m, restored)
                changes.append(f"m{m.get('number')}: back to {after.findtext('beats')}/{after.findtext('beat-type')}")
                return m
            for attrs in m.findall("attributes"):
                for t in attrs.findall("time"):
                    attrs.remove(t)
                    changes.append(f"m{m.get('number')}: removed {t.findtext('beats')}/{t.findtext('beat-type')}")
                if not len(attrs):
                    m.remove(attrs)
            if i == first_i and sig(before) != sig(new):
                put_in_attributes(m, ET.fromstring(ET.tostring(new)))
                changes.append(f"m{m.get('number')}: {beats}/{beat_type}")
            return m
        text = rewrite_measures(text, pid, fix)
        print(f"{pid}: " + ("; ".join(changes) if changes else "no change"))
    write_checked(args, text)


MARK_TAGS = {"articulations", "ornaments", "technical", "fermata", "dynamics", "arpeggiate",
             "non-arpeggiate", "other-notation", "accidental-mark"}


def cmd_graft(args):
    """Replace the notes of one staff of a measure with the notes of a measure of
    another file (the other draft), converting divisions, staff and voice numbers.
    Every voice on the target staff is replaced; the target's attributes (time and
    key signature, clef) and directions stay. Articulations, ornaments, fermatas
    and other marks of the source notes are dropped unless with_notations."""
    text = read_text(args.score)
    nst = staff_count(text, args.part)
    if nst > 1 and not args.staff:
        sys.exit(f"part {args.part} has {nst} staves: give --staff")
    staff = args.staff or 1
    s, e = measure_span(text, args.part, args.measure)
    m = ET.fromstring(text[s:e])
    div_t = divisions_at(text, args.part, args.measure)
    src = read_text(args.source)
    ss, se = measure_span(src, args.from_part, args.from_measure)
    div_s = divisions_at(src, args.from_part, args.from_measure)
    factor = Fraction(div_t, div_s)

    def on_staff(el, n):
        return int(el.findtext("staff") or 1) == n

    items, _ = timed_items(m)
    keep = [(o, el) for o, el in items
            if not (el.tag == "note" and (nst == 1 or on_staff(el, staff)))]
    replaced = sum(1 for _, el in items if el.tag == "note") - sum(1 for _, el in keep if el.tag == "note")
    used = {el.findtext("voice") for _, el in keep if el.tag == "note"}
    src_items, _ = timed_items(ET.fromstring(src[ss:se]))
    voices, grafted = {}, []
    dropped = [0]
    for o, el in src_items:
        if el.tag != "note" or (args.from_staff and not on_staff(el, args.from_staff)):
            continue
        onset, d = o * factor, int(el.findtext("duration") or 0) * factor
        if onset.denominator != 1 or d.denominator != 1:
            sys.exit(f"divisions {div_s} -> {div_t}: durations do not convert exactly; "
                     f"set <divisions> of {args.part} to a multiple of {div_s} first")
        if el.find("duration") is not None:
            el.find("duration").text = str(d)
        v = el.findtext("voice") or "1"
        if v not in voices:
            n = 1 + 4 * (staff - 1) if nst > 1 else 1
            while str(n) in used or str(n) in voices.values():
                n += 1
            voices[v] = str(n)
        nt = el.find("notations")
        if nt is not None and not args.with_notations:
            for c in list(nt):
                if c.tag in MARK_TAGS:
                    nt.remove(c)
                    dropped[0] += 1
            if not len(nt):
                el.remove(nt)
        if el.find("voice") is None:
            ET.SubElement(el, "voice")
        el.find("voice").text = voices[v]
        for st in el.findall("staff"):
            el.remove(st)
        if nst > 1:
            st = ET.Element("staff")
            st.text = str(staff)
            later = [i for i, c in enumerate(el) if c.tag in ("beam", "notations", "lyric", "play", "listen")]
            el.insert(later[0] if later else len(el), st)
        grafted.append((int(onset), el))
    tail = next((i for i, (_, el) in enumerate(keep)
                 if el.tag == "barline" and el.get("location") == "right"), len(keep))
    items = keep[:tail] + grafted + keep[tail:]
    text = text[:s] + measure_xml(rebuild_measure(dict(m.attrib), items)) + text[e:]
    print(f"{args.part} m{args.measure}" + (f" staff {staff}" if nst > 1 else "")
          + f": {len(grafted)} note(s) from {args.from_part} m{args.from_measure}"
          + (f" staff {args.from_staff}" if args.from_staff else "")
          + (f" (divisions {div_s} -> {div_t})" if div_s != div_t else "")
          + f"; replaced every voice of the target staff ({replaced} note(s))"
          + (f"; dropped {dropped[0]} articulation/ornament mark(s) of the source (--with-notations keeps them)"
             if dropped[0] else "")
          + "; the time signature, clef changes, directions and ties into the neighbouring measures "
            "are not changed or copied")
    write_checked(args, text)


# ---------------------------------------------------------------- main

def main():
    if hasattr(signal, "SIGPIPE"):
        signal.signal(signal.SIGPIPE, signal.SIG_DFL)  # quiet under "| head"
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("summary", help="compact per-measure listing of a MusicXML file")
    p.add_argument("score")
    p.add_argument("--part")
    p.add_argument("--measures", help="e.g. 3-8")
    p.add_argument("--system", type=int, help="only the measures of system N (the S<n> labels)")
    p.set_defaults(func=cmd_summary)

    p = sub.add_parser("pages", help="contact sheet of a PDF's pages (to find a part or movement)")
    p.add_argument("pdf")
    p.add_argument("out")
    p.add_argument("--dpi", type=int, default=30)
    p.add_argument("--cols", type=int, default=8)
    p.set_defaults(func=cmd_pages)

    p = sub.add_parser("systems", help="measures per system; with --printed, compare with the measure "
                                       "numbers printed at the start of each system")
    p.add_argument("score")
    p.add_argument("--part")
    p.add_argument("--printed", help="first printed measure number of each system, in order "
                                     "(e.g. 0,5,10,16; 0 or 1 for the first system)")
    p.add_argument("--last", type=int, help="number of the last measure of the last system")
    p.set_defaults(func=cmd_systems)

    p = sub.add_parser("check", help="report measures whose voices do not fill the time signature, "
                                     "dangling ties, part measure count mismatches")
    p.add_argument("score")
    p.set_defaults(func=cmd_check)

    p = sub.add_parser("diff", help="compare two drafts bar by bar and staff by staff (onset, pitch and "
                                    "duration of the sounding notes) and list the bars that differ")
    p.add_argument("a", help="first MusicXML (A), e.g. the LEGATO draft")
    p.add_argument("b", help="second MusicXML (B), e.g. the Audiveris draft")
    p.add_argument("--brief", action="store_true", help="only the lists of differing bars")
    p.set_defaults(func=cmd_diff)

    p = sub.add_parser("crops", help="crop the original page images per system (and per N measures) "
                                     "using audiveris-native --debug output")
    p.add_argument("debug", help="the --debug directory")
    p.add_argument("out", help="output directory for the crops")
    p.add_argument("images", nargs="+", help="original page images, in page order")
    p.add_argument("--split", type=int, default=2, help="measures per zoomed crop (0: none, default 2)")
    p.add_argument("--pad", type=float, default=6, help="margin above/below the system in interlines")
    p.add_argument("--upscale", type=int, default=0, help="zoom factor for measure crops (default: auto)")
    p.set_defaults(func=cmd_crops)

    p = sub.add_parser("zoom", help="per-system and per-N-measure views from system images "
                                    "(LEGATO's systems/NNN.png), split at barlines found in the image")
    p.add_argument("systems", help="directory of system images 001.png, 002.png, ... in reading order")
    p.add_argument("out", help="output directory (S01.png, S01-1-2.png, ..., index.json)")
    p.add_argument("--split", type=int, default=2, help="measures per zoomed crop (0: none, default 2)")
    p.add_argument("--pad", type=float, default=6, help="margin above/below the staves in interlines")
    p.add_argument("--upscale", type=int, default=0, help="zoom factor for measure crops (default: auto)")
    p.add_argument("--score", help="the draft MusicXML: compare the measures found per system with it; "
                                   "where they disagree, cut equal overlapping slices instead")
    p.add_argument("--grid", choices=sorted(CLEF_BOTTOM), help="label the lines, spaces and ledger lines of "
                   "the crops with pitch names for this clef (for reading ledger lines)")
    p.set_defaults(func=cmd_zoom)

    p = sub.add_parser("extract", help="print the raw <measure> XML of a measure range")
    p.add_argument("score")
    p.add_argument("--measures", required=True)
    p.add_argument("--part")
    p.set_defaults(func=cmd_extract)

    for name, helptext in (("replace", "replace one measure with the <measure> element(s) of FRAGMENT"),
                           ("insert", "insert the <measure> element(s) of FRAGMENT after a measure"),
                           ("delete", "delete one measure")):
        p = sub.add_parser(name, help=helptext)
        p.add_argument("score")
        p.add_argument("--part", required=True)
        if name == "insert":
            p.add_argument("--after", required=True)
        else:
            p.add_argument("--measure", required=True)
        if name != "delete":
            p.add_argument("fragment", help="file with <measure> element(s), or - for stdin")
        p.add_argument("-o", "--output", help="write here instead of overwriting SCORE")
        p.set_defaults(func={"replace": cmd_replace, "insert": cmd_insert, "delete": cmd_delete}[name])

    p = sub.add_parser("delete-part", help="delete a whole part (one the OMR invented), or with --staff one "
                                           "staff of a multi-staff part")
    p.add_argument("score")
    p.add_argument("--part", required=True, action="append", help="part id; repeat for several parts")
    p.add_argument("--staff", type=int, help="delete only this staff of the part")
    p.add_argument("-o", "--output")
    p.set_defaults(func=cmd_delete_part)

    p = sub.add_parser("time", help="set the time signature of a measure range: removes the other time "
                                    "signatures inside it and restores the previous one after it")
    p.add_argument("score")
    p.add_argument("--measures", required=True, help="e.g. 110 (one measure), 111-131, 111-end")
    p.add_argument("--time", required=True, help="e.g. 6/8, 3/8, 3+2/8")
    p.add_argument("--part", help="only this part (default: all parts)")
    p.add_argument("-o", "--output")
    p.set_defaults(func=cmd_time)

    p = sub.add_parser("graft", help="replace the notes of one measure (every voice of one staff of it with "
                                     "--staff) with those of a measure of another draft, converting divisions, "
                                     "staff and voice numbers; the time signature is left as it is")
    p.add_argument("score")
    p.add_argument("--part", required=True)
    p.add_argument("--measure", required=True)
    p.add_argument("--staff", type=int, help="staff of a multi-staff part to replace (required there)")
    p.add_argument("source", help="the other MusicXML (e.g. the Audiveris draft)")
    p.add_argument("--from-part", required=True)
    p.add_argument("--from-measure", required=True)
    p.add_argument("--from-staff", type=int, help="take only this staff of a multi-staff source part")
    p.add_argument("--with-notations", action="store_true", help="also copy the source notes' articulations, "
                   "ornaments, fermatas and other marks (default: dropped; ties, slurs and tuplets are kept)")
    p.add_argument("-o", "--output")
    p.set_defaults(func=cmd_graft)

    p = sub.add_parser("split", help="split a measure in two at a position (barline missed by the OMR); "
                                     "all parts unless --part, then renumber")
    p.add_argument("score")
    p.add_argument("--measure", required=True)
    where = p.add_mutually_exclusive_group(required=True)
    where.add_argument("--at", help="split position in quarter notes from the measure start, e.g. 2 or 3/2")
    where.add_argument("--before-note", type=int, help="split before the N-th note/rest position (1-based, "
                       "in time order; use when the OMR durations are wrong)")
    p.add_argument("--part")
    p.add_argument("-o", "--output")
    p.set_defaults(func=cmd_split)

    p = sub.add_parser("merge", help="merge a measure with the next one (extra barline read by the OMR); "
                                     "all parts unless --part, then renumber")
    p.add_argument("score")
    p.add_argument("--measure", required=True)
    p.add_argument("--part")
    p.add_argument("-o", "--output")
    p.set_defaults(func=cmd_merge)

    p = sub.add_parser("renumber", help="renumber the measures of every part consecutively")
    p.add_argument("score")
    p.add_argument("-o", "--output")
    p.set_defaults(func=cmd_renumber)

    args = ap.parse_args()
    sys.exit(args.func(args) or 0)


if __name__ == "__main__":
    main()
