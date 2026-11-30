# Food shortcuts

Three Apple Shortcuts, written in [Cherri](https://github.com/electrikmilk/cherri).

- Food Log: the core flow. Photo or text in, Home Assistant asks questions until the meal is logged.
- Food Snap: takes one photo and runs Food Log. iPhone only.
- Food Say: speaks or shows one message. Food Log calls it by name.

Keep these names exactly: "Food Log", "Food Snap", "Food Say".

## Build on the Mac

1. Install Cherri: `brew install cherri`, or build it from source with Go.
2. In this folder run `make`. It compiles and signs all three files.
3. `make check` compiles without signing. It also works on Linux.

## Install

1. AirDrop the signed `.shortcut` files to the iPhone, or put them in iCloud Drive.
2. Import all three. The names must stay "Food Log", "Food Snap" and "Food Say".
3. On import, Food Log and Food Say each ask for the token. Paste your Home Assistant long-lived token. The token is never in this repo.

## Modes

Food Log chooses the mode from the device.

- `homepod`: the device model contains "HomePod". Siri speaks. Dictate Text does not work on HomePod, so Ask for Input is used.
- `voice`: volume is 0.3 or higher. Questions are spoken with ElevenLabs. Answers are dictated.
- `text`: volume is below 0.3. Notifications and typed answers. Yes/No questions use a menu.

On the Mac the volume check is not verified. If it fails, Food Log may pick a wrong mode.

## HomePod

Say "Hey Siri, Food Log". Siri asks "What did you eat?" and reads each question. There is no camera on HomePod, so use text or voice answers only.

## Test

1. Run Food Log from the Shortcuts app with no input. Answer the question.
2. Share a food photo to Food Log from the share sheet.
3. Run Food Snap on the iPhone.
4. Say "Hey Siri, Food Log" to a HomePod.
