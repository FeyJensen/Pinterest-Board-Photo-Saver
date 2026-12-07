#!/bin/bash
set -euo pipefail

cd "$(dirname "$0")"
if [ "$(uname -s)" != "Darwin" ]; then
    echo "This build must be run on macOS." >&2
    exit 1
fi

python="${PYTHON:-python3}"
"$python" -c 'import tkinter; assert tkinter.TkVersion >= 8.6, "Tk 8.6 or newer is required"'
image="dist/Pinterest Photo Saver.dmg"
if [ -e "$image" ] || [ -e build/dmg-root ]; then
    echo "Previous disk-image build exists. Move or remove $image and build/dmg-root before rebuilding." >&2
    exit 1
fi
mkdir -p build dist
"$python" -m PyInstaller --noconfirm --windowed --onedir \
    --name "Pinterest Photo Saver" \
    --target-arch universal2 \
    --osx-bundle-identifier "com.pinterestphotosaver.app" \
    --distpath dist --workpath build/pyinstaller --specpath build \
    pinterest_saver.py

mkdir build/dmg-root
ditto "dist/Pinterest Photo Saver.app" "build/dmg-root/Pinterest Photo Saver.app"
ln -s /Applications build/dmg-root/Applications
hdiutil create -volname "Pinterest Photo Saver" -srcfolder build/dmg-root \
    -format UDZO "$image"
echo "App: dist/Pinterest Photo Saver.app"
echo "Disk image: $image"
