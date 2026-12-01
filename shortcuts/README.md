# Assistant shortcuts

Self-contained shortcuts share one source file, `core.cherri`, which each of them
includes. None of them calls another shortcut. All work on iPhone, Mac and HomePod (Siri).
The Cherri sources compile to Apple Shortcuts with `cherri`.

## Install

Run the command under Update. It asks once for the Home Assistant address and token
and keeps them in `~/.config/assistant-shortcuts`. The script fills them into `core.cherri`
at build time, so every shortcut contains the token. Keep them private, and never commit a filled file.
Say "Hey Siri, Log Food" (or another name) to start by voice.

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
| Snack Idea | Get one snack suggestion that fits the budget left today, from what is at home; say yes to log it |
| I used | Alias in the folder Aliases: remove items from the inventory |
| I bought | Alias: add items you bought to the inventory |
| I brought | Alias: add items you brought home to the inventory |
| We need | Alias: add items to the shopping list |
| I'm hungry, What to eat, What to snack, Any snack ideas | Aliases of Snack Idea |
| We are late, We are ahead | School routine: the kids report that they are late or ahead. Calls input_boolean.turn_on in HA; the departure announcements react. Built from report.cherri, not core.cherri |
| We are not going today | Stops the school routine for today (script.departure_stop): no announcements, playlist off |
| Gute Nacht | Starts the kids' bedtime routine in HA (script.bedtime_start, 7 minutes per step). A menu picks the first step (Pyjamas, Teeth, Sandmann, Bed), so a late start skips earlier steps. Built from bedtime.cherri, not core.cherri. Calls the request shortcut "Ha request" (Run Shortcut), which holds the address and token |
| Bettzeit | Alias of Gute Nacht without the menu: starts at the pyjamas step at once (works on HomePod) |
| Food Snap | One photo for the food log: camera with shutter button on iPhone, any image file on Mac |
| Talk to Claude | Free conversation with the Claude agent in Home Assistant; goes on while Claude asks, up to 20 rounds |

The entry shortcuts accept images and text from the share sheet. Without input they
start by Siri and ask what to do. Budget takes text only and asks no start question.

## Modes

The shared core picks one mode per run. At the end of each run, an iPhone writes new values to Apple Health.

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
- No camera, no screen and no Health on HomePod. Photo and Health do nothing there.
- Dictate Text and Record Audio do not work on HomePod, so it always uses Ask for Input.
- Values logged on a HomePod or Mac reach Apple Health at the end of the next iPhone run.

## Mac notes

The Mac has no camera action, so Photo opens the photo picker. Health does nothing on a Mac.

## Update

Run the same command again. It builds and imports only the shortcuts whose source changed
(state in `~/.config/assistant-shortcuts/installed`), and it reuses the saved address and token.

```sh
curl -fsSL https://raw.githubusercontent.com/marionebl/ha-food-intake/shortcuts/shortcuts/install.sh | bash -s -- [--force] [--all]
```

- `--force`: ask for the Home Assistant address and token again.
- `--all`: build and import all shortcuts.
- For each import the script opens the dialog. After 'Add Shortcut' it goes on by itself once the new shortcut shows up. Esc skips. A skipped shortcut, or one that is missing in Shortcuts, comes again next time.
- A change to `core.cherri` imports all seven again.
- The import can add a second shortcut with the same name. So the script notes the shortcuts with that name (and numbered copies like "Log Food 1") before the import and deletes exactly those after it. They go to Recently Deleted.
- Old helpers (Assistant, Assistant Say, Assistant Listen, Health Sync, Assistant Config) are no longer used. The script lists those it finds; delete them by hand.
