"""Windows loopback tools for USB FAT32, capacity and fragmentation checks."""
import argparse
import ctypes
import hmac
import json
import mimetypes
import os
import re
import secrets
import shutil
import subprocess
import threading
import webbrowser
from ctypes import wintypes
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

BASE = Path(__file__).parent / "public"
PORT = 8741
LOCAL = f"http://127.0.0.1:{PORT}"
MARKER = "GPUSB.PAIR"
VOLUMES = r"""
Get-Partition | Where-Object { $_.DriveLetter -and -not $_.IsBoot -and -not $_.IsSystem } | ForEach-Object {
    $partition = $_
    $disk = Get-Disk -Number $partition.DiskNumber -ErrorAction Stop
    if ($disk.BusType -eq 'USB' -and -not $disk.IsBoot -and -not $disk.IsSystem -and $disk.UniqueId) {
        $volume = Get-Volume -DriveLetter $partition.DriveLetter -ErrorAction Stop
        [pscustomobject]@{
            drive = [string]$partition.DriveLetter
            identity = [string]$disk.UniqueId + ':' + [string]$partition.Offset
            label = [string]$volume.FileSystemLabel
            fs = [string]$volume.FileSystem
            total = $partition.Size
            style = [string]$disk.PartitionStyle
            partitionCount = $disk.NumberOfPartitions
        }
    }
} | ConvertTo-Json -Compress
"""


def powershell(command, env=None, timeout=30):
    system = Path(os.environ.get("SystemRoot", r"C:\Windows"))
    executable = system / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
    result = subprocess.run([str(executable), "-NoProfile", "-NonInteractive", "-Command",
                             "$ErrorActionPreference='Stop'; [Console]::OutputEncoding=[Text.Encoding]::UTF8; " + command],
                            env=env, capture_output=True, encoding="utf-8", errors="replace", timeout=timeout,
                            creationflags=subprocess.CREATE_NO_WINDOW)
    if result.returncode:
        raise ValueError(result.stderr.strip().splitlines()[0] if result.stderr.strip() else "Windows storage operation failed")
    return result.stdout.strip()


def volumes():
    data = powershell(VOLUMES)
    result = json.loads(data) if data else []
    return result if isinstance(result, list) else [result]


def root_for(volume):
    return Path(volume["drive"] + ":\\")


def format_volume(volume):
    env = {**os.environ, "GP_TARGET_DRIVE": volume["drive"], "GP_TARGET_ID": volume["identity"]}
    command = r"""
$p = Get-Partition -DriveLetter $env:GP_TARGET_DRIVE -ErrorAction Stop
$d = Get-Disk -Number $p.DiskNumber -ErrorAction Stop
$identity = [string]$d.UniqueId + ':' + [string]$p.Offset
if ($d.BusType -ne 'USB' -or $d.IsBoot -or $d.IsSystem -or $p.IsBoot -or $p.IsSystem -or $identity -cne $env:GP_TARGET_ID) {
    throw 'The USB identity changed. Refresh before formatting.'
}
Format-Volume -DriveLetter $env:GP_TARGET_DRIVE -FileSystem FAT32 -NewFileSystemLabel GPPS2 -Confirm:$false -Force -ErrorAction Stop | Out-Null
"""
    large_formatter = os.environ.get("GP_FAT32FORMAT", "")
    if volume["total"] <= 32 * 1024**3 or not large_formatter:
        powershell(command, env, timeout=150)
    else:
        formatter = Path(large_formatter)
        if not formatter.is_absolute() or not formatter.is_file() or formatter.name.lower() != "fat32format.exe":
            raise ValueError("GP_FAT32FORMAT must be the full path to Ridgecrop fat32format.exe")
        current = next((entry for entry in volumes() if entry["drive"] == volume["drive"]
                        and entry["identity"] == volume["identity"]), None)
        if current is None:
            raise ValueError("The USB identity changed. Refresh before formatting.")
        result = subprocess.run([str(formatter), volume["drive"] + ":"], input="y\r\n",
                                encoding="utf-8", errors="replace", capture_output=True,
                                timeout=150, cwd=formatter.parent, creationflags=subprocess.CREATE_NO_WINDOW)
        if result.returncode:
            raise ValueError("The external FAT32 formatter failed. Check the drive and administrator access.")
    if not any(v["drive"] == volume["drive"] and v["identity"] == volume["identity"] and v["fs"] == "FAT32"
               for v in volumes()):
        raise ValueError("Windows could not confirm a FAT32 result.")


def fragmented(path):
    dll = ctypes.WinDLL("kernel32", use_last_error=True)
    open_file = dll.CreateFileW
    open_file.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
                          wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    open_file.restype = wintypes.HANDLE
    control = dll.DeviceIoControl
    control.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD, ctypes.c_void_p,
                        wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p]
    dll.CloseHandle.argtypes = [wintypes.HANDLE]
    handle = open_file(str(path), 0, 7, None, 3, 0, None)
    if handle == ctypes.c_void_p(-1).value:
        return None
    try:
        beginning = ctypes.c_longlong(0)
        output = ctypes.create_string_buffer(65536)
        size = wintypes.DWORD()
        result = control(handle, 0x00090073, ctypes.byref(beginning), 8, output, len(output), ctypes.byref(size), None)
        if not result and ctypes.get_last_error() != 234:
            return None
        return int.from_bytes(output.raw[:4], "little") > 1 if size.value >= 16 else None
    finally:
        dll.CloseHandle(handle)


class Handler(BaseHTTPRequestHandler):
    def send(self, status, data, content_type="application/json"):
        origin = self.headers.get("Origin", "")
        if content_type == "application/json":
            data = json.dumps(data).encode()
        self.send_response(status)
        if origin in {LOCAL, self.server.app_origin}:
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Vary", "Origin")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type")
            self.send_header("Access-Control-Allow-Private-Network", "true")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Security-Policy", "default-src 'self'; frame-ancestors 'none'")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def guard(self):
        if self.headers.get("Host") != f"127.0.0.1:{PORT}":
            raise PermissionError("Use the Windows USB tools on this PC")

    def do_OPTIONS(self):
        try:
            self.guard()
            if self.headers.get("Origin") not in {LOCAL, self.server.app_origin}:
                raise PermissionError("Unrecognized app origin")
            self.send(204, b"", "text/plain")
        except PermissionError as error:
            self.send(403, {"error": str(error)})

    def approved_volume(self, key):
        identity = self.server.pairs.get(key)
        if not identity:
            raise PermissionError("Pair this USB drive in Windows USB tools first")
        for volume in volumes():
            if volume["identity"] == identity:
                root = root_for(volume)
                marker = root / MARKER
                try:
                    with marker.open("rb") as handle:
                        if hmac.compare_digest(handle.read(33), key.encode()):
                            return volume
                except OSError:
                    continue
        raise ValueError("Paired USB drive is no longer available")

    def do_GET(self):
        def run():
            path = urlsplit(self.path)
            files = {"/": "windows.html", "/style.css": "style.css", "/windows.js": "windows.js"}
            if path.path in files:
                file = BASE / files[path.path]
                return self.send(200, file.read_bytes(), "text/javascript" if file.suffix == ".js" else mimetypes.guess_type(file)[0])
            if path.path == "/volumes":
                return self.send(200, volumes())
            if path.path == "/metrics":
                volume = self.approved_volume(parse_qs(path.query).get("pair", [""])[0])
                _, _, free = shutil.disk_usage(root_for(volume))
                return self.send(200, {"fs": volume["fs"], "total": volume["total"], "free": free})
            return self.send(404, {"error": "Unknown USB tool"})
        self.dispatch(run)

    def do_POST(self):
        def run():
            origin = self.headers.get("Origin")
            if origin not in {LOCAL, self.server.app_origin}:
                raise PermissionError("Unrecognized app origin")
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length < 2048:
                raise ValueError("Invalid request")
            data = json.loads(self.rfile.read(length))
            if self.path == "/fragmentation":
                volume = self.approved_volume(data.get("pair", ""))
                root = root_for(volume)
                candidates = [*root.glob("ul.*.*.*"), *root.glob("*.iso")]
                for folder in ("CD", "DVD"):
                    candidates.extend((root / folder).glob("*.iso"))
                states = [fragmented(p) for p in candidates if p.is_file() and not p.is_symlink()]
                return self.send(200, {"checked": len(states) - states.count(None),
                                       "fragmented": states.count(True), "unavailable": states.count(None)})
            if origin != LOCAL:
                raise PermissionError("Use the Windows tools page to pair or format a USB")
            if self.path not in {"/pair", "/format"}:
                return self.send(404, {"error": "Unknown USB tool"})
            with self.server.operation:
                volume = next((v for v in volumes() if v["drive"] == data.get("drive")
                               and v["identity"] == data.get("identity")), None)
                if volume is None:
                    raise ValueError("USB identity changed. Refresh before continuing.")
                if self.path == "/pair":
                    key = secrets.token_hex(16)
                    marker = root_for(volume) / MARKER
                    if marker.exists() and (marker.is_symlink() or marker.stat().st_size != 32 or
                                            not re.fullmatch(r"[0-9a-f]{32}", marker.read_text(encoding="ascii"))):
                        raise ValueError("An unrelated GPUSB.PAIR file already exists on this drive")
                    marker.write_text(key, encoding="ascii")
                    self.server.pairs[key] = volume["identity"]
                    return self.send(200, {"ok": True})
                if data.get("confirm") != "ERASE " + volume["drive"] + ":":
                    raise ValueError("Enter the exact erase confirmation")
                if volume["partitionCount"] != 1:
                    raise ValueError("This USB has multiple partitions. The app formats single-partition USB drives.")
                format_volume(volume)
                return self.send(200, {"ok": True})
        self.dispatch(run)

    def dispatch(self, run):
        try:
            self.guard()
            run()
        except PermissionError as error:
            self.send(403, {"error": str(error)})
        except (OSError, ValueError, TypeError, subprocess.TimeoutExpired) as error:
            self.send(400, {"error": str(error)})


def main():
    if os.name != "nt":
        raise SystemExit("This helper requires Windows.")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--app-origin", default=os.environ.get("GP_APP_ORIGIN", "http://127.0.0.1:8740"))
    args = parser.parse_args()
    if not args.app_origin.startswith(("https://", "http://127.0.0.1:")):
        parser.error("Use the HTTPS app origin (or the local demo address).")
    with ThreadingHTTPServer(("127.0.0.1", PORT), Handler) as server:
        server.app_origin = args.app_origin.rstrip("/")
        server.pairs = {}
        server.operation = threading.Lock()
        print("Windows USB tools listening at " + LOCAL, flush=True)
        webbrowser.open(LOCAL)
        server.serve_forever()


if __name__ == "__main__":
    main()
