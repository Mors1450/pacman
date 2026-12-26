"""Blueprint 62: Windows' microphone/camera privacy switches are read (never changed) and named exactly wherever the mic fails:
the mic scan, the nine-step audio check, the voice doctor, the Voice page, and the mic.privacy tool. Fake registry in unit
tests (labelled); the real registry is read on Windows."""
import os
import unittest

from base import PMCase

from pacman_ai.winapp import consent


class FakeReg:
    HKEY_LOCAL_MACHINE, HKEY_CURRENT_USER = "HKLM", "HKCU"

    def __init__(self, values):
        self.values = values                      # {(hive, path): value}

    class _K:
        def __init__(self, v):
            self.v = v

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def OpenKey(self, hive, path):
        if (hive, path) not in self.values:
            raise OSError("no key")
        return self._K(self.values[(hive, path)])

    def QueryValueEx(self, k, name):
        return (k.v, 1)


MIC = consent.BASE + "\\microphone"


class Reading(unittest.TestCase):
    def test_not_set_means_allowed(self):
        d = consent.read("microphone", FakeReg({}))
        self.assertFalse(d["blocked"])
        self.assertEqual(d["settings"], "ms-settings:privacy-microphone")

    def test_each_switch_named(self):
        pc = consent.read("microphone", FakeReg({("HKLM", MIC): "Deny"}))
        self.assertIn("whole PC", pc["why"])
        self.assertIn("administrator", pc["why"])
        user = consent.read("microphone", FakeReg({("HKCU", MIC): "Deny"}))
        self.assertIn("'Let apps access your microphone' is OFF", user["why"])
        desk = consent.read("microphone", FakeReg({("HKCU", MIC + "\\NonPackaged"): "Deny"}))
        self.assertIn("desktop apps", desk["why"])
        cam = consent.read("webcam", FakeReg({("HKCU", consent.BASE + "\\webcam"): "Deny"}))
        self.assertIn("camera", cam["why"])
        with self.assertRaises(ValueError):
            consent.read("location", FakeReg({}))

    def test_camera_privacy_still_works_through_the_shared_reader(self):
        from pacman_ai.winapp import cameras
        d = cameras.privacy(FakeReg({("HKCU", consent.BASE + "\\webcam\\NonPackaged"): "Deny"}))
        self.assertTrue(d["blocked"])
        self.assertIn("desktop apps", d["why"])
        self.assertNotIn("settings", d)


class WhereTheMicFails(PMCase):
    def test_scan_says_the_exact_switch(self):
        from pacman_ai.winapp import micscan
        _best, why = micscan.choose([{"name": "Mic", "ok": False, "peak": 0}], "'Let desktop apps access your microphone' is OFF")
        self.assertIn("Windows is blocking the microphone: 'Let desktop apps", why)
        _best, why = micscan.choose([{"name": "Mic", "ok": False, "peak": 0}])
        self.assertIn("Turn on", why)                                 # unknown reason: the general advice as before
        r = micscan.autoconfig(self.make_app(), run={"devices": [{"name": "Mic", "ok": False, "peak": 0}], "block": "X is OFF"})
        self.assertFalse(r["ok"])
        self.assertIn("X is OFF", r["message"])

    def test_audio_check_names_the_switch(self):
        from pacman_ai.winapp.audiocheck import AudioCheck

        class Hooks:
            def devices(self):
                return {"inputs": [], "outputs": [{"name": "Speakers"}]}

            def mic_block(self):
                return "'Let apps access your microphone' is OFF (Settings > Privacy & security > Microphone)."

            def __getattr__(self, name):
                raise AttributeError(name)
        chk = AudioCheck(self.make_app(), hooks=Hooks())
        try:
            chk.run()
        except Exception:  # noqa: BLE001 - later steps need hooks this fake doesn't have; step 1 is what's checked
            pass
        self.assertEqual(chk.steps[0]["status"], "fail")
        self.assertIn("Windows is blocking the microphone: 'Let apps access", chk.steps[0]["detail"])

    def test_voice_doctor_reports_it_first(self):
        from pacman_ai.winapp.voicedoctor import judge
        problems, fixes = judge("piper", False, 80, [{"name": "Speakers"}], "auto", 2000, True, mic_block="'X' is OFF.")
        self.assertTrue(problems[0].startswith("Windows is blocking the microphone: 'X' is OFF."))
        self.assertEqual(fixes, [])                                   # it never flips the switch itself

    def test_tool_routes_and_reads(self):
        from pacman_ai.core import offline
        for q in ("is windows blocking my microphone", "is my mic blocked", "check microphone privacy", "microphone permissions"):
            self.assertEqual((offline.intent(q) or {}).get("tool"), "mic.privacy", q)
        self.assertEqual((offline.intent("is my camera blocked") or {}).get("tool"), "camera.list")   # richer camera answer
        self.assertEqual((offline.intent("why can't you hear me") or {}).get("tool"), "mic.autoconfig")
        app = self.make_app()
        t = app.registry.get("mic.privacy")
        self.assertEqual(t.risk, 0)
        out = t.fn()
        self.assertTrue("Microphone" in str(out) or "only be read on Windows" in str(out), out)

    @unittest.skipUnless(os.name == "nt", "real Windows registry")
    def test_real_registry_read(self):
        mic, cam = consent.read("microphone"), consent.read("webcam")
        for d in (mic, cam):
            self.assertIn(str(d["user"]).lower(), ("allow", "deny", "none"))
        print(f"\nREAL MIC PRIVACY: microphone blocked={mic['blocked']} (user={mic['user']}, desktop apps={mic['desktop_apps']}); "
              f"camera blocked={cam['blocked']}")
