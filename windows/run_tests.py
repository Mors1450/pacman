"""Run the whole unit-test suite with a per-test hang watchdog.

If any single test runs longer than PACMAN_TEST_TIMEOUT seconds the process dumps every
thread's stack (so the hang is visible in the log) and exits, instead of freezing the build.
"""
import faulthandler, os, sys, unittest

LIMIT = int(os.environ.get("PACMAN_TEST_TIMEOUT", "120"))


class Result(unittest.TextTestResult):
    def startTest(self, test):
        faulthandler.dump_traceback_later(LIMIT, exit=True)
        super().startTest(test)

    def stopTest(self, test):
        faulthandler.cancel_dump_traceback_later()
        super().stopTest(test)


if __name__ == "__main__":
    start = sys.argv[1] if len(sys.argv) > 1 else "."
    suite = unittest.defaultTestLoader.discover(start)
    r = unittest.TextTestRunner(verbosity=2, resultclass=Result).run(suite)
    sys.exit(0 if r.wasSuccessful() else 1)
