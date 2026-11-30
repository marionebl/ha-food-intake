#!/usr/bin/env bash
# Builds, signs and imports the assistant shortcuts on a Mac.
# Usage: curl -fsSL <raw url> | bash   or   ./install.sh [target-dir]
set -euo pipefail

REPO="https://github.com/marionebl/ha-food-intake.git"
BRANCH="shortcuts"
DIR="${1:-$HOME/ha-food-intake}"

# The helpers must exist before the shortcuts that call them by name.
ORDER=(
  "Assistant Config" "Assistant Say" "Assistant Listen" "Health Sync" "Assistant"
  "Log Food" "Food Snap" "Shopping List" "Inventory" "Log Weight" "Food Budget"
)

if [[ "$(uname)" != "Darwin" ]]; then
  echo "Signing needs macOS. Run this on your Mac." >&2
  exit 1
fi

if ! command -v brew >/dev/null; then
  echo "Homebrew is missing. Install it from https://brew.sh first." >&2
  exit 1
fi

if ! command -v cherri >/dev/null; then
  echo "==> Installing Cherri"
  brew tap electrikmilk/cherri
  brew install electrikmilk/cherri/cherri
fi
cherri --version || true

# The repo is public; an empty credential helper keeps work credentials out of it.
if [[ -d "$DIR/.git" ]]; then
  echo "==> Updating $DIR"
  git -C "$DIR" -c credential.helper= fetch origin "$BRANCH"
  git -C "$DIR" checkout -q "$BRANCH"
  git -C "$DIR" -c credential.helper= pull --ff-only origin "$BRANCH"
else
  echo "==> Cloning into $DIR"
  git -c credential.helper= clone -b "$BRANCH" "$REPO" "$DIR"
fi

cd "$DIR/shortcuts"
echo "==> Compiling and signing"
make clean >/dev/null
make

for name in "${ORDER[@]}"; do
  if [[ ! -f "$name.shortcut" ]]; then
    echo "Missing signed file: $name.shortcut" >&2
    exit 1
  fi
done

echo
echo "==> Importing. Click 'Add Shortcut' in each dialog."
echo "    Assistant Config asks for: Home Assistant URL (no slash at the end),"
echo "    a new long-lived token, and your ElevenLabs API key."
echo "    If a shortcut already exists, choose 'Replace'."
for name in "${ORDER[@]}"; do
  open "$name.shortcut"
  read -r -p "    Added '$name'? Press Enter for the next one. " </dev/tty
done

echo
echo "Done. iCloud syncs the shortcuts to the iPhone within a minute."
