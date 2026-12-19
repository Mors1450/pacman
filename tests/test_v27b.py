import json, os, tempfile, time, unittest
from pathlib import Path
from base import AlwaysYes, PMCase
from pacman_ai.ext.registry import CallContext
from pacman_ai.intel.money import to_cents, money, parse_date, categorize
from pacman_ai.intel.shopping import extract_price


class Amounts(unittest.TestCase):
    def test_parse(self):
        for s, c in (("12.50", 1250), ("$1,234.56", 123456), ("(12.00)", -1200), ("-5", -500), ("1.234,56", 123456), ("7,5", 750), ("0.07", 7)):
            self.assertEqual(to_cents(s), c, s)
        self.assertEqual(money(-123456), "-$1,234.56")
        with self.assertRaises(ValueError):
            to_cents("abc")

    def test_dates_and_categories(self):
        self.assertEqual(parse_date("03/05/2026"), "2026-03-05")
        self.assertEqual(categorize("NETFLIX.COM"), "subscriptions")
        self.assertEqual(categorize("zzz"), "other")


class Ledger(PMCase):
    def test_add_report_budget(self):
        app = self.make_app()
        m = app.money
        m.add("12.50", "Starbucks latte")
        m.add("2000", "Payroll", income=True)
        m.set_budget("dining", "10")
        rep = m.report()
        self.assertIn("income $2,000.00", rep)
        self.assertIn("OVER", rep)
        self.assertEqual(m.spent(), 1250)

    def test_import_debit_credit_and_dedupe(self):
        app = self.make_app()
        d = tempfile.mkdtemp(dir=tempfile.gettempdir()); self.addCleanup(__import__("shutil").rmtree, d, True)
        p = os.path.join(d, "bank.csv")
        Path(p).write_text("Account 123\nDate,Description,Debit,Credit\n2026-10-01,Netflix,15.49,\n2026-10-02,Payroll,,1500.00\n2026-10-03,Kroger,82.10,\nbad,row,x,y\n", encoding="utf-8")
        r = app.money.import_csv(p)
        self.assertIn("Imported 3", r)
        self.assertIn("3 transactions"[:0] + "1 unreadable", r)
        self.assertIn("3 already", app.money.import_csv(p))
        self.assertEqual(app.money.spent("2026-10"), 1549 + 8210)

    def test_import_signed_amount_semicolons(self):
        app = self.make_app()
        d = tempfile.mkdtemp(dir=tempfile.gettempdir()); self.addCleanup(__import__("shutil").rmtree, d, True)
        p = os.path.join(d, "b.csv")
        Path(p).write_text("Date;Memo;Amount\n01.09.2026;Rent;-900,00\n02.09.2026;Refund;20,00\n", encoding="utf-8")
        app.money.import_csv(p)
        self.assertEqual(app.money.spent("2026-09"), 90000)

    def test_import_rejects_non_bank_file(self):
        app = self.make_app()
        d = tempfile.mkdtemp(dir=tempfile.gettempdir()); self.addCleanup(__import__("shutil").rmtree, d, True)
        p = os.path.join(d, "x.csv"); Path(p).write_text("a,b\n1,2\n", encoding="utf-8")
        with self.assertRaises(ValueError):
            app.money.import_csv(p)

    def test_subscriptions(self):
        app = self.make_app()
        for d in ("2026-07-03", "2026-08-02", "2026-09-01", "2026-10-01"):
            app.money.add("15.49", "Netflix", day=d)
        app.money.add("9", "Random shop", day="2026-10-05")
        out = app.money.subscriptions()
        self.assertIn("netflix", out)
        self.assertNotIn("random", out)
        self.assertIn("next ~Oct 31", out)                    # median gap 30 days after Oct 01

    def test_renewal_nudge(self):
        import datetime as dt
        app = self.make_app()
        today = dt.date.today()
        for k in (3, 2, 1):                                   # last charged 29 days ago -> due again in about a day
            app.money.add("10.99", "Spotify Premium", day=(today - dt.timedelta(days=29 + 30 * (k - 1))).isoformat())
        soon = app.money.renewals_soon(3)
        self.assertEqual([r["name"] for r in soon], ["spotify premium"])
        msgs = dict(app.proactive.candidates({}))
        self.assertIn("renewal:spotify premium", msgs)
        self.assertIn("Cancel before then", msgs["renewal:spotify premium"])
        app.nudges.sent("renewal:spotify premium")
        self.assertIn("repeats every month/year", app.nudges.why())

    def test_invoice_flow(self):
        app = self.make_app()
        d = tempfile.mkdtemp(dir=tempfile.gettempdir()); self.addCleanup(__import__("shutil").rmtree, d, True)
        r = app.money.invoice_create("Acme", "250", "Website work", d)
        self.assertIn("INV-", r)
        self.assertTrue(list(Path(d).glob("INV-*.docx")))
        num = app.money.db.one("SELECT number FROM invoices")["number"]
        self.assertIn("marked paid", app.money.invoice_paid(num))
        self.assertIn("already", app.money.invoice_paid(num))
        self.assertIn("income $250.00", app.money.report())

    def test_opportunity_scoring_and_url_filter(self):
        app = self.make_app()
        n = app.money.add_opportunities([{"title": "Remote Python contract", "url": "https://x.com/a", "snippet": "paid"},
                                         {"title": "bad", "url": "javascript:alert(1)", "snippet": ""}], ["python"])
        self.assertEqual(n, 1)
        self.assertIn("Remote Python", app.money.opportunities())
        self.assertEqual(app.money.add_opportunities([{"title": "dup", "url": "https://x.com/a"}], []), 0)


PAGE_LD = '<script type="application/ld+json">{"@type":"Product","offers":{"@type":"Offer","price":"49.99"}}</script>'


class Shop(PMCase):
    def test_extract(self):
        self.assertEqual(extract_price(PAGE_LD), 4999)
        self.assertEqual(extract_price('<meta property="og:price:amount" content="1,299.00">'), 129900)
        self.assertEqual(extract_price('<meta itemprop="price" content="19.5">'), 1950)
        self.assertEqual(extract_price("<script>var x='$5'</script><p>Now $24.99 only</p>"), 2499)
        self.assertIsNone(extract_price("no prices here"))

    def test_watch_check_alert_once(self):
        app = self.make_app()
        sent = []
        app.shopping.notify = lambda t, m: sent.append(m)
        page = {"body": PAGE_LD.replace("49.99", "60")}
        app.shopping.fetch = lambda url: (url, 200, {}, page["body"])
        app.shopping.watch("Headphones", "https://shop.example/p1", "50")
        app.shopping.check()
        self.assertEqual(sent, [])
        page["body"] = PAGE_LD.replace("49.99", "45")
        self.assertIn("AT YOUR TARGET", app.shopping.check())
        app.shopping.check()
        self.assertEqual(len(sent), 1)                       # no alert spam at the same price

    def test_rejects_bad_url(self):
        app = self.make_app()
        with self.assertRaises(ValueError):
            app.shopping.watch("x", "file:///etc/passwd")

    def test_buy_respects_limit_and_never_pays(self):
        app = self.make_app()
        app.shopping.fetch = lambda url: (url, 200, {}, PAGE_LD)
        app.shopping.watch("Mouse", "https://shop.example/m")
        app.shopping.check()
        opened = []
        app.cfg.set("shopping.monthly_limit", 40)
        r = app.shopping.buy("Mouse", lambda u: opened.append(u) or "ok")
        self.assertIn("NOT opening", r)
        self.assertEqual(opened, [])
        app.cfg.set("shopping.monthly_limit", 100)
        r = app.shopping.buy("Mouse", lambda u: opened.append(u) or "ok")
        self.assertEqual(opened, ["https://shop.example/m"])
        self.assertIn("never places orders", r)

    def test_bought_logs_expense(self):
        app = self.make_app()
        app.shopping.fetch = lambda url: (url, 200, {}, PAGE_LD)
        app.shopping.watch("Mouse", "https://shop.example/m")
        app.shopping.check()
        app.shopping.bought("Mouse")
        self.assertEqual(app.money.spent(), 4999)
        self.assertIn("empty", app.shopping.list())

    def test_buy_tool_asks_and_job_scheduled(self):
        app = self.make_app()
        from pacman_ai.security.approvals import DenyApprover
        app.shopping.fetch = lambda url: (url, 200, {}, PAGE_LD)
        ctx = CallContext(approver=AlwaysYes())
        app.registry.call("shop.watch", {"name": "Mouse", "url": "https://shop.example/m"}, ctx)
        self.assertTrue(any(j["kind"] == "shop" for j in app.scheduler.list()))
        app._open_page = lambda u: self.fail("must not open without approval")
        r = app.registry.call("shop.buy", {"item": "Mouse"}, CallContext(approver=DenyApprover()))
        self.assertTrue(r.denied)

    def test_no_payment_tools_exist(self):
        app = self.make_app()
        for n in app.registry.names():
            self.assertNotRegex(n, r"pay|checkout|card|purchase")


class Intents(unittest.TestCase):
    def test_offline(self):
        from pacman_ai.core import offline
        for ph, tool in (("how much did I spend this month", "money.report"), ("show my wishlist", "shop.list"), ("check prices", "shop.check"),
                         ("find subscriptions", "money.subscriptions"), ("find me work", "opportunity.scan")):
            self.assertEqual((offline.intent(ph) or {}).get("tool"), tool, ph)


class Briefing(PMCase):
    def test_includes_money(self):
        app = self.make_app()
        app.money.add("20", "lunch")
        from pacman_ai.core import briefing
        self.assertIn("Spending this month", briefing.build(app)[1])


class History(PMCase):
    def test_verdicts(self):
        app = self.make_app()
        app.shopping.watch("Mouse", "https://shop.example/m")
        price = {"v": "50"}
        app.shopping.fetch = lambda url: (url, 200, {}, PAGE_LD.replace("49.99", price["v"]))
        self.assertIn("No price checks", app.shopping.history("Mouse"))
        for v in ("50", "50", "50"):
            price["v"] = v; app.shopping.check()
        self.assertIn("usual price", app.shopping.history("Mouse"))
        price["v"] = "40"; app.shopping.check()
        self.assertIn("LOWEST", app.shopping.history("Mouse"))
        price["v"] = "60"; app.shopping.check()
        self.assertIn("Above", app.shopping.history("Mouse"))
        with self.assertRaises(ValueError):
            app.shopping.history("nothing")
