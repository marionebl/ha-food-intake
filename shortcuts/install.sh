#!/usr/bin/env bash
# Builds, signs and imports the assistant shortcuts on a Mac.
# Usage: curl -fsSL <raw url> | bash -s -- [--force] [--all] [--with-config] [target-dir]
#   --force  ask for the Home Assistant address and token again
#   --all    build and import all shortcuts, not only the changed ones
#   --with-config  also build Assistant Config with the saved address and token
#                  (off by default: its import preview crashes Shortcuts on macOS 26.7,
#                  so it is kept by hand; --force implies it)
set -euo pipefail

FORCE_CREDS=0
ALL=0
WITH_CONFIG=0
TARGET=""
for arg in "$@"; do
  case "$arg" in
    --force) FORCE_CREDS=1; WITH_CONFIG=1 ;;
    --with-config) WITH_CONFIG=1 ;;
    --all) ALL=1 ;;
    -*) echo "Unknown option: $arg" >&2; exit 1 ;;
    *) TARGET="$arg" ;;
  esac
done

REPO="https://github.com/marionebl/ha-food-intake.git"
BRANCH="shortcuts"
DIR="${TARGET:-$HOME/ha-food-intake}"

# The helpers must exist before the shortcuts that call them by name.
ORDER=(
  "Assistant Say" "Assistant Listen" "Health Sync" "Assistant"
  "Log Food" "Food Snap" "Shopping List" "Inventory" "Log Weight" "Food Budget" "Talk to Claude"
)
if [[ "$WITH_CONFIG" == 1 ]]; then
  ORDER=("Assistant Config" "${ORDER[@]}")
fi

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
if [[ "$WITH_CONFIG" == 1 ]]; then
  setting ha_url "${HA_URL:-}" "Home Assistant remote address (https://….ui.nabu.casa)" no
  setting ha_token "${HA_TOKEN:-}" "Home Assistant long-lived access token" yes

  HA_URL_VALUE="$(cat "$CONF_DIR/ha_url")"
  HA_URL_VALUE="${HA_URL_VALUE%/}"
  HA_TOKEN_VALUE="$(cat "$CONF_DIR/ha_token")"

  cp assistant-config.cherri assistant-config.cherri.orig
  trap 'mv -f "$DIR/shortcuts/assistant-config.cherri.orig" "$DIR/shortcuts/assistant-config.cherri" 2>/dev/null || true' EXIT
  # The values go into a JSON string without escaping, so only allow characters that need none.
  if [[ ! "$HA_URL_VALUE" =~ ^https://[A-Za-z0-9.:/_-]+$ ]]; then
    echo "The Home Assistant address must look like https://….ui.nabu.casa. Run again with --force." >&2
    exit 1
  fi
  if [[ ! "$HA_TOKEN_VALUE" =~ ^[A-Za-z0-9._-]+$ ]]; then
    echo "The token has unexpected characters. Enter it without 'Bearer'. Run again with --force." >&2
    exit 1
  fi
  # perl instead of sed: BSD sed on macOS and GNU sed differ, and the values come from the environment.
  V_URL="$HA_URL_VALUE" V_TOK="$HA_TOKEN_VALUE" \
    perl -pe 's/__HA_URL__/$ENV{V_URL}/g; s/__HA_TOKEN__/$ENV{V_TOK}/g' \
    assistant-config.cherri.orig >assistant-config.cherri
fi

# Only shortcuts whose source changed are built and imported again. The hash covers the
# filled-in source and the compiler commit; signed files differ on every build, so they cannot be compared.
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

# Helpers and the secret go into folders; the entry shortcuts stay at the top level.
# The Shortcuts AppleScript dictionary has a writable "folder" property on each shortcut.
# Arguments: a folder name after "@", then the shortcuts for that folder.
sort_folders() {
  echo "==> Sorting into the folders Helpers and Secrets"
  osascript - @ "Helpers" "Assistant" "Assistant Say" "Assistant Listen" "Health Sync" \
    @ "Secrets" "Assistant Config" <<'APPLESCRIPT' || echo "    Could not sort them. Move them by hand." >&2
on run argv
  tell application "Shortcuts"
    set target to missing value
    set expectFolder to false
    repeat with item_ in argv
      set a to contents of item_
      if a is "@" then
        set expectFolder to true
      else if expectFolder then
        if not (exists folder a) then make new folder with properties {name:a}
        set target to folder a
        set expectFolder to false
      else if exists shortcut a then
        set folder of shortcut a to target
      end if
    end repeat
  end tell
end run
APPLESCRIPT
}

# "Replace" does not always happen: the import can add a second shortcut with the same name.
# So the script notes the IDs of the shortcuts with that name (and numbered copies like "Name 1")
# before the import, and deletes exactly those after it. The new one is the only ID not noted.
ids_of() {
  osascript - "$1" <<'APPLESCRIPT'
on run argv
  set base to item 1 of argv
  set found to {}
  tell application "Shortcuts"
    repeat with s in (every shortcut whose name is base or name starts with (base & " "))
      set nm to name of s as text
      set isCopy to (nm is base)
      if not isCopy then
        try
          set suffix to text ((length of base) + 2) thru -1 of nm
          set isCopy to ((suffix as integer) as text) is suffix
        end try
      end if
      if isCopy then set end of found to (id of s as text)
    end repeat
  end tell
  set AppleScript's text item delimiters to linefeed
  return found as text
end run
APPLESCRIPT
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
  # A Run Shortcut action links to the ID of its target. The import makes a new shortcut with a
  # new ID, so every caller of a re-imported shortcut must be imported again after it.
  # ORDER lists callees before callers, so one pass is enough.
  for dep in "${CHANGED[@]}"; do
    if grep -q "run(\"$dep\"" "$src"; then
      CHANGED+=("$name")
      break
    fi
  done
done

if [[ ${#CHANGED[@]} -eq 0 ]]; then
  echo "==> All shortcuts are up to date. --all imports them all again."
  sort_folders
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

echo
# Clicks a button of the import dialog through System Events: the first argument that exists wins.
# Needs Accessibility for the terminal app (System Settings > Privacy & Security > Accessibility).
# Prints the clicked button's name, or nothing after 30 seconds.
count_dialogs() {
  osascript <<'APPLESCRIPT' 2>/dev/null || echo 0
tell application "System Events"
  if not (exists process "Shortcuts") then return 0
  set n to 0
  tell process "Shortcuts"
    repeat with w in windows
      set t to ""
      try
        set t to name of w as text
      end try
      if t is "" or t is "missing value" then set n to n + 1
    end repeat
  end tell
  return n
end tell
APPLESCRIPT
}

click_button() {
  osascript - "$@" <<'APPLESCRIPT'
-- The import dialog is an unnamed window of Shortcuts. Only those are searched: walking the
-- library window's entire contents takes too long. "every button of entire contents" is not a
-- valid reference, so elements are checked one by one; SwiftUI buttons can carry their label in
-- AXTitle, AXDescription or name. If no button matches, Return (default button) or Esc (cancel)
-- goes to the dialog window instead.
on labelOf(e)
  tell application "System Events"
    repeat with attr in {"AXTitle", "AXDescription"}
      try
        set v to value of attribute (contents of attr) of e
        if v is not missing value and (v as text) is not "" then return v as text
      end try
    end repeat
    try
      set v to name of e
      if v is not missing value then return v as text
    end try
  end tell
  return ""
end labelOf

on dialogWindows()
  set found to {}
  tell application "System Events" to tell process "Shortcuts"
    repeat with w in windows
      set t to ""
      try
        set t to name of w as text
      end try
      if t is "" or t is "missing value" then set end of found to contents of w
    end repeat
  end tell
  return found
end dialogWindows

-- Argument 1: number of unnamed windows before the file was opened; the rest: button labels.
on run argv
  set baseline to (item 1 of argv) as integer
  set argv to rest of argv
  set wantCancel to (item 1 of argv is "Cancel")
  repeat 60 times
    tell application "System Events"
      if exists process "Shortcuts" then
        set wins to my dialogWindows()
        repeat with w in wins
          set els to {}
          try
            set els to entire contents of w
          end try
          repeat with wanted in argv
            repeat with e in els
              try
                if role of e is "AXButton" then
                  if my labelOf(e) is (contents of wanted) then
                    click e
                    return contents of wanted
                  end if
                end if
              end try
            end repeat
          end repeat
        end repeat
        if (count of wins) > baseline then
          tell application "Shortcuts" to activate
          delay 0.3
          tell process "Shortcuts"
            try
              perform action "AXRaise" of (item -1 of wins)
            end try
            if wantCancel then
              key code 53
              return "Esc key"
            else
              keystroke return
              return "Return key"
            end if
          end tell
        end if
      end if
    end tell
    delay 0.5
  end repeat
  return ""
end run
APPLESCRIPT
}

echo "==> Importing ${#CHANGED[@]} shortcut(s). Confirm each one here; the script clicks the dialog."
for name in "${CHANGED[@]}"; do
  old_ids=()
  while IFS= read -r line; do
    [[ -n "$line" ]] && old_ids+=("$line")
  done < <(ids_of "$name" || true)
  before="$(count_dialogs)"
  [[ "$before" =~ ^[0-9]+$ ]] || before=0
  open "$name.shortcut"
  printf "    Import '%s'? Enter imports, Esc skips. " "$name"
  key=""
  while true; do
    IFS= read -r -s -n1 key </dev/tty || key=""
    if [[ "$key" == $'\e' ]]; then
      # Arrow keys also start with Esc: drain the rest of such a sequence and ask again.
      rest=""
      IFS= read -r -s -n2 -t 0.05 rest </dev/tty || true
      [[ -z "$rest" ]] && break
    elif [[ -z "$key" ]]; then
      break
    fi
  done
  if [[ "$key" == $'\e' ]]; then
    echo "skipped"
  else
    echo "import"
  fi
  if [[ "$key" == $'\e' ]]; then
    answer="s"
    clicked="$(click_button "$before" "Cancel" "Don't Add" || true)"
    [[ -n "$clicked" ]] || echo "    Close the dialog for '$name' by hand."
  else
    clicked="$(click_button "$before" "Replace" "Add Shortcut" || true)"
    if [[ -n "$clicked" ]]; then
      echo "    Clicked '$clicked'."
      sleep 2
      answer=""
    else
      echo "    Could not click the dialog (no Accessibility access, or it did not open in 30 seconds)."
      read -r -p "    Click 'Add Shortcut' or 'Replace' by hand, then press Enter (type 's' if you skipped it). " answer </dev/tty
    fi
  fi
  if [[ "$answer" != "s" ]]; then
    # Only a new ID shows that the import added a copy. With "Replace" the ID can stay the same,
    # and then nothing is deleted.
    now_ids="$(ids_of "$name" || true)"
    new_count=0
    while IFS= read -r line; do
      [[ -z "$line" ]] && continue
      if [[ " ${old_ids[*]-} " != *" $line "* ]]; then
        new_count=$((new_count + 1))
      fi
    done <<<"$now_ids"
    if [[ $new_count -gt 0 && ${#old_ids[@]} -gt 0 ]]; then
      echo "    Deleting ${#old_ids[@]} older '$name' (they go to Recently Deleted)"
      delete_ids "${old_ids[@]}" || echo "    Could not delete the older '$name'. Delete it by hand." >&2
    fi
    left="$(ids_of "$name" | grep -c . || true)"
    if [[ "$left" != 1 ]]; then
      echo "    Warning: $left shortcuts named '$name' now. Keep the newest and delete the others." >&2
    fi
    record "$name" "$(hash_of "$(source_of "$name")")"
  fi
done


echo
sort_folders

echo
echo "Done."
