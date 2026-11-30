#!/usr/bin/env bash
# Builds, signs and imports the assistant shortcuts on a Mac.
# Usage: curl -fsSL <raw url> | bash -s -- [--force] [--all] [target-dir]
#   --force  ask for the Home Assistant address and token again
#   --all    build and import all shortcuts, not only the changed ones
#   --icloud copy the signed files to iCloud Drive and import them on the iPhone
#            (the Mac import preview of macOS 26.7 crashes on some shortcuts)
set -euo pipefail

FORCE_CREDS=0
ALL=0
ICLOUD=0
TARGET=""
for arg in "$@"; do
  case "$arg" in
    --force) FORCE_CREDS=1 ;;
    --all) ALL=1 ;;
    --icloud) ICLOUD=1 ;;
    -*) echo "Unknown option: $arg" >&2; exit 1 ;;
    *) TARGET="$arg" ;;
  esac
done

REPO="https://github.com/marionebl/ha-food-intake.git"
BRANCH="shortcuts"
DIR="${TARGET:-$HOME/ha-food-intake}"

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
# and written to the iCloud config file that Assistant Config reads. Import questions crashed the import.
CONF_DIR="$HOME/.config/assistant-shortcuts"
mkdir -p "$CONF_DIR"
chmod 700 "$CONF_DIR"

# setting <file> <env value> <label> <hidden: yes/no>
setting() {
  local file="$CONF_DIR/$1" value="$2" label="$3" hidden="$4"
  if [[ -n "$value" ]]; then
    printf '%s' "$value" >"$file"
  elif [[ "$FORCE_CREDS" == 1 || ! -s "$file" ]]; then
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

HA_URL_VALUE="$(cat "$CONF_DIR/ha_url")"
HA_URL_VALUE="${HA_URL_VALUE%/}"
HA_TOKEN_VALUE="$(cat "$CONF_DIR/ha_token")"

# Assistant Config reads iCloud Drive › Shortcuts › assistant/config.json.
# A token in a text field of the shortcut crashed the Mac import preview.
SHORTCUTS_DOCS="$HOME/Library/Mobile Documents/iCloud~is~workflow~my~workflows/Documents"
if [[ ! -d "$SHORTCUTS_DOCS" ]]; then
  echo "iCloud Drive › Shortcuts is missing. Turn on iCloud Drive and open the Shortcuts app once." >&2
  exit 1
fi
# The values go into JSON without escaping, so only allow characters that need none.
if [[ ! "$HA_URL_VALUE" =~ ^https://[A-Za-z0-9.:/_-]+$ ]]; then
  echo "The Home Assistant address must look like https://….ui.nabu.casa. Run again with --force." >&2
  exit 1
fi
if [[ ! "$HA_TOKEN_VALUE" =~ ^[A-Za-z0-9._-]+$ ]]; then
  echo "The token has unexpected characters. Enter it without 'Bearer'. Run again with --force." >&2
  exit 1
fi
mkdir -p "$SHORTCUTS_DOCS/assistant"
CONFIG_JSON="$SHORTCUTS_DOCS/assistant/config.json"
printf '{"base": "%s", "token": "%s"}\n' "$HA_URL_VALUE" "$HA_TOKEN_VALUE" >"$CONFIG_JSON.new"
chmod 600 "$CONFIG_JSON.new"
mv "$CONFIG_JSON.new" "$CONFIG_JSON"
echo "Wrote iCloud Drive › Shortcuts › assistant/config.json."

# Only shortcuts whose source changed are built and imported again. The hash covers the
# source and the compiler commit; signed files differ on every build, so they cannot be compared.
STATE_FILE="$CONF_DIR/installed"
touch "$STATE_FILE"
chmod 600 "$STATE_FILE"

source_of() {
  grep -l -x "#define name $1" ./*.cherri | head -n 1
}
hash_of() {
  { printf '%s\n' "$CHERRI_COMMIT"; cat "$1"; } | shasum -a 256 | cut -d' ' -f1
}
installed_hash() {
  awk -F'\t' -v n="$1" '$1 == n { h = $2 } END { print h }' "$STATE_FILE"
}
record() {
  { awk -F'\t' -v n="$1" '$1 != n' "$STATE_FILE"; printf '%s\t%s\n' "$1" "$2"; } >"$STATE_FILE.new"
  mv "$STATE_FILE.new" "$STATE_FILE"
  chmod 600 "$STATE_FILE"
}

CHANGED=()
for name in "${ORDER[@]}"; do
  src="$(source_of "$name")"
  if [[ -z "$src" ]]; then
    echo "No source file defines '$name'." >&2
    exit 1
  fi
  if [[ "$ALL" == 1 || "$(hash_of "$src")" != "$(installed_hash "$name")" ]]; then
    CHANGED+=("$name")
  fi
done

if [[ ${#CHANGED[@]} -eq 0 ]]; then
  echo "==> All shortcuts are up to date. --all imports them all again."
  exit 0
fi

echo "==> Compiling and signing: ${CHANGED[*]}"
make clean >/dev/null
for name in "${CHANGED[@]}"; do
  cherri "$(source_of "$name")"
  if [[ ! -f "$name.shortcut" ]]; then
    echo "Missing signed file: $name.shortcut" >&2
    exit 1
  fi
done

if [[ "$ICLOUD" == 1 ]]; then
  DROP="$HOME/Library/Mobile Documents/com~apple~CloudDocs/Shortcuts Import"
  mkdir -p "$DROP"
  rm -f "$DROP"/*.shortcut
  for name in "${CHANGED[@]}"; do
    cp "$name.shortcut" "$DROP/"
  done
  echo
  echo "==> Copied ${#CHANGED[@]} shortcut(s) to iCloud Drive > Shortcuts Import."
  echo "    On the iPhone: Files > iCloud Drive > Shortcuts Import. Tap each file in this order,"
  echo "    then 'Add Shortcut' or 'Replace':"
  for name in "${CHANGED[@]}"; do
    echo "      - $name"
  done
  read -r -p "    Imported all of them on the iPhone? [y/N] " answer </dev/tty
  if [[ "$answer" == "y" || "$answer" == "Y" ]]; then
    for name in "${CHANGED[@]}"; do
      record "$name" "$(hash_of "$(source_of "$name")")"
    done
  fi
else
  echo
  echo "==> Importing ${#CHANGED[@]} shortcut(s). Click 'Add Shortcut' or 'Replace' in each dialog."
  for name in "${CHANGED[@]}"; do
    open "$name.shortcut"
    read -r -p "    Added '$name'? Press Enter for the next one (type 's' if you skipped it). " answer </dev/tty
    if [[ "$answer" != "s" ]]; then
      record "$name" "$(hash_of "$(source_of "$name")")"
    fi
  done
fi

echo
echo "Done. iCloud syncs the shortcuts to the iPhone within a minute."
