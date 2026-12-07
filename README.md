# Pinterest Photo Saver

A small macOS desktop app for saving photos from a public Pinterest board.

## Install

Download `Pinterest.Photo.Saver.dmg` from the [latest release](https://github.com/FeyJensen/Pinterest-Board-Photo-Saver/releases/latest), open it, and drag the app into Applications. The app includes Python and supports Apple Silicon and Intel Macs.

The current build is ad-hoc signed, not signed with an Apple Developer ID or notarized. macOS may block it on another Mac, especially after downloading it. To distribute it reliably, an Apple Developer account and a Developer ID Application certificate are needed to sign and notarize a release.

## Use

1. Open Pinterest Photo Saver.
2. Paste a board URL such as `https://www.pinterest.com/username/board-name/`. Regional links such as `https://it.pinterest.com/username/board-name/` also work.
3. Choose an existing folder and click **Save my photos**. Keep the app open until it finishes.

Photos are saved directly in your chosen folder as `pinterest-<pin ID>.<extension>`. Existing files with the same pin ID are skipped, so you can rerun a download in the same folder to retry failed photos. The app attempts the original photo first and falls back to the largest available preview if the original is missing or Pinterest rejects it.

Only public boards are supported; no Pinterest login is used. For video and story pins, the app saves the available cover image as a photo, not the video or individual story pages. If no cover is available, the pin is reported as failed. Pinterest may restrict access or change its services: when the entire board cannot be retrieved, the app saves the accessible photos and displays a warning. A board's preview may contain only a portion of its pins. Download only material you have permission to save and use.

## Build from source

On macOS, use a universal2 Python 3 installation with Tk 8.6 or newer, such as Python from python.org:

```sh
python3 -m venv .build-venv
.build-venv/bin/python -m pip install -r requirements-build.txt
PYTHON=.build-venv/bin/python ./build-macos.sh
```

The script produces the app and disk image in `dist/`. It does not sign with a Developer ID or submit to Apple for notarization. Move or remove the previous disk image and `build/dmg-root` before rebuilding. To run from source instead, double-click `Open Pinterest Photo Saver.command` or run `python3 pinterest_saver.py`. If the Python installation reports a certificate verification error, install its trusted certificates rather than disabling TLS verification.

Run the tests with `python3 -m unittest -v`.
# Pinterest-Board-Photo-Saver
