"""Every control a screen reader can reach has a name (blueprint 535 accessibility). Real Chromium: each page of the app is
opened and Chromium's OWN accessibility tree (CDP Accessibility.getFullAXTree, what screen readers read) is checked for
buttons, text boxes, drop-downs, checkboxes, links and sliders with no computed name. Pages are filled with a parked
agent mission and a memory first, so their generated controls are checked too. Not a test with a real screen reader."""
import unittest

from base import PMCase
from test_v90_operator_missions import add_test_tools

try:
    from playwright.sync_api import sync_playwright
    HAVE = True
except ImportError:  # pragma: no cover
    HAVE = False

ROLES = {"button", "textbox", "combobox", "checkbox", "link", "slider", "radio", "switch", "searchbox", "spinbutton",
         "menuitem", "tab", "listbox"}


@unittest.skipUnless(HAVE, "playwright is not installed")
class AccessibleNames(PMCase):
    def test_every_reachable_control_has_a_name_on_every_page(self):
        from pacman_ai.interface.hud import HudServer
        from pacman_ai.winapp.gui import GuiApi
        app = self.make_app()
        app.voice = None
        app.cfg.set("hud.allow_actions", True)
        add_test_tools(app)
        app.memory.add("I like dark mode", kind="preference", source="you said it")
        mid = app.opmissions.create("send the report", [{"tool": "t.risky", "args": {"to": "a11y"}}], specialist="tester",
                                    interactive=False, start=True)
        self.assertEqual(app.opmissions.wait(mid, 10, until={"awaiting_approval"}), "awaiting_approval")
        hud = HudServer(app, port=0)
        hud.start()
        self.addCleanup(hud.stop)
        GuiApi(app, hud, on_quit=lambda: None)
        with sync_playwright() as pw:
            try:
                b = pw.chromium.launch()
            except Exception as e:  # noqa: BLE001
                self.skipTest("Chromium is not available: %s" % str(e)[:80])
            ctx = b.new_context(viewport={"width": 1273, "height": 900})
            ctx.add_cookies([{"name": "pacman_hud", "value": hud.token, "url": f"http://127.0.0.1:{hud.port}"}])
            page = ctx.new_page()
            errs = []
            page.on("pageerror", lambda e: errs.append(str(e)))
            page.goto(f"http://127.0.0.1:{hud.port}/app")
            page.wait_for_selector("#jv-ask")
            page.wait_for_function("() => (document.querySelector('#statusline') || {}).textContent", timeout=10000)
            cdp = ctx.new_cdp_session(page)
            tabs = page.eval_on_selector_all(".tab[data-tab]", "els => els.map(e => e.dataset.tab)")
            self.assertGreaterEqual(len(tabs), 15)
            unnamed, checked = {}, 0
            for t in ["(main screen)"] + tabs:
                if t != "(main screen)":
                    page.evaluate("t => document.querySelector('.tab[data-tab=' + t + ']').click()", t)
                    page.wait_for_timeout(500)
                for n in cdp.send("Accessibility.getFullAXTree")["nodes"]:
                    role = (n.get("role") or {}).get("value")
                    if n.get("ignored") or role not in ROLES:
                        continue
                    checked += 1
                    if ((n.get("name") or {}).get("value") or "").strip():
                        continue
                    try:
                        d = cdp.send("DOM.describeNode", {"backendNodeId": n["backendDOMNodeId"]})["node"]
                        a = dict(zip(d.get("attributes", [])[::2], d.get("attributes", [])[1::2]))
                        what = f"{role} <{d.get('nodeName', '?').lower()} id={a.get('id', '')!r} class={a.get('class', '')!r}>"
                    except Exception:  # noqa: BLE001
                        what = f"{role} (node {n.get('backendDOMNodeId')})"
                    unnamed.setdefault(what, t)
            b.close()
        self.assertGreater(checked, 200)                        # it really looked at the pages
        self.assertEqual(unnamed, {}, "controls with no accessible name (control: page)")
        self.assertEqual(errs, [])
        print(f"\nA11Y NAMES: {checked} control instances on {len(tabs) + 1} screens, all named")
