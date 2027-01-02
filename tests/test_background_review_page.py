"""Agents page: queued and interrupted background jobs are visible; an interrupted one runs again only on the user's click."""
import time
import types

from base import PMCase


class BackgroundReviewPage(PMCase):
    def test_interrupted_job_is_listed_and_handled_by_the_user(self):
        from pacman_ai.winapp.gui import GuiApi
        app = self.make_app()
        g = GuiApi(app, types.SimpleNamespace(), on_quit=lambda: None)
        app.db.run("INSERT INTO background_jobs(prompt,source,status,created) VALUES(?,?,?,?)",
                   ("tidy my downloads", "user", "interrupted", time.time()))
        jid = app.db.one("SELECT MAX(id) AS id FROM background_jobs")["id"]
        view = g.schedule_view()
        self.assertEqual([(r["id"], r["prompt"]) for r in view["review"]], [(jid, "tidy my downloads")])
        self.assertTrue(g.schedule_action({"action": "bg_dismiss", "id": jid})["ok"])
        self.assertEqual(g.schedule_view()["review"], [])
        self.assertEqual(app.db.one("SELECT status FROM background_jobs WHERE id=?", (jid,))["status"], "dismissed")
        self.assertTrue(any(e.get("kind") == "background_review" for e in app.audit.tail(20)))
