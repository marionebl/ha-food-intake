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

if ! command -v go >/dev/null && ! command -v brew >/dev/null; then
  echo "Go and Homebrew are missing. Install Homebrew from https://brew.sh first." >&2
  exit 1
fi

if ! command -v go >/dev/null; then
  echo "==> Installing Go"
  brew install go
fi

# Release v2.4.0 cannot compile these files (file form fields, base64 options).
# Pin the commit the files were checked against; Go fetches the toolchain it needs.
CHERRI_COMMIT="79fa95a6e18420312f6b70083a967c4d452e38c2"
CHERRI_BIN="$HOME/.local/share/cherri-$CHERRI_COMMIT"
if [[ ! -x "$CHERRI_BIN/cherri" ]]; then
  echo "==> Building Cherri at ${CHERRI_COMMIT:0:7}"
  GOBIN="$CHERRI_BIN" GOTOOLCHAIN=auto go install "github.com/electrikmilk/cherri@$CHERRI_COMMIT"
fi
export PATH="$CHERRI_BIN:$PATH"
echo "==> Using $(command -v cherri)"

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

# Address and secrets stay out of the public repo: they are kept on this Mac
# and put into Assistant Config only for the build. Import questions crashed the import.
CONF_DIR="$HOME/.config/assistant-shortcuts"
mkdir -p "$CONF_DIR"
chmod 700 "$CONF_DIR"

# setting <file> <env value> <label> <hidden: yes/no>
setting() {
  local file="$CONF_DIR/$1" value="$2" label="$3" hidden="$4"
  if [[ -n "$value" ]]; then
    printf '%s' "$value" >"$file"
  elif [[ ! -s "$file" ]]; then
    if [[ "$hidden" == yes ]]; then
      read -r -s -p "$label: " value </dev/tty
      echo
    else
      read -r -p "$label: " value </dev/tty
    fi
    printf '%s' "$value" >"$file"
  fi
  chmod 600 "$file"
  if [[ ! -s "$file" ]]; then
    echo "$label is empty." >&2
    exit 1
  fi
}
setting ha_url "${HA_URL:-}" "Home Assistant remote address (https://….ui.nabu.casa)" no
setting ha_token "${HA_TOKEN:-}" "Home Assistant long-lived access token" yes
setting xi_key "${XI_KEY:-}" "ElevenLabs API key" yes

HA_URL_VALUE="$(cat "$CONF_DIR/ha_url")"
HA_URL_VALUE="${HA_URL_VALUE%/}"
HA_TOKEN_VALUE="$(cat "$CONF_DIR/ha_token")"
XI_KEY_VALUE="$(cat "$CONF_DIR/xi_key")"

cp assistant-config.cherri assistant-config.cherri.orig
trap 'mv -f "$DIR/shortcuts/assistant-config.cherri.orig" "$DIR/shortcuts/assistant-config.cherri" 2>/dev/null || true' EXIT
# Secrets go in as lines of 32 characters; Assistant Config joins them again.
# perl instead of sed, because BSD sed on macOS handles new lines in a replacement differently.
V_URL="$HA_URL_VALUE" \
V_TOK="$(printf '%s' "$HA_TOKEN_VALUE" | fold -w 32)" \
V_KEY="$(printf '%s' "$XI_KEY_VALUE" | fold -w 32)" \
  perl -pe 's/__HA_URL__/$ENV{V_URL}/g; s/__HA_TOKEN__/$ENV{V_TOK}/g; s/__XI_KEY__/$ENV{V_KEY}/g' \
  assistant-config.cherri.orig >assistant-config.cherri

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
echo "    Assistant Config has no questions: the values come from ~/.config/assistant-shortcuts."
echo "    If a shortcut already exists, choose 'Replace'."
for name in "${ORDER[@]}"; do
  open "$name.shortcut"
  read -r -p "    Added '$name'? Press Enter for the next one. " </dev/tty
done

echo
echo "Done. iCloud syncs the shortcuts to the iPhone within a minute."
