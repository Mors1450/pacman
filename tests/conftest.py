import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import posix_harness  # noqa: E402  - test support only; does nothing on Windows

posix_harness.install()
