#!/usr/bin/env python3
"""Self-checks for scripts/scoretool.py and scripts/legato_draft.py (standard library;
the zoom checks need Pillow and are skipped without it).

    python3 skills/score-transcription/tests/test_scripts.py

Set ELGAR_WORK to a work folder holding legato/draft.musicxml, omr.musicxml and
score.musicxml to also run the two diff cases on the real files they came from.
"""
import os
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.join(HERE, "..", "scripts")
sys.path.insert(0, SCRIPTS)
import legato_draft  # noqa: E402
import scoretool  # noqa: E402

TOOL = os.path.join(SCRIPTS, "scoretool.py")


def note(step, octave, dur=2, typ="quarter", staff=None, voice=1):
    st = f"<staff>{staff}</staff>" if staff else ""
    return (f"<note><pitch><step>{step}</step><octave>{octave}</octave></pitch>"
            f"<duration>{dur}</duration><voice>{voice}</voice><type>{typ}</type>{st}</note>")


def measure(n, body, attrs=""):
    return f'<measure number="{n}">{attrs}{body}</measure>'


def score(parts):
    """parts: {id: [measure xml, ...]} -> MusicXML text."""
    plist = "".join(f'<score-part id="{p}"><part-name>{p}</part-name></score-part>' for p in parts)
    body = "".join(f'<part id="{p}">\n' + "\n".join(ms) + "\n</part>" for p, ms in parts.items())
    return f'<?xml version="1.0"?>\n<score-partwise version="4.0"><part-list>{plist}</part-list>\n{body}\n</score-partwise>\n'


ATTR = "<attributes><divisions>2</divisions><time><beats>2</beats><beat-type>4</beat-type></time></attributes>"


def simple_part(n, steps="CDEFGAB"):
    return [measure(i + 1, note(steps[i % 7], 4) + note(steps[(i + 2) % 7], 4), ATTR if i == 0 else "")
            for i in range(n)]


class Tmp:
    def __init__(self):
        self.dir = tempfile.mkdtemp()

    def write(self, name, text):
        path = os.path.join(self.dir, name)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        return path


def run(*argv):
    r = subprocess.run([sys.executable, TOOL, *argv], capture_output=True, text=True)
    return r.returncode, r.stdout + r.stderr


class Diff(unittest.TestCase):
    def test_second_staff_shorter_in_b(self):
        # legato/draft.musicxml vs omr.musicxml on the Elgar scan: A 3 staves (131, 130, 130 bars),
        # B 2 staves (123, 61): the second pair has far fewer bars in B
        t = Tmp()
        a = t.write("a.xml", score({"P1": simple_part(12), "P6": simple_part(11, "EFGABCD"),
                                    "P7": simple_part(11, "GABCDEF")}))
        b = t.write("b.xml", score({"P1": simple_part(10), "P2": simple_part(5, "EFGABCD")}))
        code, out = run("diff", a, b)
        self.assertEqual(code, 0, out)
        self.assertIn("bars that differ in any staff", out)
        self.assertIn("fewer than", out)

    def test_second_staff_shorter_in_a(self):
        # omr.musicxml vs score.musicxml: A 2 staves (123, 61), B 1 part of 2 staves (137, 137)
        t = Tmp()
        a = t.write("a.xml", score({"P1": simple_part(9), "P2": simple_part(4, "EFGABCD")}))
        two = [measure(i + 1, note("CDEFGAB"[i % 7], 4, staff=1) + note("CDEFGAB"[(i + 2) % 7], 4, staff=1)
                       + "<backup><duration>4</duration></backup>"
                       + note("EFGABCD"[i % 7], 4, staff=2, voice=5) + note("EFGABCD"[(i + 2) % 7], 4, staff=2, voice=5),
                       ATTR.replace("</divisions>", "</divisions><staves>2</staves>") if i == 0 else "")
               for i in range(11)]
        b = t.write("b.xml", score({"P1": two}))
        code, out = run("diff", a, b, "--brief")
        self.assertEqual(code, 0, out)
        self.assertIn("bars that differ in any staff", out)

    @unittest.skipUnless(os.environ.get("ELGAR_WORK"), "ELGAR_WORK not set")
    def test_elgar_files(self):
        w = os.environ["ELGAR_WORK"]
        for a, b in (("legato/draft.musicxml", "omr.musicxml"), ("omr.musicxml", "score.musicxml")):
            code, out = run("diff", os.path.join(w, a), os.path.join(w, b), "--brief")
            self.assertEqual(code, 0, out)
            self.assertIn("bars that differ in any staff", out)


class Editing(unittest.TestCase):
    def test_delete_part(self):
        t = Tmp()
        text = score({"P1": simple_part(3), "P6": simple_part(3), "P7": simple_part(3)})
        text = text.replace('<score-part id="P6">', '<part-group number="1" type="start"/><score-part id="P6">')
        text = text.replace('</part-list>', '<part-group number="1" type="stop"/></part-list>')
        path = t.write("s.xml", text)
        code, out = run("delete-part", path, "--part", "P6", "--part", "P7")
        self.assertEqual(code, 0, out)
        root = ET.parse(path).getroot()
        self.assertEqual([p.get("id") for p in root.findall("part")], ["P1"])
        self.assertEqual(root.findall("part-list/part-group"), [])

    def test_delete_staff(self):
        t = Tmp()
        attrs = ("<attributes><divisions>2</divisions><time><beats>2</beats><beat-type>4</beat-type></time>"
                 "<staves>2</staves><clef number=\"1\"><sign>G</sign><line>2</line></clef>"
                 "<clef number=\"2\"><sign>F</sign><line>4</line></clef></attributes>")
        ms = [measure(i + 1, note("C", 5, staff=1) + note("D", 5, staff=1) + "<backup><duration>4</duration></backup>"
                      + note("C", 3, 4, "half", staff=2, voice=5), attrs if i == 0 else "") for i in range(2)]
        path = t.write("s.xml", score({"P1": ms}))
        code, out = run("delete-part", path, "--part", "P1", "--staff", "1")
        self.assertEqual(code, 0, out)
        root = ET.parse(path).getroot()
        self.assertIsNone(root.find(".//staves"))
        notes = root.findall(".//note")
        self.assertEqual([n.findtext("pitch/step") + n.findtext("staff") for n in notes], ["C1", "C1"])
        self.assertEqual(root.findall(".//backup"), [])
        self.assertEqual([c.findtext("sign") for c in root.iter("clef")], ["F"])
        self.assertEqual(run("check", path)[0], 0)

    def test_time_range(self):
        t = Tmp()
        ms = simple_part(6)
        # the OMR read 3/4 from m4 on; m2 should be 1/4
        ms[3] = ms[3].replace('<measure number="4">', '<measure number="4"><attributes><time><beats>3</beats>'
                              '<beat-type>4</beat-type></time></attributes>')
        path = t.write("s.xml", score({"P1": ms}))
        self.assertEqual(run("time", path, "--measures", "4-end", "--time", "2/4")[0], 0)
        self.assertEqual(run("time", path, "--measures", "2", "--time", "1/4")[0], 0)
        times = {}
        for m in ET.parse(path).getroot().iter("measure"):
            tm = m.find("attributes/time")
            if tm is not None:
                times[m.get("number")] = tm.findtext("beats") + "/" + tm.findtext("beat-type")
        self.assertEqual(times, {"1": "2/4", "2": "1/4", "3": "2/4"})

    def test_graft_drops_marks(self):
        t = Tmp()
        target = t.write("t.xml", score({"P1": simple_part(2)}))
        marked = note("G", 4).replace("</type>", "</type><notations><articulations><tenuto/></articulations>"
                                                  "<tied type=\"start\"/></notations>")
        src = t.write("s.xml", score({"P1": [measure(1, marked + note("A", 4), ATTR)]}))
        run("graft", target, "--part", "P1", "--measure", "2", src, "--from-part", "P1", "--from-measure", "1")
        m2 = ET.parse(target).getroot().find("part/measure[@number='2']")
        self.assertIsNone(m2.find(".//articulations"))
        self.assertIsNotNone(m2.find(".//tied"))
        run("graft", target, "--part", "P1", "--measure", "2", src, "--from-part", "P1", "--from-measure", "1",
            "--with-notations")
        m2 = ET.parse(target).getroot().find("part/measure[@number='2']")
        self.assertIsNotNone(m2.find(".//articulations/tenuto"))


class LegatoAbc(unittest.TestCase):
    ABC = ("X:1\nT:Serenade\n%%score ( 1 2 3 4 5 { ( 6 8 ) | ( 7 10 ) }\n:Violine I\nL:1/8\nM:6/8\nK:G\n"
           + "".join(f"V:{v} treble\n" for v in (1, 2, 3, 4, 5, 6, 8, 7)) + "V:1\nz6 |\n")

    def test_score_line(self):
        _, old, new = legato_draft.repair_score_line(self.ABC)
        self.assertEqual(new, "%%score ( 1 2 3 4 5 ) { ( 6 8 ) | ( 7 ) }")
        self.assertIsNone(legato_draft.repair_score_line("%%score 1 2 { 3 | 4 }\nV:1\nV:2\nV:3\nV:4\n")[1])

    def test_header_junk(self):
        text, removed = legato_draft.clean_header(self.ABC)
        self.assertEqual(removed, [":Violine I"])
        self.assertNotIn("\n:Violine", text)
        self.assertIn("\nV:1\nz6 |", text)          # music after K: untouched


try:
    from PIL import Image, ImageDraw
except ImportError:
    Image = None


@unittest.skipUnless(Image, "Pillow not installed")
class Zoom(unittest.TestCase):
    def system(self, bars, skew=6, multirest_at=None):
        """A one-staff system image, rotated by skew px over its width, with
        barlines at the given x positions, stems that cross the whole staff and
        a rehearsal letter over a barline."""
        w, h, top, inter = 2400, 300, 110, 20
        im = Image.new("L", (w, h), 255)
        d = ImageDraw.Draw(im)
        for k in range(5):
            d.line([(150, top + k * inter), (2300, top + k * inter)], fill=0, width=3)
        for x in bars + [2297]:
            d.line([(x, top), (x, top + 4 * inter)], fill=0, width=6)
        d.text((bars[1] - 5, top - 30), "A", fill=0)
        for x in range(260, 2250, 140):
            if all(abs(x - b) > 40 for b in bars):
                d.ellipse([x, top + 4 * inter + 10, x + 26, top + 4 * inter + 30], fill=0)     # head below
                d.line([(x + 24, top + 4 * inter + 20), (x + 24, top - 15)], fill=0, width=3)  # stem up
        return im.rotate(-skew * 57.3 / w, resample=Image.NEAREST, fillcolor=255)

    def run_zoom(self, img, draft_bars=None):
        t = Tmp()
        sys_dir = os.path.join(t.dir, "systems")
        os.makedirs(sys_dir)
        img.save(os.path.join(sys_dir, "001.png"))
        argv = ["zoom", sys_dir, os.path.join(t.dir, "out")]
        if draft_bars:
            ms = simple_part(draft_bars)
            argv += ["--score", t.write("d.xml", score({"P1": ms}))]
        code, out = run(*argv)
        self.assertEqual(code, 0, out)
        return out, sorted(os.listdir(os.path.join(t.dir, "out")))

    def test_skewed_staff(self):
        out, files = self.run_zoom(self.system([600, 1000, 1500, 1900]), draft_bars=5)
        self.assertIn("5 measures detected", out)
        self.assertIn("S01-5-5.png", files)

    def test_disagreement_gives_approximate_slices(self):
        out, files = self.run_zoom(self.system([600, 1000, 1500, 1900]), draft_bars=6)
        self.assertIn("draft has 6", out)
        self.assertFalse([f for f in files if f.startswith("S01-") and "approx" not in f])
        self.assertIn("S01-approx-1of3.png", files)

    def test_no_staff(self):
        img = Image.new("L", (1200, 200), 255)
        out, files = self.run_zoom(img, draft_bars=4)
        self.assertIn("no staves found", out)
        self.assertIn("S01-approx-1of2.png", files)


if __name__ == "__main__":
    unittest.main()
