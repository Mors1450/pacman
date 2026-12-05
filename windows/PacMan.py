"""PyInstaller entry point (kept outside the package so the package can use relative imports)."""
import sys

from pacman_ai.winapp.launcher import main

if __name__ == "__main__":
    sys.exit(main())
