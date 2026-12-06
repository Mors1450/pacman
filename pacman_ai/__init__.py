"""PacMan v2 - a local, private, Jarvis-style personal AI assistant."""
__version__ = "4.2.0"
try:                                         # the Windows build stamps its CI run number, so every new installer counts as newer (4.2.0.57 > 4.2.0.56)
    from ._build import BUILD as _BUILD
    if _BUILD:
        __version__ = f"{__version__}.{int(_BUILD)}"
except (ImportError, ValueError):
    pass
