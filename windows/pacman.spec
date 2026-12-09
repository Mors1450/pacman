# PyInstaller recipe: a folder build (starts faster and trips antivirus less than a single-file exe).
# Run through build.ps1 - it prepares the icon first and copies the voice/speech files in afterwards.
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs, collect_submodules

ROOT = Path(SPECPATH).parent
hidden = collect_submodules("pacman_ai") + ["pystray._win32", "PIL._tkinter_finder", "win32timezone"] + collect_submodules("vosk") + collect_submodules("cryptography")
datas = [(str(ROOT / "pacman_ai" / "winapp" / "ui"), "pacman_ai/winapp/ui"), (str(ROOT / "plugins_builtin"), "plugins_builtin"), (str(ROOT / "pacman_ai" / "skillhub" / "samples"), "pacman_ai/skillhub/samples"),
         (str(ROOT / "README.md"), "."),
         # editable source + tests: lets PacMan test and rewrite its own modules (overlay.py); the security core is never overlaid
         (str(ROOT / "pacman_ai"), "src/pacman_ai"), (str(ROOT / "tests"), "src/tests")]
datas += collect_data_files("tzdata") + collect_data_files("sounddevice") + collect_data_files("_sounddevice_data") + collect_data_files("vosk")
binaries = collect_dynamic_libs("vosk") + collect_dynamic_libs("sounddevice") + collect_dynamic_libs("_sounddevice_data")
# Whisper ears (interface/stt.py): faster-whisper runs on CTranslate2; PyAV and onnxruntime come with it. The build's smoke test
# ("--pm-helper whisper") fails the build if the packaged app can't load the model and hear a test sentence.
for _pkg in ("faster_whisper", "ctranslate2", "tokenizers", "onnxruntime", "av", "huggingface_hub"):
    try:
        hidden += collect_submodules(_pkg)
        datas += collect_data_files(_pkg)
        binaries += collect_dynamic_libs(_pkg)
    except Exception as _e:  # noqa: BLE001
        print(f"spec: could not collect {_pkg}: {_e}")

a = Analysis([str(ROOT / "windows" / "PacMan.py")], pathex=[str(ROOT)], binaries=binaries, datas=datas, hiddenimports=hidden,
             excludes=["tkinter", "matplotlib", "scipy", "pandas", "pytest", "IPython"], noarchive=False)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="Pakman", console=False, icon=str(ROOT / "windows" / "icon.ico"), upx=False)
coll = COLLECT(exe, a.binaries, a.datas, name="Pakman", upx=False)
