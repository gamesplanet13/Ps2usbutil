"""Windows launcher and bundled owner tools."""
import json
import os
import subprocess
import sys
import tempfile
import threading
import tkinter as tk
import webbrowser
from pathlib import Path
from tkinter import messagebox, ttk
from types import SimpleNamespace
from urllib.parse import urlsplit

import manage_access_keys
import publish_android
import server
import windows_usb
from fixture import make_iso


def normalize_origin(value):
    candidate = urlsplit(value.strip())
    if (candidate.scheme != "https" or not candidate.hostname or candidate.username is not None
            or candidate.path not in ("", "/") or candidate.query or candidate.fragment):
        raise ValueError("Enter the HTTPS origin of the GamesPlanet customer app.")
    return "https://" + candidate.netloc


def desktop():
    root = tk.Tk()
    root.title("GamesPlanet PS2 USB")
    root.minsize(445, 310)
    panel = ttk.Frame(root, padding=21)
    panel.pack(fill="both", expand=True)
    config_dir = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "GamesPlanetPS2USB"
    config = config_dir / "customer.json"
    address = tk.StringVar()
    if config.is_file():
        try:
            address.set(json.loads(config.read_text(encoding="utf-8")).get("origin", ""))
        except (OSError, ValueError):
            pass
    local = None
    temporary = None

    def customer():
        try:
            origin = normalize_origin(address.get())
            config_dir.mkdir(parents=True, exist_ok=True)
            config.write_text(json.dumps({"origin": origin}), encoding="utf-8")
            webbrowser.open(origin)
        except (OSError, ValueError) as error:
            messagebox.showerror("Customer installer", str(error), parent=root)

    def preview():
        nonlocal local, temporary
        if local is None:
            temporary = tempfile.TemporaryDirectory(prefix="GamesPlanet-PS2-preview-")
            data = Path(temporary.name)
            source = data / "library"
            source.mkdir()
            make_iso(source / "Tekken 5.iso")
            settings = {
                "GP_PRIMARY": str(source),
                "GP_DATA": str(data),
                "GP_APP_ORIGIN": "http://127.0.0.1:8740",
                "GP_PRIMARY_BRIDGE": "",
                "GP_RAZORPAY_KEY": "",
                "GP_RAZORPAY_SECRET": "",
            }
            old = {key: os.environ.get(key) for key in settings}
            try:
                os.environ.update(settings)
                local = server.ThreadingHTTPServer(("127.0.0.1", 8740), server.Handler)
                local.state = server.State(SimpleNamespace(port=8740, demo=True, source_only=False))
                threading.Thread(target=local.serve_forever, daemon=True).start()
            except OSError as error:
                if local is not None:
                    local.server_close()
                    local = None
                messagebox.showerror("Local preview", "Local port 8740 is unavailable. " + str(error), parent=root)
                return
            finally:
                for key, value in old.items():
                    if value is None:
                        os.environ.pop(key, None)
                    else:
                        os.environ[key] = value
        webbrowser.open("http://127.0.0.1:8740/")

    def usb_tools():
        try:
            origin = normalize_origin(address.get()) if address.get().strip() else "http://127.0.0.1:8740"
            if getattr(sys, "frozen", False):
                command = [sys.executable, "--usb-tools", "--app-origin", origin]
            else:
                command = [sys.executable, __file__, "--usb-tools", "--app-origin", origin]
            subprocess.Popen(command, creationflags=subprocess.CREATE_NEW_CONSOLE,
                             env={**os.environ, "PYINSTALLER_RESET_ENVIRONMENT": "1"})
        except (OSError, ValueError) as error:
            messagebox.showerror("Windows USB tools", str(error), parent=root)

    ttk.Label(panel, text="GamesPlanet PS2 USB", font=("Segoe UI", 18, "bold")).pack(anchor="w")
    ttk.Label(panel, text="Customer installer HTTPS address").pack(anchor="w", pady=(15, 4))
    ttk.Entry(panel, textvariable=address).pack(fill="x")
    ttk.Button(panel, text="Open customer installer", command=customer).pack(fill="x", pady=(8, 12))
    ttk.Button(panel, text="Open Windows USB tools", command=usb_tools).pack(fill="x", pady=4)
    ttk.Button(panel, text="Run local preview", command=preview).pack(fill="x", pady=4)
    ttk.Label(panel, text="Use Chrome or Edge for USB folder selection. The preview uses a generated test ISO.",
              wraplength=400).pack(anchor="w", pady=(12, 0))
    root.mainloop()
    if local:
        local.shutdown()
        local.server_close()
    if temporary:
        temporary.cleanup()


def main():
    if getattr(sys, "frozen", False):
        local_data = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "GamesPlanetPS2USB" / "data"
        os.environ.setdefault("GP_DATA", str(local_data))
    if len(sys.argv) > 1:
        action = sys.argv.pop(1)
        if action == "--usb-tools":
            return windows_usb.main()
        if action == "--owner-keys":
            return manage_access_keys.main()
        if action == "--publish-apk":
            return publish_android.main()
        if action == "--serve":
            return server.main()
        if action == "--self-test":
            assert len(json.loads((server.BASE / "catalog.seed.json").read_text(encoding="utf-8"))) == 776
            assert (server.BASE / "public" / "index.html").is_file()
            with tempfile.TemporaryDirectory() as folder:
                fixture = make_iso(Path(folder) / "test.iso")
                assert server.Library.metadata(fixture, {})["serial"] == "SLUS_123.45"
            print("Bundled Windows app self-test passed.")
            return
        raise SystemExit("Use --serve, --usb-tools, --owner-keys, --publish-apk or --self-test.")
    desktop()


if __name__ == "__main__":
    main()
