"""Desktop entry point: a native window wrapping the local server.

The API is served on the loopback interface and shown in a WebView2 window, so
the app behaves like an ordinary Windows program. eduVPN's approval page opens
in a second window owned by the same app — the member still gives consent
explicitly, but never has to leave Arsip or install the eduVPN client.
"""
import json
import logging
import multiprocessing
import os
import socket
import subprocess
import sys
import threading
import webbrowser
from logging.handlers import RotatingFileHandler
from pathlib import Path


class NullStream:
    """A windowed build has no console: sys.stdout and sys.stderr are None.

    Anything that prints, or asks whether the stream is a terminal, would raise.
    Uvicorn's log formatter does exactly that on startup.
    """
    encoding = "utf-8"

    def write(self, _text):
        return 0

    def flush(self):
        pass

    def isatty(self):
        return False

    def fileno(self):
        raise OSError("no console in a windowed build")

    def close(self):
        pass


for _name in ("stdout", "stderr"):
    if getattr(sys, _name, None) is None:
        setattr(sys, _name, NullStream())

import uvicorn  # noqa: E402  (needs the streams above to exist)

from backend.app import app  # noqa: E402

TITLE = "Arsip — Repository UNAIR"


def log_path() -> Path:
    base = Path(os.getenv("LOCALAPPDATA") or Path.home())
    folder = base / "Arsip"
    folder.mkdir(parents=True, exist_ok=True)
    return folder / "arsip.log"


def start_logging():
    """Keep a small rolling log; without a console it is the only trace there is."""
    try:
        handler = RotatingFileHandler(log_path(), maxBytes=512_000, backupCount=2,
                                      encoding="utf-8")
    except OSError:
        return
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    root.addHandler(handler)


def free_port() -> int:
    with socket.socket() as reserved:
        reserved.bind(("127.0.0.1", 0))
        return reserved.getsockname()[1]


PORTAL_ORIGIN = "https://eduvpn.unair.ac.id/"

# Fills and submits the portal's own sign-in form so the member does not retype
# what they already gave Arsip. It submits ONLY that form, identified by the
# credential-verification action: the Approve button on the next page is eduVPN's
# consent control and stays for the member to press.
PREFILL = """(function () {
  var user = document.querySelector('input[name="userName"]');
  var pass = document.querySelector('input[name="userPass"]');
  if (!user || !pass) return 'no-form';
  user.value = %s; pass.value = %s;
  [user, pass].forEach(function (f) {
    f.dispatchEvent(new Event('input', { bubbles: true }));
    f.dispatchEvent(new Event('change', { bubbles: true }));
  });
  if (!%s) return 'filled';
  var form = pass.form || pass.closest('form');
  if (!form) return 'filled';
  if (!/_user_pass_auth/.test(form.getAttribute('action') || '')) return 'filled';
  var button = form.querySelector('button[type=submit], input[type=submit]');
  if (button) { button.click(); } else { form.submit(); }
  return 'submitted';
})()"""


class Bridge:
    """Methods the page can call as window.pywebview.api.*"""

    def __init__(self):
        self.popup = None
        self.credentials = ("", "")
        self.submitted = False
        self.lock = threading.Lock()

    def open_approval(self, url, username="", password=""):
        import webview
        with self.lock:
            self.close_approval()
            self.credentials = (username or "", password or "")
            self.submitted = False
            self.popup = webview.create_window(
                "Persetujuan eduVPN", url, width=560, height=720,
                resizable=True, text_select=True)
            self.popup.events.loaded += self._prefill
        return True

    def _prefill(self):
        window = self.popup
        user, secret = self.credentials
        if window is None or not user:
            return
        try:
            # Never type credentials into anything but the campus portal itself.
            if not (window.get_current_url() or "").startswith(PORTAL_ORIGIN):
                return
            # Submit at most once; a rejected login re-renders the same form and
            # resubmitting it would loop.
            allow_submit = not self.submitted
            outcome = window.evaluate_js(
                PREFILL % (json.dumps(user), json.dumps(secret),
                           "true" if allow_submit else "false"))
            if outcome == "submitted":
                self.submitted = True
        except Exception:
            pass

    def close_approval(self):
        popup, self.popup = self.popup, None
        self.credentials = ("", "")
        self.submitted = False
        if popup is not None:
            try:
                popup.destroy()
            except Exception:
                pass
        return True

    def reveal(self, path):
        """Open the saved PDF's folder with the file selected."""
        target = Path(path)
        if not target.exists():
            return False
        try:
            if os.name == "nt":
                # explorer wants the path glued to the switch, comma and all.
                subprocess.Popen(["explorer", f"/select,{target}"])
            elif sys.platform == "darwin":
                subprocess.Popen(["open", "-R", str(target)])
            else:
                subprocess.Popen(["xdg-open", str(target.parent)])
        except OSError:
            return False
        return True


def serve(port):
    # log_config=None: uvicorn's default formatter probes sys.stdout.isatty(),
    # which a windowed build does not have. Our file handler covers logging.
    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_config=None,
                            log_level="warning", access_log=False,
                            timeout_graceful_shutdown=20)
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    return server, thread


def main():
    multiprocessing.freeze_support()
    start_logging()
    logging.getLogger(__name__).info("Arsip starting")
    requested = os.getenv("ARSIP_PORT", "").strip()
    port = int(requested) if requested.isdigit() else free_port()
    url = f"http://127.0.0.1:{port}"
    server, thread = serve(port)

    try:
        import webview
    except ImportError:
        webview = None

    if webview is None or os.getenv("ARSIP_BROWSER", "").lower() in ("1", "true"):
        # No WebView2 available: fall back to the default browser.
        print(f"Arsip berjalan di {url}\nTutup jendela ini untuk berhenti.", flush=True)
        if os.getenv("ARSIP_NO_BROWSER", "").lower() not in ("1", "true"):
            threading.Timer(1.0, lambda: webbrowser.open(url)).start()
        try:
            thread.join()
        except KeyboardInterrupt:
            pass
    else:
        webview.create_window(TITLE, url, width=1280, height=860,
                              min_size=(900, 640), js_api=Bridge())
        webview.start()

    # Closing the window must also drop the tunnel and release the eduVPN peer,
    # which happens in the app's lifespan shutdown.
    server.should_exit = True
    thread.join(timeout=20)


def fatal(message):
    """A windowed build has no console, so a crash must say so on screen."""
    try:
        import ctypes
        ctypes.windll.user32.MessageBoxW(None, message, TITLE, 0x10)
    except Exception:
        print(message, file=sys.stderr)


if __name__ == "__main__":
    try:
        main()
    except Exception as failure:
        logging.getLogger(__name__).exception("Arsip failed to start")
        fatal(f"Arsip tidak dapat dijalankan.\n\n"
              f"{type(failure).__name__}: {failure}\n\n"
              f"Detail tersimpan di:\n{log_path()}")
        raise
