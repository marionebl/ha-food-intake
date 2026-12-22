#!/usr/bin/env bash
# Builds, signs and imports the assistant shortcuts on a Mac.
# Usage: curl -fsSL <raw url> | bash -s -- [--force] [--all] [target-dir]
#   --force  ask for the Home Assistant address and token again
#   --all    build and import all shortcuts, not only the changed ones
#   --export <folder>  only build and sign the files into the folder, no import (works without iCloud)
#   --only <name>      with --export: only this shortcut, can be repeated
set -euo pipefail

FORCE_CREDS=0
ALL=0
TARGET=""
EXPORT_DIR=""
ONLY=()
while [[ $# -gt 0 ]]; do
  case "$1" in
    --force) FORCE_CREDS=1 ;;
    --all) ALL=1 ;;
    --export) EXPORT_DIR="${2:?--export needs a folder}"; shift ;;
    --only) ONLY+=("${2:?--only needs a name}"); shift ;;
    -*) echo "Unknown option: $1" >&2; exit 1 ;;
    *) TARGET="$1" ;;
  esac
  shift
done

REPO="https://github.com/marionebl/ha-food-intake.git"
BRANCH="shortcuts"
DIR="${TARGET:-$HOME/ha-food-intake}"

# Every entry shortcut is self-contained: no Run Shortcut action, so no helpers and no order.
ORDER=(
  "RPC Timeout Test"
  "Log Food" "Food Snap" "Shopping List" "Inventory" "Log Weight" "Food Budget" "Snack Idea" "Talk to Claude"
  "I used" "I bought" "I brought" "We need"
  "I'm hungry" "What to eat" "What to snack" "Any snack ideas"
  "We are late" "We are ahead" "We are not going today"
  "Gute Nacht" "Bettzeit" "Sync Workouts" "Sync Health"
)
# Short Siri phrases: Inventory or Shopping List with the action already known, or Snack Idea.
ALIASES=("I used" "I bought" "I brought" "We need" "I'm hungry" "What to eat" "What to snack" "Any snack ideas" "Bettzeit")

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

# Address and token stay out of the public repo: they are kept on this Mac
# and put into core.cherri only for the build. Import questions crashed the import.
CONF_DIR="$HOME/.config/assistant-shortcuts"
mkdir -p "$CONF_DIR"
chmod 700 "$CONF_DIR"

# setting <file> <env value> <label> <hidden: yes/no> [optional]
# An optional setting that is left empty is stored as "-".
setting() {
  local file="$CONF_DIR/$1" value="$2" label="$3" hidden="$4" optional="${5:-}"
  if [[ -n "$value" ]]; then
    printf '%s' "$value" >"$file"
  elif [[ "$FORCE_CREDS" == 1 || ! -s "$file" ]]; then
    if [[ "$hidden" == yes ]]; then
      read -r -s -p "$label: " value </dev/tty
      echo
    else
      read -r -p "$label: " value </dev/tty
    fi
    [[ -z "$value" && -n "$optional" ]] && value="-"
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

# Filled-in files have the token, so the trap puts the placeholder files back on any exit.
FILLED=($(grep -l '__HA_' ./*.cherri))
for f in "${FILLED[@]}"; do cp "$f" "$f.orig"; done
trap 'cd "$DIR/shortcuts" && for f in "${FILLED[@]}"; do mv -f "$f.orig" "$f" 2>/dev/null || true; done' EXIT
# The values go into a Cherri string without escaping, so only allow characters that need none.
if [[ ! "$HA_URL_VALUE" =~ ^https://[A-Za-z0-9.:/_-]+$ ]]; then
  echo "The Home Assistant address must look like https://….ui.nabu.casa. Run again with --force." >&2
  exit 1
fi
if [[ ! "$HA_TOKEN_VALUE" =~ ^[A-Za-z0-9._-]+$ ]]; then
  echo "The token has unexpected characters. Enter it without 'Bearer'. Run again with --force." >&2
  exit 1
fi
# perl instead of sed: BSD sed on macOS and GNU sed differ, and the values come from the environment.
for f in "${FILLED[@]}"; do
  V_URL="$HA_URL_VALUE" V_TOK="$HA_TOKEN_VALUE" \
    perl -pe 's/__HA_URL__/$ENV{V_URL}/g; s/__HA_TOKEN__/$ENV{V_TOK}/g' "$f.orig" >"$f"
done

# Only shortcuts whose source changed are built and imported again. The hash covers the
# shortcut source, the filled-in core.cherri and the compiler commit; signed files differ on every build, so they cannot be compared.
# Shortcuts sync between the devices, so one state is enough.
STATE_FILE="$CONF_DIR/installed"
if [[ -f "$CONF_DIR/installed-mac" && ! -f "$STATE_FILE" ]]; then
  mv "$CONF_DIR/installed-mac" "$STATE_FILE"
fi
rm -f "$CONF_DIR/installed-iphone"
touch "$STATE_FILE"
chmod 600 "$STATE_FILE"

source_of() {
  grep -l -x "#define name $1" ./*.cherri | head -n 1
}
hash_of() {
  # The report entries include report.cherri, the bedtime entries bedtime.cherri, the others core.cherri.
  local shared=core.cherri
  [[ "$(grep -c "include 'report.cherri'" "$1")" != 0 ]] && shared=report.cherri
  [[ "$(grep -c "include 'bedtime.cherri'" "$1")" != 0 ]] && shared=bedtime.cherri
  { printf '%s\n' "$CHERRI_COMMIT"; cat "$1" "$shared"; } | shasum -a 256 | cut -d' ' -f1
}
installed_hash() {
  awk -F'\t' -v n="$1" '$1 == n { h = $2 } END { print h }' "$STATE_FILE"
}
record() {
  { awk -F'\t' -v n="$1" '$1 != n' "$STATE_FILE"; printf '%s\t%s\n' "$1" "$2"; } >"$STATE_FILE.new"
  mv "$STATE_FILE.new" "$STATE_FILE"
  chmod 600 "$STATE_FILE"
}

# "Replace" does not always happen: the import can add a second shortcut with the same name.
# So the script notes the IDs of the shortcuts with that name (and numbered copies like "Name 1")
# before the import, and deletes exactly those after it. The new one is the only ID not noted.
# The shortcuts CLI lists the library as "Name (ID)" in one call, as the app shows it.
LIBRARY=""
load_library() {
  LIBRARY="$(shortcuts list --show-identifiers 2>/dev/null \
    | sed -nE 's/^(.*) \(([0-9A-Fa-f-]{36})\)$/\2\t\1/p' || true)"
}
# IDs of the shortcut with exactly this name and of its numbered copies ("Name 1", "Name 2").
ids_of() {
  printf '%s\n' "$LIBRARY" | awk -F'\t' -v n="$1" '
    $2 == n { print $1; next }
    index($2, n " ") == 1 && substr($2, length(n) + 2) ~ /^[0-9]+$/ { print $1 }'
}
delete_ids() {
  [[ $# -gt 0 ]] || return 0
  osascript - "$@" <<'APPLESCRIPT'
on run argv
  tell application "Shortcuts"
    repeat with sid in argv
      delete (first shortcut whose id is (contents of sid))
    end repeat
  end tell
end run
APPLESCRIPT
}

# Aliases go into the Shortcuts folder "Aliases". Shortcuts' AppleScript dictionary has a
# writable "folder" property on each shortcut; a new folder is made if needed.
sort_aliases() {
  osascript - "${ALIASES[@]}" <<'APPLESCRIPT' >/dev/null || echo "    Could not move the aliases to the folder Aliases. Move them by hand." >&2
on run argv
  tell application "Shortcuts"
    if not (exists folder "Aliases") then make new folder with properties {name:"Aliases"}
    repeat with a in argv
      if exists shortcut (contents of a) then set folder of shortcut (contents of a) to folder "Aliases"
    end repeat
  end tell
end run
APPLESCRIPT
}

# The old helper shortcuts are not used any more. The script never deletes them.
report_old_helpers() {
  local found=() old
  for old in "Assistant" "Assistant Say" "Assistant Listen" "Health Sync" "Assistant Config"; do
    [[ -n "$(printf '%s\n' "$LIBRARY" | awk -F'\t' -v n="$old" '$2 == n')" ]] && found+=("$old")
  done
  if [[ ${#found[@]} -gt 0 ]]; then
    echo
    echo "These old helper shortcuts are no longer used and can be deleted by hand: $(IFS=,; echo "${found[*]}" | sed 's/,/, /g')"
  fi
}

if [[ -n "$EXPORT_DIR" ]]; then
  # No Shortcuts library access: build, sign and write the files. The user imports them by hand.
  mkdir -p "$EXPORT_DIR"
  EXPORT_DIR="$(cd "$EXPORT_DIR" && pwd)"
  names=("${ORDER[@]}")
  [[ ${#ONLY[@]} -gt 0 ]] && names=("${ONLY[@]}")
  make clean >/dev/null
  for name in "${names[@]}"; do
    src="$(source_of "$name")"
    if [[ -z "$src" ]]; then
      echo "No source file defines '$name'." >&2
      exit 1
    fi
    cherri "$src" --skip-sign >/dev/null
    rm -f "$EXPORT_DIR/$name.shortcut"
    shortcuts sign -m people-who-know-me -i "${name}_unsigned.shortcut" -o "$EXPORT_DIR/$name.shortcut"
    echo "    $EXPORT_DIR/$name.shortcut"
  done
  echo "Done. The files have the token: send them only to your own devices."
  exit 0
fi

load_library
if [[ -z "$LIBRARY" ]]; then
  echo "Could not read the Shortcuts library with 'shortcuts list --show-identifiers'." >&2
  exit 1
fi
CHANGED=()
for name in "${ORDER[@]}"; do
  src="$(source_of "$name")"
  if [[ -z "$src" ]]; then
    echo "No source file defines '$name'." >&2
    exit 1
  fi
  if [[ "$ALL" == 1 || "$(hash_of "$src")" != "$(installed_hash "$name")" ]]; then
    CHANGED+=("$name")
    continue
  fi
  # Recorded as installed but missing, or there as more than one copy: import it again, which
  # also removes the copies.
  copies="$(ids_of "$name" | grep -c . || true)"
  if [[ "$copies" != 1 ]]; then
    echo "    '$name': $copies copies in Shortcuts."
    CHANGED+=("$name")
    continue
  fi
done

if [[ ${#CHANGED[@]} -eq 0 ]]; then
  echo "==> All shortcuts are up to date. --all imports them all again."
  sort_aliases
  report_old_helpers
  exit 0
fi

echo "==> Compiling: ${CHANGED[*]}"
make clean >/dev/null
for name in "${CHANGED[@]}"; do
  cherri "$(source_of "$name")" --skip-sign >/dev/null
  if [[ ! -f "${name}_unsigned.shortcut" ]]; then
    echo "Missing compiled file: ${name}_unsigned.shortcut" >&2
    exit 1
  fi
done

# Rename a shortcut by ID (an import that finds the name taken adds "Name 1").
rename_id() {
  osascript - "$1" "$2" <<'APPLESCRIPT'
on run argv
  tell application "Shortcuts" to set name of (first shortcut whose id is (item 1 of argv)) to (item 2 of argv)
end run
APPLESCRIPT
}

echo "==> Importing ${#CHANGED[@]} shortcut(s)."
for name in "${CHANGED[@]}"; do
  load_library
  # Old copies go first, so the import gets the plain name and no "Replace" or "Name 1" happens.
  old_ids=()
  while IFS= read -r line; do
    [[ -n "$line" ]] && old_ids+=("$line")
  done < <(ids_of "$name" || true)
  if [[ ${#old_ids[@]} -gt 0 ]]; then
    delete_ids "${old_ids[@]}" || true
    load_library
    if [[ -n "$(ids_of "$name" || true)" ]]; then
      echo "Shortcuts did not delete the old '$name'. Delete every copy of it by hand, then run again." >&2
      exit 1
    fi
    echo "    Deleted ${#old_ids[@]} old '$name' (they go to Recently Deleted)."
  fi
  rm -f "$name.shortcut"
  shortcuts sign -m people-who-know-me -i "${name}_unsigned.shortcut" -o "$name.shortcut"
  open "$name.shortcut"
  printf "    '%s': click 'Add Shortcut' (goes on by itself); Esc skips. " "$name"
  new_id=""
  skipped=0
  while true; do
    k=""
    if IFS= read -r -s -n1 -t 1 k </dev/tty; then
      if [[ "$k" == $'\e' ]]; then
        # Arrow keys also start with Esc: drain the rest of such a sequence and keep waiting.
        rest=""
        IFS= read -r -s -n2 -t 0.05 rest </dev/tty || true
        if [[ -z "$rest" ]]; then skipped=1; break; fi
      fi
    fi
    load_library
    new_id="$(ids_of "$name" | head -n 1)"
    [[ -n "$new_id" ]] && break
  done
  if [[ $skipped == 1 ]]; then
    echo "skipped (it is missing now and comes again next run)"
    continue
  fi
  echo "added"
  # The plain name must be free now; if the import still chose "Name 1", rename it.
  current="$(printf '%s\n' "$LIBRARY" | awk -F'\t' -v i="$new_id" '$1 == i { print $2 }')"
  if [[ "$current" != "$name" ]]; then
    rename_id "$new_id" "$name" || echo "    Could not rename '$current' to '$name'. Rename it by hand." >&2
  fi
  record "$name" "$(hash_of "$(source_of "$name")")"
done


sort_aliases

# Every shortcut must now exist exactly once.
load_library
problems=0
for name in "${ORDER[@]}"; do
  n="$(ids_of "$name" | grep -c . || true)"
  exact="$(printf '%s\n' "$LIBRARY" | awk -F'\t' -v n="$name" '$2 == n' | grep -c . || true)"
  if [[ "$n" != 1 || "$exact" != 1 ]]; then
    echo "    Problem: '$name' has $n copies ($exact with exactly this name)." >&2
    problems=1
  fi
done
if [[ $problems == 1 ]]; then
  echo "    Run again with --all to import them again." >&2
fi

report_old_helpers

echo
echo "Done."
