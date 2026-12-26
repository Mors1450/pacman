"""Compare two versions of a document (blueprint 360): changed/added/removed paragraphs with word-level detail, from real files."""
import os
import tempfile
import unittest
import zipfile

from pacman_ai.computer import docs


def docx(path, paras):
    body = "".join(f"<w:p><w:r><w:t>{p}</w:t></w:r></w:p>" for p in paras)
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("word/document.xml", f'<w:document xmlns:w="w"><w:body>{body}</w:body></w:document>')


class Compare(unittest.TestCase):
    def test_docx_versions(self):
        d = tempfile.mkdtemp()
        self.addCleanup(__import__("shutil").rmtree, d, True)
        a, b = os.path.join(d, "offer v1.docx"), os.path.join(d, "offer v2.docx")
        docx(a, ["Dear Sam,", "The price is 500 dollars for the full website.", "Delivery in four weeks.", "Thanks"])
        docx(b, ["Dear Sam,", "The price is 650 dollars for the full website.", "Thanks", "Hosting is included for one year."])
        out = docs.compare(a, b)
        self.assertIn("offer v2.docx vs offer v1.docx", out)
        self.assertIn("[-500-] {+650+}", out)
        self.assertIn("REMOVED: Delivery in four weeks.", out)
        self.assertIn("ADDED (paragraph 4): Hosting is included for one year.", out)
        self.assertIn("1 paragraph(s) changed, 1 added, 1 removed", out)

    def test_same_text(self):
        self.assertIn("have the same text", docs.compare_text("a\n\nb", "a\nb   "))

    def test_limit(self):
        out = docs.compare_text("", "\n".join(f"line {i}" for i in range(30)), max_items=5)
        self.assertIn("and 25 more change(s)", out)


if __name__ == "__main__":
    unittest.main()


class Tables(unittest.TestCase):
    def test_docx_and_html_tables_to_csv(self):
        import csv
        d = tempfile.mkdtemp()
        self.addCleanup(__import__("shutil").rmtree, d, True)
        p = os.path.join(d, "prices.docx")
        row = lambda *c: "<w:tr>" + "".join(f"<w:tc><w:p><w:r><w:t>{x}</w:t></w:r></w:p></w:tc>" for x in c) + "</w:tr>"
        with zipfile.ZipFile(p, "w") as z:
            z.writestr("word/document.xml", "<w:document><w:body><w:p><w:r><w:t>Intro</w:t></w:r></w:p><w:tbl>"
                       + row("Item", "Price") + row("Logo", "120 &amp; up") + row("Café site", "650") + "</w:tbl></w:body></w:document>")
        out = docs.extract_tables(p)
        self.assertIn("3 rows x 2 columns", out)
        with open(os.path.join(d, "prices table 1.csv"), encoding="utf-8-sig") as f:
            self.assertEqual(list(csv.reader(f)), [["Item", "Price"], ["Logo", "120 & up"], ["Café site", "650"]])
        h = os.path.join(d, "page.html")
        open(h, "w", encoding="utf-8").write("<table><tr><th>A</th><th>B</th></tr><tr><td> 1 </td><td>2</td></tr></table><table></table>")
        self.assertIn("1 table(s)", docs.extract_tables(h))
        self.assertEqual(docs.tables_from_html(open(h).read()), [[["A", "B"], ["1", "2"]]])
        with self.assertRaises(ValueError):
            docs.extract_tables(os.path.join(d, "prices table 1.csv"))
