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

# Run Shortcut actions need the target's ID (workflowIdentifier); with only the name, Shortcuts
# shows "Please choose a value for each parameter". The IDs exist only after the targets are
# imported, so each shortcut is compiled unsigned first, then linked and signed right before its import.
echo "==> Compiling: ${CHANGED[*]}"
make clean >/dev/null
for name in "${CHANGED[@]}"; do
  cherri "$(source_of "$name")" --skip-sign >/dev/null
  if [[ ! -f "${name}_unsigned.shortcut" ]]; then
    echo "Missing compiled file: ${name}_unsigned.shortcut" >&2
    exit 1
  fi
done

# Sets workflowIdentifier in every Run Shortcut action from the "id<TAB>name" lines in argument 2.
# Prints the names it could not find.
link_ids() {
  osascript -l JavaScript - "$1" "$2" <<'JXA'
ObjC.import('Foundation');
function run(argv) {
  const path = argv[0];
  const ids = {};
  argv[1].split('\n').forEach(l => { const [id, n] = l.split('\t'); if (id && n && !(n in ids)) ids[n] = id; });
  const data = $.NSData.dataWithContentsOfFile(path);
  const pl = $.NSPropertyListSerialization.propertyListWithDataOptionsFormatError(data, $.NSPropertyListMutableContainersAndLeaves, null, null);
  const actions = pl.objectForKey('WFWorkflowActions');
  const missing = [];
  for (let i = 0; i < actions.count; i++) {
    const a = actions.objectAtIndex(i);
    if (a.objectForKey('WFWorkflowActionIdentifier').js !== 'is.workflow.actions.runworkflow') continue;
    const wf = a.objectForKey('WFWorkflowActionParameters').objectForKey('WFWorkflow');
    if (!wf || !wf.objectForKey('workflowName')) continue;
    const n = wf.objectForKey('workflowName').js;
    if (ids[n]) wf.setObjectForKey($(ids[n]), 'workflowIdentifier'); else missing.push(n);
  }
  const out = $.NSPropertyListSerialization.dataWithPropertyListFormatOptionsError(pl, $.NSPropertyListBinaryFormat_v1_0, 0, null);
  out.writeToFileAtomically(path, true);
  return missing.join(', ');
}
JXA
}

echo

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
  # Callers of this shortcut are imported after it and link to the new ID.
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
  missing="$(link_ids "$PWD/${name}_unsigned.shortcut" "$LIBRARY")"
  [[ -z "$missing" ]] || echo "    Warning: '$name' runs shortcuts that are not in Shortcuts: $missing" >&2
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


echo
sort_folders

# Every shortcut must now exist exactly once, or the shortcuts that run it break.
load_library
problems=0
for name in "Assistant Config" "${ORDER[@]}"; do
  n="$(ids_of "$name" | grep -c . || true)"
  exact="$(printf '%s\n' "$LIBRARY" | awk -F'\t' -v n="$name" '$2 == n' | grep -c . || true)"
  if [[ "$n" != 1 || "$exact" != 1 ]]; then
    echo "    Problem: '$name' has $n copies ($exact with exactly this name)." >&2
    problems=1
  fi
done
if [[ $problems == 1 ]]; then
  echo "    Run again with --all to import them in order." >&2
fi

echo
echo "Done."
