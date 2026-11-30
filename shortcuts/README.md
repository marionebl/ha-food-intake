# Assistant shortcuts

One assistant loop serves five entry shortcuts. All of them work on iPhone, Mac and
HomePod (Siri). The Cherri sources compile to Apple Shortcuts with `cherri`.

## Install

Install in this order, because each shortcut calls the ones before it by name.

1. **Assistant Config**: made by hand once on each account, in the folder **Secrets**:
   Text (token) → Set Variable `token`, Text (address) → Set Variable `base`,
   Dictionary `base`/`token` → Set Variable `cfg`, Stop and Output `cfg`.
   `install.sh` skips it, because its import preview crashes Shortcuts on macOS 26.7.
   `--with-config` builds it from the saved address and token anyway.
2. **Assistant Say**, **Assistant Listen**, **Health Sync**: helpers.
3. **Assistant**: the core loop.
4. **Log Food**, **Shopping List**, **Inventory**, **Log Weight**, **Food Budget**, **Food Snap**, **Talk to Claude**.

Keep these names exactly, because shortcuts call each other by name. Say "Hey Siri, Log Food" (or another entry name) to start by voice.

Secrets live only in the Shortcuts app on your devices. They never go in this repository.

```
make check   # compile all files without signing, works on any OS
make         # compile and sign, needs macOS
```

## What each shortcut does

| Shortcut | Purpose |
| --- | --- |
| Log Food | Log food and water by voice, text or photo |
| Shopping List | Add or remove shopping list items |
| Inventory | Add or remove inventory items |
| Log Weight | Log your weight (say it, type it or photo of the scale) |
| Food Budget | Ask how many kilocalories and how much water are left today |
| Food Snap | One photo for the food log: camera with shutter button on iPhone, any image file on Mac |
| Talk to Claude | Free conversation with the Claude agent in Home Assistant; goes on while Claude asks, up to 20 rounds |
| Assistant | Core loop: start, up to 6 rounds with Home Assistant, exit, Health sync |
| Assistant Say | Show or speak one text (ElevenLabs voice, Siri voice as fallback) |
| Assistant Listen | Get one answer (ElevenLabs speech-to-text through Home Assistant, Dictate Text as fallback) |
| Health Sync | Write new values to Apple Health (iPhone only), then mark them as synced |
| Assistant Config | Has the address and the token in one action (folder Secrets) |

The entry shortcuts accept images and text from the share sheet. Without input they
start by Siri and ask what to do. Budget takes text only and asks no start question.

## Modes

The core picks one mode per run.

- `homepod`: the device model contains "HomePod". Prompts use Ask for Input, which Siri
  speaks and hears. The last answer is shown with Show Result, which Siri speaks.
- `voice`: the volume is 0.3 or higher. Text appears as a notification and is spoken
  with ElevenLabs. You answer by voice: record, tap to stop.
- `text`: the volume is below 0.3. Text appears as a notification. A menu starts the
  run (Speak, Type, Photo, Cancel). A proposal is shown in full as a menu title with
  Yes, No, Change and Stop.

## Leaving a loop

Choose Stop in a menu, cancel a prompt, stay silent, or say "stop", "abbrechen",
"cancel", "fertig" or "done" as the whole answer.

## HomePod notes

- Personal shortcuts must be enabled for the HomePod in the Home app.
- No camera, no screen and no Health on HomePod. Photo and Health Sync do nothing there.
- Dictate Text and Record Audio do not work on HomePod, so it always uses Ask for Input.
- Values logged on a HomePod or Mac reach Apple Health at the next iPhone run of
  Health Sync. You can also run Health Sync as a personal automation on the iPhone.

## Mac notes

The Mac has no camera action, so Photo opens the photo picker. Health Sync does nothing on a Mac.

## Update

Run the same command again. It builds and imports only the shortcuts whose source changed
(state in `~/.config/assistant-shortcuts/installed`), and it reuses the saved address and token.

```sh
curl -fsSL https://raw.githubusercontent.com/marionebl/ha-food-intake/shortcuts/shortcuts/install.sh | bash -s -- [--force] [--all]
```

- `--force`: ask for the Home Assistant address and token again.
- `--all`: build and import all shortcuts.
- `--with-config`: also build and import Assistant Config. `--force` implies it.
- For each import the terminal asks: Enter imports, Esc skips. The script then clicks 'Replace' or 'Add Shortcut' (or 'Cancel' for a skip) through System Events. Give the terminal app Accessibility access (System Settings › Privacy & Security › Accessibility). Without it, or after 30 seconds, it asks you to click by hand. A skipped shortcut comes again next time.
- The import can add a second shortcut with the same name. So the script notes the shortcuts with that name (and numbered copies like "Log Food 1") before the import and deletes exactly those after it. They go to Recently Deleted. Then it sorts the helpers into the folder Helpers and Assistant Config into Secrets.
