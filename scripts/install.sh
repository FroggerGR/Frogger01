#!/usr/bin/env bash
# Frogger 1 — macOS & Linux Auto-Installer
# Usage: curl -fsSL https://raw.githubusercontent.com/FroggerGR/Frogger01/main/scripts/install.sh | bash
set -euo pipefail

REPO="FroggerGR/Frogger01"
OS="$(uname -s)"
ARCH="$(uname -m)"

echo "Detecting platform: $OS ($ARCH)..."
RELEASES_JSON="$(curl -fsSL -H "User-Agent: Frogger-Installer" "https://api.github.com/repos/${REPO}/releases" || true)"

DOWNLOAD_URL=""
ASSET_NAME=""

if [ -n "$RELEASES_JSON" ]; then
  if [ "$OS" = "Darwin" ]; then
    if [ "$ARCH" = "arm64" ] || [ "$ARCH" = "aarch64" ]; then
      PATTERN='aarch64\.dmg$|arm64\.dmg$|\.dmg$'
    else
      PATTERN='x64\.dmg$|x86_64\.dmg$|\.dmg$'
    fi
  else
    if command -v apt-get >/dev/null 2>&1; then
      PATTERN='\.deb$'
    else
      PATTERN='\.AppImage$'
    fi
  fi

  read -r ASSET_NAME DOWNLOAD_URL < <(
    python3 -c '
import json, re, sys
data = json.loads(sys.argv[1]) if sys.argv[1].strip() else []
pat = re.compile(sys.argv[2], re.I)
for rel in data:
    for a in rel.get("assets", []):
        if pat.search(a.get("name", "")):
            print(a["name"], a["browser_download_url"])
            sys.exit(0)
' "$RELEASES_JSON" "$PATTERN" 2>/dev/null || true
  )
fi

if [ -n "$DOWNLOAD_URL" ]; then
  TMP_FILE="/tmp/${ASSET_NAME}"
  echo "Downloading ${ASSET_NAME}..."
  curl -fL "$DOWNLOAD_URL" -o "$TMP_FILE"
  if [ "$OS" = "Darwin" ]; then
    echo "Mounting ${ASSET_NAME} and installing to /Applications..."
    MNT="$(hdiutil attach -nobrowse -readonly "$TMP_FILE" | awk '/\/Volumes\//{print substr($0, index($0, "/Volumes/"))}' | head -n 1)"
    APP_SRC="$(find "$MNT" -maxdepth 1 -name "*.app" | head -n 1)"
    if [ -n "$APP_SRC" ]; then
      rm -rf "/Applications/$(basename "$APP_SRC")"
      cp -R "$APP_SRC" /Applications/
      hdiutil detach "$MNT" >/dev/null || true
      echo "Installed to /Applications/$(basename "$APP_SRC"). Launching..."
      open "/Applications/$(basename "$APP_SRC")"
      exit 0
    fi
  elif [[ "$ASSET_NAME" == *.deb ]]; then
    echo "Installing ${ASSET_NAME}..."
    sudo dpkg -i "$TMP_FILE" || sudo apt-get install -f -y
    echo "Frogger 1 installed! Launch 'frogger-desktop' from your app menu."
    exit 0
  else
    DEST="${HOME}/.local/bin/Frogger.AppImage"
    mkdir -p "${HOME}/.local/bin"
    mv "$TMP_FILE" "$DEST"
    chmod +x "$DEST"
    echo "Installed to ${DEST}. Launching..."
    "$DEST" &
    exit 0
  fi
fi

# Fallback: install Python desktop package directly if release assets are still building
echo "Prebuilt installer not found yet; installing Frogger 1 Desktop via Python..."
INSTALL_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/frogger/app"
mkdir -p "$INSTALL_DIR"
python3 -m venv "${INSTALL_DIR}/.venv"
"${INSTALL_DIR}/.venv/bin/pip" install --upgrade pip
"${INSTALL_DIR}/.venv/bin/pip" install "git+https://github.com/${REPO}.git#subdirectory=backend[lan]"
echo "Frogger 1 installed! Launching..."
exec "${INSTALL_DIR}/.venv/bin/frogger-desktop" --desktop-mode
