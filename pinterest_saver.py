#!/usr/bin/env python3
"""Download photos from a public Pinterest board."""

import http.cookiejar
import json
import os
import queue
import re
import ssl
import sys
import threading
import time
import traceback
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from urllib.error import HTTPError, URLError
from urllib.parse import quote, unquote, urlencode, urlsplit
from urllib.request import HTTPSHandler, HTTPCookieProcessor, Request, build_opener


USER_AGENT = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 Chrome/130.0 Safari/537.36"
TIMEOUT = 30


def parse_board_url(url):
    parts = urlsplit(url.strip())
    host = parts.hostname or ""
    if (parts.scheme != "https"
            or not (host in ("pinterest.com", "www.pinterest.com")
                    or re.fullmatch(r"[a-z]{2}\.pinterest\.com", host))
            or parts.username or parts.password or parts.port is not None):
        raise ValueError("Use a full HTTPS Pinterest board URL, such as https://www.pinterest.com/username/board/.")
    segments = parts.path.strip("/").split("/")
    if len(segments) != 2 or segments[0].lower() in ("pin", "search", "ideas", "resource"):
        raise ValueError("Enter a board URL with exactly a username and board name.")
    segments = [unquote(segment) for segment in segments]
    if any(not segment or segment in (".", "..") or "/" in segment or "\\" in segment
           for segment in segments):
        raise ValueError("The board URL contains an invalid username or board name.")
    return tuple(segments)


def image_extension(data):
    if data.startswith(b"\xff\xd8\xff"):
        return ".jpg"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png"
    if data.startswith((b"GIF87a", b"GIF89a")):
        return ".gif"
    if data.startswith(b"RIFF") and data[8:12] == b"WEBP":
        return ".webp"
    return None


class PinterestClient:
    def __init__(self):
        handlers = [HTTPCookieProcessor(http.cookiejar.CookieJar())]
        paths = ssl.get_default_verify_paths()
        system_certificates = "/etc/ssl/cert.pem"
        if (sys.platform == "darwin" and not paths.cafile and not paths.capath
                and not os.environ.get("SSL_CERT_FILE") and not os.environ.get("SSL_CERT_DIR")
                and Path(system_certificates).is_file()):
            handlers.append(HTTPSHandler(context=ssl.create_default_context(cafile=system_certificates)))
        self.opener = build_opener(*handlers)

    def get(self, url, headers=None):
        request = Request(url, headers={"User-Agent": USER_AGENT, **(headers or {})})
        with self.opener.open(request, timeout=TIMEOUT) as response:
            return response.read()

    def get_json(self, url, headers=None):
        try:
            return json.loads(self.get(url, headers))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValueError("Pinterest returned an unexpected response.") from exc

    def widget(self, username, slug):
        url = "https://widgets.pinterest.com/v3/pidgets/boards/{}/{}/pins/".format(
            quote(username, safe=""), quote(slug, safe=""))
        result = self.get_json(url)
        if not isinstance(result, dict) or result.get("status") != "success":
            message = result.get("message", "Unknown error") if isinstance(result, dict) else "Unexpected response"
            raise ValueError("Pinterest could not open this board: {}. Check that it is public.".format(message))
        data = result.get("data")
        if not isinstance(data, dict) or not isinstance(data.get("pins"), list) or not isinstance(data.get("board"), dict):
            raise ValueError("Pinterest returned unexpected board data.")
        return data

    def feed(self, board_id, board_path):
        bookmark = None
        seen_bookmarks = set()
        while True:
            options = {"board_id": board_id, "field_set_key": "react_grid_pin", "prepend": False}
            if bookmark:
                options["bookmarks"] = [bookmark]
            params = urlencode({"source_url": board_path,
                                "data": json.dumps({"options": options, "context": {}})})
            url = "https://www.pinterest.com/resource/BoardFeedResource/get/?" + params
            result = self.get_json(url, {
                "Referer": "https://www.pinterest.com" + board_path,
                "X-Requested-With": "XMLHttpRequest",
                "X-Pinterest-AppState": "active",
            })
            response = result.get("resource_response") if isinstance(result, dict) else None
            if not isinstance(response, dict):
                raise ValueError("Pinterest returned an unexpected board feed.")
            if response.get("error"):
                raise ValueError("Pinterest reported a board feed error: {}".format(response["error"]))
            items = response.get("data")
            if isinstance(items, dict):
                items = items.get("results")
            if not isinstance(items, list):
                raise ValueError("Pinterest returned an unexpected board feed.")
            yield items
            bookmark = response.get("bookmark")
            if not bookmark:
                resource = result.get("resource")
                options = resource.get("options") if isinstance(resource, dict) else None
                bookmarks = options.get("bookmarks") if isinstance(options, dict) else None
                if isinstance(bookmarks, list) and bookmarks:
                    bookmark = bookmarks[0]
            if not bookmark or bookmark == "-end-":
                break
            if not isinstance(bookmark, str) or bookmark in seen_bookmarks:
                raise ValueError("Pinterest returned an invalid or repeated pagination bookmark.")
            seen_bookmarks.add(bookmark)
            time.sleep(0.3)


def photo_urls(pin):
    images = pin.get("images") or {}
    if not isinstance(images, dict):
        return []
    candidates = []
    for image in images.values():
        if isinstance(image, dict) and isinstance(image.get("url"), str):
            url = image["url"]
            parsed = urlsplit(url)
            if parsed.scheme == "https" and parsed.hostname == "i.pinimg.com" and not parsed.username and not parsed.password and parsed.port is None:
                width, height = image.get("width"), image.get("height")
                area = width * height if isinstance(width, (int, float)) and isinstance(height, (int, float)) else 0
                candidates.append((area, url))
    candidates.sort(reverse=True)
    if not candidates:
        return []
    largest = candidates[0][1]
    original = re.sub(r"/(?:\d+x\d*|originals)/", "/originals/", largest, count=1)
    return list(dict.fromkeys((original, largest)))


def download_board(board_url, output_folder, report, client=None):
    username, slug = parse_board_url(board_url)
    output = Path(output_folder).expanduser()
    if not output.is_dir():
        raise ValueError("Choose an existing folder to save the photos in.")
    client = client or PinterestClient()
    report("Getting board details...")
    data = client.widget(username, slug)
    pins = list(data["pins"])
    board = data["board"]
    total = board.get("pin_count")
    warnings = []
    if not isinstance(total, int) or isinstance(total, bool) or total < 0:
        total = None
    if total is None or total > len(pins):
        board_id = board.get("id")
        if not isinstance(board_id, str) or not board_id.isdigit():
            warnings.append("Pinterest did not provide a board ID; only the initial board preview was available.")
        else:
            report("Fetching additional board pages...")
            path = "/{}/{}/".format(quote(username, safe=""), quote(slug, safe=""))
            try:
                for page in client.feed(board_id, path):
                    pins.extend(page)
            except (HTTPError, URLError, OSError, ValueError) as exc:
                warnings.append("Could not retrieve all board pages: {}".format(exc))

    unique = {}
    invalid = 0
    for pin in pins:
        if not isinstance(pin, dict) or not str(pin.get("id", "")).isdigit():
            invalid += 1
            continue
        unique[str(pin["id"])] = pin
    if total is None:
        warnings.append("Pinterest did not report the board size, so completeness cannot be verified.")
    elif len(unique) < total:
        warnings.append("Only {} of {} reported pins were accessible; this download is incomplete.".format(len(unique), total))
    if invalid:
        warnings.append("{} pins had invalid data and were skipped.".format(invalid))

    saved = skipped = failed = 0
    for index, (pin_id, pin) in enumerate(unique.items(), 1):
        report("Processing pin {} of {}...".format(index, len(unique)))
        urls = photo_urls(pin)
        if not urls:
            failed += 1
            report("Pin {}: no usable photo URL.".format(pin_id))
            continue
        if any((output / ("pinterest-" + pin_id + ext)).exists()
               for ext in (".jpg", ".png", ".gif", ".webp")):
            skipped += 1
            continue
        try:
            try:
                image = client.get(urls[0], {"Referer": "https://www.pinterest.com/"})
            except HTTPError as exc:
                if exc.code not in (403, 404) or len(urls) < 2:
                    raise
                exc.close()
                image = client.get(urls[1], {"Referer": "https://www.pinterest.com/"})
            ext = image_extension(image)
            if not ext:
                raise ValueError("response was not a supported image")
            destination = output / ("pinterest-" + pin_id + ext)
            with destination.open("xb") as file:
                try:
                    file.write(image)
                except OSError:
                    file.close()
                    destination.unlink()
                    raise
            saved += 1
        except (HTTPError, URLError, OSError, ValueError) as exc:
            failed += 1
            report("Pin {} failed: {}".format(pin_id, exc))
            if isinstance(exc, HTTPError):
                exc.close()

    if not unique and total != 0:
        warnings.append("No pins were accessible. Check that the board is public.")
    return saved, skipped, failed, warnings


class App:
    def __init__(self, root):
        self.root = root
        self.events = queue.Queue()
        self.url = tk.StringVar()
        self.folder = tk.StringVar()
        self.status = tk.StringVar(value="Ready when you are")
        root.title("Pinterest Photo Saver")
        root.geometry("760x720")
        root.minsize(620, 650)
        root.configure(background="#f6efff")

        style = ttk.Style(root)
        style.theme_use("clam")
        style.configure("Page.TFrame", background="#f6efff")
        style.configure("Card.TFrame", background="#ffffff")
        style.configure("Page.TLabel", background="#f6efff", foreground="#38234e")
        style.configure("Card.TLabel", background="#ffffff", foreground="#38234e")
        style.configure("Muted.TLabel", background="#ffffff", foreground="#766482")
        style.configure("Badge.TLabel", background="#ffe4ef", foreground="#8b4066", padding=(10, 5))
        style.configure("Input.TEntry", fieldbackground="#f9f6fc", foreground="#38234e",
                        bordercolor="#e8dff0", lightcolor="#e8dff0", darkcolor="#e8dff0",
                        insertcolor="#38234e", padding=10)
        style.map("Input.TEntry", bordercolor=[("focus", "#a97add")])
        style.configure("Primary.TButton", background="#7651b5", foreground="#ffffff",
                        borderwidth=0, focuscolor="#7651b5", padding=(18, 12),
                        font=("Helvetica", 13, "bold"))
        style.map("Primary.TButton", background=[("disabled", "#d0c3dc"), ("active", "#61409b")],
                  foreground=[("disabled", "#6f617d")])
        style.configure("Folder.TButton", background="#f1e7fc", foreground="#56377d",
                        borderwidth=0, focuscolor="#b691da", padding=(14, 10),
                        font=("Helvetica", 12, "bold"))
        style.map("Folder.TButton", background=[("active", "#e7d8f8")])
        style.configure("Cute.Horizontal.TProgressbar", troughcolor="#f0e9f5",
                        background="#a880d3", borderwidth=0, thickness=5)

        frame = ttk.Frame(root, padding=(30, 22), style="Page.TFrame")
        frame.pack(fill="both", expand=True)
        frame.columnconfigure(0, weight=1)
        frame.rowconfigure(2, weight=1)

        header = ttk.Frame(frame, style="Page.TFrame")
        header.grid(row=0, column=0, sticky="ew", pady=(0, 16))
        header.columnconfigure(0, weight=1)
        ttk.Label(header, text="✦  PINTEREST PHOTO SAVER", style="Page.TLabel",
                  font=("Helvetica", 11, "bold")).grid(row=0, column=0, sticky="w")
        ttk.Label(header, text="made for your moodboards ♡", style="Badge.TLabel",
                  font=("Helvetica", 11, "bold")).grid(row=0, column=1, sticky="e")
        ttk.Label(header, text="Your board, saved.", style="Page.TLabel",
                  font=("Helvetica", 30, "bold")).grid(row=1, column=0, columnspan=2, sticky="w", pady=(14, 2))
        ttk.Label(header, text="All your inspiration, together in one cute little folder.",
                  style="Page.TLabel", font=("Helvetica", 13)).grid(row=2, column=0, columnspan=2, sticky="w")

        card = ttk.Frame(frame, padding=(24, 20), style="Card.TFrame")
        card.grid(row=1, column=0, sticky="ew")
        card.columnconfigure(0, weight=1)
        ttk.Label(card, text="01  /  THE BOARD", style="Card.TLabel",
                  font=("Helvetica", 11, "bold")).grid(row=0, column=0, columnspan=2, sticky="w")
        ttk.Label(card, text="Paste a public Pinterest board link", style="Muted.TLabel",
                  font=("Helvetica", 12)).grid(row=1, column=0, columnspan=2, sticky="w", pady=(3, 7))
        ttk.Entry(card, textvariable=self.url, style="Input.TEntry", font=("Helvetica", 13)).grid(
            row=2, column=0, columnspan=2, sticky="ew")
        ttk.Label(card, text="02  /  THE DESTINATION", style="Card.TLabel",
                  font=("Helvetica", 11, "bold")).grid(row=3, column=0, columnspan=2, sticky="w", pady=(17, 0))
        ttk.Label(card, text="Pick a home for your photos", style="Muted.TLabel",
                  font=("Helvetica", 12)).grid(row=4, column=0, columnspan=2, sticky="w", pady=(3, 7))
        ttk.Entry(card, textvariable=self.folder, style="Input.TEntry", font=("Helvetica", 13)).grid(
            row=5, column=0, sticky="ew")
        ttk.Button(card, text="Choose folder…", style="Folder.TButton", command=self.choose_folder).grid(
            row=5, column=1, sticky="e", padx=(8, 0))
        self.button = ttk.Button(card, text="Save my photos  ✦", style="Primary.TButton", command=self.start)
        self.button.grid(row=6, column=0, columnspan=2, sticky="ew", pady=(18, 0))
        ttk.Label(card, text="Public boards only  ·  video & story covers included", style="Muted.TLabel",
                  font=("Helvetica", 11)).grid(row=7, column=0, columnspan=2, sticky="w", pady=(10, 0))

        activity = ttk.Frame(frame, padding=(18, 14), style="Card.TFrame")
        activity.grid(row=2, column=0, sticky="nsew", pady=(14, 0))
        activity.columnconfigure(0, weight=1)
        activity.rowconfigure(2, weight=1)
        ttk.Label(activity, text="THE DOWNLOAD DIARY  ✧", style="Card.TLabel",
                  font=("Helvetica", 11, "bold")).grid(row=0, column=0, sticky="w")
        ttk.Label(activity, textvariable=self.status, style="Muted.TLabel",
                  font=("Helvetica", 11)).grid(row=0, column=1, sticky="e")
        self.progress = ttk.Progressbar(activity, mode="indeterminate", style="Cute.Horizontal.TProgressbar")
        self.progress.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(10, 8))
        self.log = tk.Text(activity, height=4, wrap="word", state="disabled", background="#ffffff",
                           foreground="#65536f", font=("Helvetica", 12), relief="flat",
                           borderwidth=0, highlightthickness=0, padx=0, pady=0)
        self.log.grid(row=2, column=0, columnspan=2, sticky="nsew")
        self.append("Your download updates will show up here. ✨")
        root.after(100, self.poll)

    def append(self, message):
        self.log.configure(state="normal")
        self.log.insert("end", message + "\n")
        self.log.see("end")
        self.log.configure(state="disabled")

    def choose_folder(self):
        folder = filedialog.askdirectory(parent=self.root)
        if folder:
            self.folder.set(folder)

    def start(self):
        try:
            parse_board_url(self.url.get())
            if not self.folder.get() or not Path(self.folder.get()).expanduser().is_dir():
                raise ValueError("Choose an existing folder to save the photos in.")
        except ValueError as exc:
            messagebox.showerror("Check your input", str(exc), parent=self.root)
            return
        self.button.configure(state="disabled")
        self.status.set("Getting your photos…")
        self.progress.start(12)
        url, folder = self.url.get(), self.folder.get()
        self.append("\nStarting download...")
        threading.Thread(target=self.worker, args=(url, folder), daemon=True).start()

    def worker(self, url, folder):
        try:
            result = download_board(url, folder, lambda message: self.events.put(("log", message)))
            self.events.put(("done", result))
        except (HTTPError, URLError, OSError, ValueError) as exc:
            self.events.put(("error", str(exc)))
        except Exception:
            self.events.put(("error", "Unexpected error:\n" + traceback.format_exc()))

    def poll(self):
        try:
            while True:
                kind, value = self.events.get_nowait()
                if kind == "log":
                    self.append(value)
                    if value.startswith(("Getting ", "Fetching ", "Processing ")):
                        self.status.set(value)
                elif kind == "error":
                    self.button.configure(state="normal")
                    self.progress.stop()
                    self.status.set("Something went wrong")
                    self.append("Error: " + value)
                    messagebox.showerror("Download failed", value, parent=self.root)
                elif kind == "done":
                    self.button.configure(state="normal")
                    self.progress.stop()
                    saved, skipped, failed, warnings = value
                    self.status.set("Finished with warnings" if failed or warnings else "All done ✦")
                    summary = "Saved: {}. Already present: {}. Failed: {}.".format(saved, skipped, failed)
                    self.append(summary)
                    for warning in warnings:
                        self.append("Warning: " + warning)
                    if failed or warnings:
                        messagebox.showwarning("Download finished with warnings", summary + "\n\n" + "\n".join(warnings), parent=self.root)
                    else:
                        messagebox.showinfo("Download complete", summary, parent=self.root)
        except queue.Empty:
            pass
        self.root.after(100, self.poll)


if __name__ == "__main__":
    root = tk.Tk()
    App(root)
    root.mainloop()
