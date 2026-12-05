#!/usr/bin/env bash
# PacMan v2 installer (Kali / Debian). Run:  bash install.sh [--service] [--window] [--uninstall]
#   --service    also start PacMan automatically at login (background service, restarts itself if it crashes)
#   --window     also open the PacMan window at login
#   --all        also run `pacman-ai setup-all --yes` (voice, AI model, full-screen autostart: the whole hands-free setup)
#   --uninstall  remove the launcher and autostart (your data in ~/.pacman is kept)
set -e
WANT_SERVICE=0; WANT_WINDOW=0; WANT_ALL=0
for a in "$@"; do
  case "$a" in
    --service) WANT_SERVICE=1 ;;
    --window) WANT_SERVICE=1; WANT_WINDOW=1 ;;
    --all) WANT_ALL=1 ;;
    --uninstall)
      systemctl --user disable --now pacman-daemon.service 2>/dev/null || true
      rm -f "$HOME/.config/systemd/user/pacman-daemon.service" "$HOME/.config/autostart/pacman-ai.desktop" \
            "$HOME/.local/bin/pacman-ai" "$HOME/.local/bin/pacman"
      rm -rf "$HOME/.local/share/pacman-ai"
      echo "Removed PacMan's program files and autostart. Your memory and settings are still in ~/.pacman (delete that folder if you want them gone)."
      exit 0 ;;
  esac
done
HERE="$(cd "$(dirname "$0")" && pwd)"
DEST="$HOME/.local/share/pacman-ai"
BIN="$HOME/.local/bin"

echo "== PacMan v2 install =="
if command -v apt-get >/dev/null; then
  echo "Installing system packages (needs sudo; Ctrl-C to skip)..."
  sudo apt-get update -qq || true
  sudo apt-get install -y python3 python3-cryptography python3-psutil bubblewrap xdotool wmctrl scrot xclip \
       libnotify-bin espeak-ng alsa-utils playerctl tesseract-ocr poppler-utils ffmpeg mpv yt-dlp brightnessctl rfkill xdg-utils network-manager python3-tk poppler-utils || echo "(some packages failed - PacMan still works, with fewer abilities)"
  echo "Optional: sudo apt install clamav   |   pip install vosk (wake word)   |   Ollama: https://ollama.com"
fi

echo "Optional (school portals + logged-in pages):  pip install --user --break-system-packages playwright && playwright install chromium"
mkdir -p "$DEST" "$BIN"
rm -rf "$DEST/pacman_ai" "$DEST/plugins_builtin" "$DEST/extras"
cp -r "$HERE/pacman_ai" "$HERE/plugins_builtin" "$DEST/"
[ -d "$HERE/extras" ] && cp -r "$HERE/extras" "$DEST/"          # the fine-tune script lives here
find "$DEST" -name __pycache__ -type d -prune -exec rm -rf {} +

cat > "$BIN/pacman-ai" <<LAUNCH
#!/usr/bin/env bash
cd "$DEST" && exec python3 -m pacman_ai "\$@"
LAUNCH
chmod +x "$BIN/pacman-ai"
if ! command -v pacman >/dev/null; then   # Arch's package manager uses this name; only claim it if free
  ln -sf "$BIN/pacman-ai" "$BIN/pacman"; echo "Also installed launcher: pacman"
fi
case ":$PATH:" in *":$BIN:"*) ;; *) echo "Add to your shell profile:  export PATH=\"$BIN:\$PATH\"" ;; esac

if [ -d "$HERE/extras" ]; then
  mkdir -p "$HOME/.config/systemd/user"
  sed "s|__BIN__|$BIN/pacman-ai|" "$HERE/extras/pacman-daemon.service" > "$HOME/.config/systemd/user/pacman-daemon.service"
  echo "Background daemon (optional):  systemctl --user enable --now pacman-daemon"
fi

"$BIN/pacman-ai" security --baseline || true       # fingerprint the installed files so later tampering is noticeable
if [ "$WANT_SERVICE" = 1 ]; then
  if [ "$WANT_WINDOW" = 1 ]; then "$BIN/pacman-ai" service install --window; else "$BIN/pacman-ai" service install; fi
fi

if [ "$WANT_ALL" = 1 ]; then "$BIN/pacman-ai" setup-all --yes || true; fi
echo; "$BIN/pacman-ai" doctor || true
echo; echo "Done. First run:  pacman-ai setup   (sets your name, brain and voice)   then   pacman-ai dashboard"
echo "Easiest: bash install.sh --all   (or later: pacman-ai setup-all)  - installs voice, the AI model and full-screen start-at-login in one go, then just run: pacman-ai"
echo "Start at login:  bash install.sh --service   (or later: pacman-ai service install)   |   Desktop window:  pacman-ai window"
echo "Later:  pacman-ai brain (pick/pull an Ollama model)  |  pacman-ai voice-setup (natural voice + wake word)  |  pacman-ai briefing --speak"
