"""QR codes (blueprint 472 and everyday 'make a QR code'). The encoder is checked structurally everywhere and against a real
decoder (OpenCV's QR reader) where OpenCV is installed. Pairing QR + device check codes run over the real local companion
HTTPS server."""
import hashlib
import hmac
import os
import re
import shutil
import struct
import tempfile
import unittest
import zlib
from pathlib import Path
from unittest import mock

from base import AlwaysYes, PMCase
from pacman_ai import util_qr as Q
from pacman_ai.core import offline
from pacman_ai.ext.companion.auth import device_check
from pacman_ai.ext.registry import CallContext

try:
    import cv2
    HAVE_CV2 = hasattr(cv2, "QRCodeDetectorAruco")
except ImportError:
    HAVE_CV2 = False


def decode(mat, scale=6):
    d = Path(tempfile.mkdtemp())
    try:
        f = d / "q.png"
        f.write_bytes(Q.png(mat, scale))
        img = cv2.imread(str(f), cv2.IMREAD_GRAYSCALE)
        return cv2.QRCodeDetectorAruco().detectAndDecode(img)[0]
    finally:
        shutil.rmtree(d, True)


def read_format(mat):
    """The 15 format bits from the copy around the top-left finder, checked as a valid BCH code word."""
    bits = 0
    for i in range(6):
        bits |= mat[i][8] << i
    bits |= mat[7][8] << 6 | mat[8][8] << 7 | mat[8][7] << 8
    for i in range(9, 15):
        bits |= mat[8][14 - i] << i
    raw = bits ^ 0x5412
    data = raw >> 10
    rem = data
    for _ in range(10):
        rem = (rem << 1) ^ ((rem >> 9) * 0x537)
    return data, (data << 10 | rem) == raw


class Encoder(unittest.TestCase):
    def test_structure(self):
        for text, version in (("hi", 1), ("x" * 40, 3), ("y" * 150, 8), ("z" * 200, 10)):
            m = Q.matrix(text, "M")
            n = len(m)
            self.assertEqual(n, 17 + 4 * version, text[:5])
            for ox, oy in ((0, 0), (n - 7, 0), (0, n - 7)):             # finder patterns: dark ring, light ring, dark centre
                self.assertTrue(all(m[oy][ox + k] for k in range(7)))
                self.assertTrue(m[oy + 3][ox + 3])
                self.assertFalse(m[oy + 1][ox + 1])
            self.assertEqual([m[6][x] for x in range(8, n - 8)], [x % 2 == 0 for x in range(8, n - 8)])   # timing row
            self.assertTrue(m[n - 8][8])                                                                # dark module
            fmt, valid = read_format(m)
            self.assertTrue(valid)
            self.assertEqual(fmt >> 3, 0)                                                              # level M

    def test_limits_and_input(self):
        with self.assertRaises(Q.QRError):
            Q.matrix("x" * 300, "M")
        with self.assertRaises(Q.QRError):
            Q.matrix("x", "Z")
        self.assertEqual(len(Q.matrix("é漢✓")), 21)                    # UTF-8 bytes

    def test_png(self):
        data = Q.png(Q.matrix("hello"), scale=4, border=4)
        self.assertTrue(data.startswith(b"\x89PNG\r\n\x1a\n"))
        w, h = struct.unpack(">II", data[16:24])
        self.assertEqual((w, h), ((21 + 8) * 4,) * 2)
        idat = data[data.index(b"IDAT") + 4:data.index(b"IEND") - 8]
        self.assertEqual(len(zlib.decompress(idat)), h * (w + 1))
        self.assertIn('viewBox="0 0 29 29"', Q.svg(Q.matrix("hello")))

    def test_wifi_payload(self):
        self.assertEqual(Q.wifi_payload("Home;Net", 'p:a"s,s\\'), 'WIFI:T:WPA;S:Home\\;Net;P:p\\:a\\"s\\,s\\\\;;')
        self.assertEqual(Q.wifi_payload("Cafe", security="open"), "WIFI:T:nopass;S:Cafe;;")
        with self.assertRaises(Q.QRError):
            Q.wifi_payload("")

    @unittest.skipUnless(HAVE_CV2, "OpenCV's QR reader isn't installed")
    def test_real_decoder_reads_every_level_and_size(self):
        cases = ["https://192.168.1.20:8766/#pair=ABCD-2345&fp=ABCDEF0123456789", Q.wifi_payload("Home WiFi", "p@ss;word"),
                 "é漢字 unicode ✓"] + ["%03d" % n * (n // 3 + 1) for n in (1, 10, 30, 60, 90, 120, 160, 200)]
        tried = 0
        for ecl in "LMQH":
            for text in cases:
                try:
                    m = Q.matrix(text, ecl)
                except Q.QRError:
                    continue
                tried += 1
                self.assertEqual(decode(m), text, (ecl, len(text.encode()), (len(m) - 17) // 4))
        self.assertGreater(tried, 30)


class Tool(PMCase):
    def test_make_shows_and_saves(self):
        app = self.make_app()
        pics = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, pics, True)
        with mock.patch("pacman_ai.paths.known_folder", return_value=pics):
            r = app.registry.call("qr.make", {"ssid": "Home Net", "password": "hunter22"}, CallContext(approver=AlwaysYes()))
            self.assertTrue(r.ok, r.output)
            first = r.output.splitlines()[0]
            self.assertRegex(first, r"^\[\[image:img-[0-9-]+\.png\]\]$")       # what the chat page renders
            self.assertIn("share it with care", r.output)
            self.assertNotIn("hunter22", r.output)                              # the password isn't repeated in chat
            saved = pics / "Pakman" / "QR codes" / "Wi-Fi Home Net.png"
            self.assertTrue(saved.is_file())
            name = re.match(r"^\[\[image:(.+)\]\]$", first).group(1)
            self.assertEqual((app.images.folder() / name).read_bytes(), saved.read_bytes())
            app.registry.call("qr.make", {"ssid": "Home Net", "password": "hunter22"}, CallContext(approver=AlwaysYes()))
            self.assertTrue((pics / "Pakman" / "QR codes" / "Wi-Fi Home Net (2).png").is_file())
            r = app.registry.call("qr.make", {}, CallContext(approver=AlwaysYes()))
            self.assertIn("What should the QR code hold", r.output)
        if HAVE_CV2:
            img = cv2.imread(str(saved), cv2.IMREAD_GRAYSCALE)
            self.assertEqual(cv2.QRCodeDetectorAruco().detectAndDecode(img)[0], "WIFI:T:WPA;S:Home Net;P:hunter22;;")

    def test_routing(self):
        r = offline.intent("make a qr code for my wifi Home Net password hunter22")
        self.assertEqual((r["tool"], r["args"]), ("qr.make", {"ssid": "Home Net", "password": "hunter22", "security": "WPA"}))
        r = offline.intent("make a qr code for https://example.com/menu")
        self.assertEqual((r["tool"], r["args"]), ("qr.make", {"text": "https://example.com/menu"}))
        self.assertEqual(offline.intent("scan the qr code")["tool"], "eyes.codes")


class DeviceCheck(unittest.TestCase):
    def test_code(self):
        secret = bytes(range(32))
        n = int.from_bytes(hmac.new(secret, b"pakman-device-check", hashlib.sha256).digest()[:4], "big") % 1_000_000
        self.assertEqual(device_check(secret), f"{n:06d}"[:3] + " " + f"{n:06d}"[3:])
        self.assertNotEqual(device_check(secret), device_check(bytes(32)))


class PairingQR(PMCase):
    def test_pairing_code_has_a_qr_and_devices_have_check_codes(self):
        try:
            import cryptography  # noqa: F401
        except ImportError:
            self.skipTest("the companion's certificate needs the cryptography package")
        import base64
        app = self.make_app()
        app.cfg.set("remote.enabled", True)
        app.cfg.set("remote.bind", "127.0.0.1")
        app.cfg.set("remote.port", 0)
        rc = app.remote
        self.assertTrue(rc.start()["running"])
        self.addCleanup(rc.stop)
        p = rc.new_pair_code()
        self.assertTrue(p["link"].startswith(rc.url().rstrip("/") + "/#pair=" + p["code"] + "&fp="))
        self.assertEqual(p["link"].split("&fp=")[1], rc.fp.replace(":", "")[:16])
        self.assertTrue(p["qr"] and set("".join(p["qr"])) <= {"0", "1"})
        if HAVE_CV2:
            self.assertEqual(decode([[c == "1" for c in row] for row in p["qr"]]), p["link"])
        from test_v95_companion import Phone
        phone = Phone("127.0.0.1", rc.port, rc.fp)
        st, d = phone.post("/api/pair", {"code": p["code"], "name": "Sam's phone"})
        self.assertEqual(st, 200, d)
        listed = next(x for x in rc.devices() if x["id"] == d["device"])
        s = d["secret"]
        raw = base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))
        self.assertEqual(listed["check"], device_check(raw))                    # what the phone page computes from its secret
        self.assertNotIn("secret", str(rc.devices()))


if __name__ == "__main__":
    unittest.main()
