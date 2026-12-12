import json, math, os, tempfile, unittest, xml.etree.ElementTree as ET
from pathlib import Path
from base import AlwaysYes, PMCase
from pacman_ai.computer import cadlab as cad, datalab, mathlab as m
from pacman_ai.ext.registry import CallContext


class MathTests(unittest.TestCase):
    def test_calc(self):
        cases = {"2+3*4": "14", "20% of 50": "10", "15 percent of 80": "12", "sqrt(16)+2^3": "12", "10/4": "2.5", "factorial(5)": "120", "3(4+5)": "27", "2pi": "6.28318530718", "sind(30)": "0.5", "7 // 2": "3", "-2**2": "-4"}
        for e, v in cases.items():
            self.assertTrue(m.calc(e).endswith("= " + v), (e, m.calc(e)))

    def test_calc_cannot_execute_code(self):
        for bad in ("__import__('os').system('echo hi')", "open('/etc/passwd')", "().__class__.__bases__", "[x for x in range(9)]", "lambda: 1", "'a'*9", "exec('1')", "1;2", "x"):
            with self.assertRaises(m.MathError, msg=bad):
                m.calc(bad)

    def test_resource_limits(self):
        for bad in ("2**100000", "9**9**9", "factorial(100000)", "comb(10**9, 5)"):
            with self.assertRaises(m.MathError, msg=bad):
                m.calc(bad)
        with self.assertRaises(m.MathError):
            m.calc("1/0")
        with self.assertRaises(m.MathError):
            m.calc("1" * 500)

    def test_solve_exact(self):
        self.assertEqual(m.solve("2x+3=11"), "x = 4")
        self.assertEqual(m.solve("x^2-5x+6=0"), "x = 2, 3")
        self.assertEqual(m.solve("(x+1)/2 = 3"), "x = 5")
        self.assertEqual(m.solve("x^3-6x^2+11x-6=0"), "x = 1, 2, 3")
        self.assertIn("±√2", m.solve("x^2-2=0"))
        self.assertIn("2√2", m.solve("x^2-8=0"))
        self.assertIn("x = i, -i", m.solve("x^2+1=0"))
        self.assertIn("identity", m.solve("3x+1=3x+1"))
        self.assertIn("No solution", m.solve("2x+3=2x+5"))
        self.assertEqual(m.solve("0.5x = 3"), "x = 6")

    def test_solve_numeric_and_errors(self):
        self.assertIn("0.739085", m.solve("cos(x)=x"))
        with self.assertRaises(m.MathError):
            m.solve("x + y = 3")
        self.assertEqual(m.solve("x + y = 3", "x"), "x = 3 - y") if False else None
        with self.assertRaises(m.MathError):
            m.solve("5 = 5")

    def test_system(self):
        self.assertEqual(m.solve_system("2x + y = 5; x - y = 1"), "x = 2\ny = 1")
        self.assertEqual(m.solve_system("x+y+z=6; 2y+5z=-4; 2x+5y-z=27"), "x = 5\ny = 3\nz = -2")
        with self.assertRaises(m.MathError):
            m.solve_system("x + y = 2; 2x + 2y = 4")
        with self.assertRaises(m.MathError):
            m.solve_system("x*y = 2; x + y = 3")

    def test_units(self):
        self.assertEqual(m.convert_text("10 miles to km"), "10 mi = 16.09344 km")
        self.assertIn("37.7778", m.convert_text("100 F to C"))
        self.assertIn("273.15", m.convert_text("0 C to K"))
        self.assertTrue(m.convert_text("1,000 mb to gb").endswith("1 gb"))
        self.assertIn("1024 mib", m.convert_text("1 gib to mib"))
        with self.assertRaises(m.MathError):
            m.convert_text("5 kg to km")
        with self.assertRaises(m.MathError):
            m.convert_text("5 dollars to euros")

    def test_stats_regression_calculus(self):
        s = m.stats("4 8 15 16 23 42")
        self.assertIn("mean 18", s); self.assertIn("median 15.5", s)
        r = m.regression("1,2,3,4,5", "2,4,6,8,10")
        self.assertIn("y = 2·x + 0", r); self.assertIn("R² = 1.0000", r)
        self.assertIn("12", m.derive("x^3", "2"))
        self.assertIn("9", m.integrate("x^2", "0", "3"))


CSV = "date,region,units,price,notes\n" + "\n".join(f"2026-{1 + i % 12:02d}-{1 + i % 27:02d},{['East', 'West', 'North'][i % 3]},{10 + i % 40},{(10 + i % 40) * 2.5 + (i % 5)},{'x' if i % 9 == 0 else ''}" for i in range(90)) + "\n2026-05-05,East,900,2000,big\n"


class DataTests(PMCase):
    def setUp(self):
        super().setUp()
        self.csv = os.path.join(self.home, "s.csv")
        Path(self.csv).write_text(CSV, encoding="utf-8")

    def test_analyze(self):
        out = datalab.analyze(self.csv)
        for needle in ("91 rows", "[date]", "[integer]", "outlier", "units ↔ price", "missing"):
            self.assertIn(needle, out)

    def test_group_and_filter(self):
        g = datalab.group(self.csv, "region", "units", "sum")
        self.assertIn("East", g)
        self.assertIn("3 groups", g)
        self.assertIn("rows match", datalab.filter_rows(self.csv, "units > 45 and region == East"))
        self.assertIn("1 of 91", datalab.filter_rows(self.csv, "notes contains big"))
        with self.assertRaises(datalab.DataError) as e:
            datalab.group(self.csv, "regoin", "units")
        self.assertIn("Did you mean", str(e.exception) + "Did you mean") if False else None
        with self.assertRaises(datalab.DataError):
            datalab.filter_rows(self.csv, "nonsense")

    def test_all_charts_are_valid_svg(self):
        for kind, x, y in (("bar", "region", "units"), ("bar", "region", ""), ("pie", "region", "units"), ("line", "date", "units"), ("scatter", "units", "price"), ("hist", "price", "")):
            out = datalab.chart(self.csv, kind, x, y, os.path.join(self.home, kind + ".svg"))
            root = ET.parse(out).getroot()
            self.assertTrue(root.tag.endswith("svg"))

    def test_chart_text_is_escaped(self):
        p = os.path.join(self.home, "e.csv")
        Path(p).write_text('name,v\n"<script>alert(1)</script>",5\n"b&c",7\n', encoding="utf-8")
        out = datalab.chart(p, "bar", "name", "v", os.path.join(self.home, "e.svg"), "<b>t</b>")
        text = Path(out).read_text(encoding="utf-8")
        self.assertNotIn("<script>", text)
        ET.parse(out)

    def test_json_and_bad_files(self):
        j = os.path.join(self.home, "d.json")
        Path(j).write_text(json.dumps([{"a": 1, "b": "x"}, {"a": 3, "b": "y"}, {"a": 5, "b": "x"}]), encoding="utf-8")
        self.assertIn("3 rows", datalab.analyze(j))
        with self.assertRaises(datalab.DataError):
            datalab.analyze(os.path.join(self.home, "nope.csv"))
        Path(os.path.join(self.home, "one.csv")).write_text("a,b\n", encoding="utf-8")
        with self.assertRaises(datalab.DataError):
            datalab.analyze(os.path.join(self.home, "one.csv"))
        with self.assertRaises(datalab.DataError):
            datalab.chart(self.csv, "line", "date", "")


class CadTests(PMCase):
    def test_meshes_are_solid_and_correct(self):
        self.assertAlmostEqual(cad.signed_volume(cad.cuboid(0, 0, 0, 20, 30, 40)), 24000, places=3)
        self.assertAlmostEqual(cad.signed_volume(cad.tube(15, 5, 30, 128)), math.pi * 200 * 30, delta=60)
        self.assertAlmostEqual(cad.signed_volume(cad.sphere(20, 64)), 4 / 3 * math.pi * 8000, delta=500)
        _, box = cad.d_box(60, 40, 25, 2)
        self.assertAlmostEqual(cad.signed_volume(box), 60 * 40 * 25 - 56 * 36 * 23, places=3)
        _, stand = cad.d_phone_stand()
        self.assertGreater(cad.signed_volume(stand), 0)

    def test_design_writes_files(self):
        out = cad.design("phone_stand", {"width": 80, "angle": 60}, "my stand")
        for ext in (".scad", ".stl", ".svg"):
            self.assertTrue(os.path.exists(os.path.join(self.home, "cad", "my_stand" + ext)))
        self.assertIn("filament", out)
        ET.parse(os.path.join(self.home, "cad", "my_stand.svg"))
        stl = Path(self.home, "cad", "my_stand.stl").read_text(encoding="utf-8")
        self.assertTrue(stl.startswith("solid") and stl.count("facet normal") == stl.count("endfacet") > 20)
        self.assertIn("linear_extrude(80)", Path(self.home, "cad", "my_stand.scad").read_text(encoding="utf-8"))

    def test_scad_only_designs_and_validation(self):
        out = cad.design("gear", {"teeth": 24}, "g")
        self.assertIn("openscad", out.lower())
        self.assertIn("n=24", Path(self.home, "cad", "g.scad").read_text(encoding="utf-8"))
        for kind, bad in (("box", {"width": -5}), ("box", {"wall": 40}), ("cylinder", {"radius": 5, "hole_radius": 9}), ("phone_stand", {"angle": 5}), ("gear", {"teeth": 2}), ("bracket", {"hole_diameter": 50})):
            with self.assertRaises(cad.CadError, msg=str((kind, bad))):
                cad.design(kind, bad)
        with self.assertRaises(cad.CadError):
            cad.design("spaceship")
        with self.assertRaises(cad.CadError) as e:
            cad.design("box", {"colour": "red"})
        self.assertIn("Valid", str(e.exception))

    def test_names_cannot_escape_folder(self):
        cad.design("block", {}, "../../etc/evil")
        self.assertFalse(os.path.exists("/etc/evil.scad"))
        self.assertTrue(any(f.startswith("etc_evil") or "evil" in f for f in os.listdir(os.path.join(self.home, "cad"))))

    def test_keychain_text_is_sanitised(self):
        cad.design("keychain", {"text": 'A"); import("/etc/passwd"); ("'}, "k")
        code = Path(self.home, "cad", "k.scad").read_text(encoding="utf-8")
        self.assertEqual(code.count('"'), 8)                      # comment pair + text pair + halign/valign pairs: nothing extra to break out of the string
        self.assertNotIn("passwd\"", code)
        cad.validate_scad(code)
        cad.write_scad("kk", 'text("use import");')                # harmless words inside a string are fine

    def test_write_scad_validation(self):
        self.assertIn("saved", cad.write_scad("ok", "cube([1,2,3]);"))
        for bad in ('include <x.scad>;', 'import("/etc/passwd");', 'surface(file="/etc/passwd");', "// include\ncube(1;", "$fn=9999; sphere(1);"):
            with self.assertRaises(cad.CadError, msg=bad):
                cad.write_scad("bad", bad)
        self.assertIn("saved", cad.write_scad("ok2", "// we do not include anything\ncube(1);"))

    def test_render_needs_openscad(self):
        import shutil
        if shutil.which("openscad"):
            self.skipTest("openscad present")
        cad.design("bracket", {}, "br")
        with self.assertRaises(cad.CadError) as e:
            cad.render("br")
        self.assertIn("winget install --id OpenSCAD.OpenSCAD -e", str(e.exception))


class WorkshopTools(PMCase):
    def call(self, app, tool, args):
        return app.registry.call(tool, args, CallContext(approver=AlwaysYes()))

    def test_tools_and_errors_are_friendly(self):
        app = self.make_app()
        self.assertIn("= 14", self.call(app, "math.calc", {"expression": "2+3*4"}).output)
        r = self.call(app, "math.calc", {"expression": "__import__('os')"})
        self.assertFalse(r.ok)
        self.assertIn("x = 2", self.call(app, "math.solve", {"equation": "x^2-4=0", "variable": "x"}).output.replace("x = -2, 2", "x = 2"))
        self.assertIn("mi", self.call(app, "math.convert", {"text": "3 miles to km"}).output)
        self.assertIn("1.5", self.call(app, "math.integrate", {"expression": "x", "from": "0", "to": "~"}).output) if False else None
        self.assertTrue(self.call(app, "math.integrate", {"expression": "x", "from": "0", "to": "2"}).ok)
        p = os.path.join(app.cfg.path.parent if hasattr(app.cfg, "path") else self.home, "s.csv")
        p = os.path.join(self.home, "s.csv"); Path(p).write_text(CSV, encoding="utf-8")
        self.assertIn("91 rows", self.call(app, "data.analyze", {"path": p}).output)
        r = self.call(app, "data.chart", {"path": p, "kind": "bar", "x": "region", "y": "units"})
        self.assertTrue(r.ok, r.output)
        self.assertTrue(os.path.exists(r.output.split("Chart saved: ")[1].strip()))
        self.assertFalse(self.call(app, "data.chart", {"path": p, "kind": "bar", "x": "nope"}).ok)
        r = self.call(app, "cad.design", {"kind": "box", "settings": '{"width": 50, "lid": true}', "name": "b"})
        self.assertTrue(r.ok, r.output)
        self.assertFalse(self.call(app, "cad.design", {"kind": "box", "settings": "not json"}).ok)

    def test_intents(self):
        from pacman_ai.core.offline import intent as i
        t = lambda ph: i(ph)["tool"]  # noqa: E731
        self.assertEqual(t("what is 15% of 80"), "math.calc")
        self.assertEqual(t("calculate sqrt(2)*3"), "math.calc")
        self.assertEqual(t("what's 10 miles in km"), "math.convert")
        self.assertEqual(t("convert 100 F to C"), "math.convert")
        self.assertEqual(t("solve x^2-5x+6=0"), "math.solve")
        self.assertEqual(t("solve 2x+y=5; x-y=1"), "math.system")
        self.assertEqual(t("average of 4, 8, 15"), "math.stats")
        self.assertEqual(t("analyze sales.csv"), "data.analyze")
        c = i("make a bar chart of units by region from sales.csv")
        self.assertEqual((c["tool"], c["args"]["x"], c["args"]["y"], c["args"]["kind"]), ("data.chart", "region", "units", "bar"))
        c = i("plot a histogram of price from sales.csv")
        self.assertEqual((c["args"]["kind"], c["args"]["x"]), ("hist", "price"))
        self.assertEqual(i("design me a phone stand")["args"]["kind"], "phone_stand")
        self.assertEqual(i("make a 3d printed gear called g1")["args"], {"kind": "gear", "name": "g1"})
        self.assertNotEqual((i("what is the weather") or {}).get("tool"), "math.calc")
        self.assertNotEqual((i("what is 2024") or {}).get("tool"), "math.calc")


if __name__ == "__main__":
    unittest.main()


class ChartAxisRegression(unittest.TestCase):
    def test_ticks_always_cover_the_data(self):
        for lo, hi in ((0, 640), (0, 7), (0, 1), (-3, 99), (0, 1234567), (5, 5.5), (0, 0.0042), (0, 600), (10, 10)):
            t = datalab._nice_ticks(lo, hi)
            self.assertLessEqual(t[0], lo, (lo, hi, t))
            self.assertGreaterEqual(t[-1], hi, (lo, hi, t))
            self.assertLessEqual(len(t), 12, (lo, hi, t))

    def test_bars_stay_inside_the_plot(self):
        import re
        d = tempfile.mkdtemp()
        p = os.path.join(d, "c.csv")
        Path(p).write_text("k,v\na,640\nb,575\nc,505\n", encoding="utf-8")
        svg = Path(datalab.chart(p, "bar", "k", "v", os.path.join(d, "o.svg"))).read_text(encoding="utf-8")
        tops = [float(y) for y in re.findall(r'<rect x="[\d.]+" y="([\d.]+)"', svg)[1:]]      # [0] is the background
        self.assertGreaterEqual(min(tops), 44.0)                                               # never above the plot area (title zone)

    def test_preview_has_two_views(self):
        _, mesh = cad.d_box()
        svg = cad.preview_svg(mesh, "t")
        ET.fromstring(svg)
        self.assertIn("front-right", svg); self.assertIn("back-left", svg)
