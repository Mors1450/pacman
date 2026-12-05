import os, select, signal, sys, time, unittest, tempfile, shutil
try:
    import pty
except ImportError:          # Windows has no pty
    pty = None
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent


@unittest.skipIf(pty is None, 'needs a Unix pty')
class DashboardSmoke(unittest.TestCase):
    def test_dashboard_starts_accepts_input_and_quits(self):
        home = tempfile.mkdtemp(dir=tempfile.gettempdir(), prefix="pmd")
        self.addCleanup(shutil.rmtree, home, True)
        pid, fd = pty.fork()
        if pid == 0:
            os.environ.update(PACMAN_HOME=home, TERM="xterm-256color", LINES="40", COLUMNS="120")
            os.chdir(ROOT)
            os.execv(sys.executable, [sys.executable, "-m", "pacman_ai", "dashboard"])
        import fcntl, struct, termios
        fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack("HHHH", 40, 120, 0, 0))
        out = b""

        def pump(sec):
            nonlocal out
            end = time.time() + sec
            while time.time() < end:
                if select.select([fd], [], [], 0.2)[0]:
                    try:
                        out += os.read(fd, 65536)
                    except OSError:
                        return

        def wait_for(needle, secs):
            end = time.time() + secs
            while time.time() < end and needle not in out.lower():
                pump(0.3)

        wait_for(b"pacman", 20)                     # first paint (slow on a loaded machine)
        os.write(fd, b"what time is it\r")
        wait_for(b"system.time", 20)
        done = 0
        for i in range(80):
            if i % 4 == 0:                  # keep asking: a keypress can be lost while the CPU is saturated
                os.write(fd, b"\x15\x04")  # Ctrl-U clears the input line, Ctrl-D quits
            pump(0.5)
            try:
                done, status = os.waitpid(pid, os.WNOHANG)
            except ChildProcessError:
                done = 1
            if done:
                break
        try:
            if not done:
                os.kill(pid, signal.SIGKILL); os.waitpid(pid, 0)
                self.fail("dashboard did not quit on Ctrl-D:\n" + out[-600:].decode(errors="replace"))
        except ChildProcessError:
            pass
        text = out.decode(errors="replace")
        self.assertNotIn("Traceback", text)
        self.assertIn("PACMAN", text.upper())


if __name__ == "__main__":
    unittest.main()
