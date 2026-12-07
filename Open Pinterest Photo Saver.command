#!/bin/bash
cd "$(dirname "$0")" || exit 1

# The macOS system Python may use Tk 8.5, which can open a blank window.
for python in /Library/Frameworks/Python.framework/Versions/Current/bin/python3 /opt/homebrew/bin/python3 /usr/local/bin/python3 /usr/bin/python3; do
    if [ -x "$python" ] && "$python" -c 'import tkinter; assert tkinter.TkVersion >= 8.6' 2>/dev/null; then
        if [ -z "${SSL_CERT_FILE:-}" ] && [ -f /etc/ssl/cert.pem ]; then
            export SSL_CERT_FILE=/etc/ssl/cert.pem
        fi
        exec "$python" pinterest_saver.py
    fi
done

echo "Python 3 with Tk 8.6 or newer is required. Install Python from python.org and try again."
read -r -p "Press Return to close this window."
exit 1
