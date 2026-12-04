"""PS2 disc inspection and bounded staging."""
import hashlib
import json
import os
import re
import shutil
import struct
import subprocess
import tempfile
import unicodedata
import urllib.request
import zipfile
from pathlib import Path
from urllib.parse import urlsplit

CHUNK = 4 * 1024 * 1024
MAX_IMAGE = 10 * 1024**3
SECTOR = 2048
EXTS = {".iso", ".zip", ".rar", ".7z"}
SERIAL = re.compile(r"[A-Z]{4}_[0-9]{3}\.[0-9]{2}", re.I)


def key(name):
    title = re.sub(r"\.(iso|zip|rar|7z)$", "", name, flags=re.I)
    title = re.sub(r"^[a-z]{4}_[0-9]{3}\.[0-9]{2}[. _-]+", "", title, flags=re.I)
    return "".join(c for c in unicodedata.normalize("NFKD", title.casefold()) if c.isalnum())


class ImageError(ValueError):
    pass


def inspect_iso(path):
    size = path.stat().st_size
    with path.open("rb") as iso:
        def read(offset, count):
            if offset < 0 or offset + count > size:
                raise ImageError("Corrupt or truncated ISO extent")
            iso.seek(offset)
            result = iso.read(count)
            if len(result) != count:
                raise ImageError("Truncated ISO")
            return result

        pvd = None
        for sector in range(16, 32):
            block = read(sector * SECTOR, SECTOR)
            if block[1:6] != b"CD001":
                raise ImageError("Unsupported or corrupt disc image. A cooked ISO9660 PS2 ISO is required.")
            if block[0] == 1:
                pvd = block
                break
            if block[0] == 255:
                break
        if pvd is None:
            raise ImageError("ISO9660 primary descriptor missing")
        declared = struct.unpack_from("<I", pvd, 80)[0] * SECTOR
        if not declared or declared > size or struct.unpack_from("<H", pvd, 128)[0] != SECTOR:
            raise ImageError("Corrupt ISO volume size")
        root, length = struct.unpack_from("<IxxxxI", pvd, 158)
        if length > 8 * 1024**2:
            raise ImageError("Invalid ISO root directory")
        names = {}
        directory = read(root * SECTOR, length)
        offset = 0
        while offset < length:
            record_length = directory[offset]
            if record_length == 0:
                offset = (offset // SECTOR + 1) * SECTOR
                continue
            record = directory[offset:offset + record_length]
            if len(record) < 34 or offset % SECTOR + record_length > SECTOR or 33 + record[32] > len(record):
                raise ImageError("Malformed ISO directory record")
            name = record[33:33 + record[32]].split(b";")[0].decode("ascii", "replace").upper()
            lba, count = struct.unpack_from("<IxxxxI", record, 2)
            if lba * SECTOR + count > size:
                raise ImageError("Truncated ISO directory entry")
            if not record[25] & 2:
                names[name] = lba, count
            offset += record_length
        if "SYSTEM.CNF" not in names:
            raise ImageError("PS2 SYSTEM.CNF is missing")
        lba, length = names["SYSTEM.CNF"]
        data = read(lba * SECTOR, min(length, 64 * 1024)).decode("ascii", "replace")
        boot = re.search(r"^\s*BOOT2\s*=\s*cdrom0:[\\/]+([A-Z]{4}_[0-9]{3}\.[0-9]{2})(?:;\d+)?\s*$", data, re.I | re.M)
        if not boot or boot[1].upper() not in names or not names[boot[1].upper()][1]:
            raise ImageError("A recognized PS2 boot executable is missing")
        return boot[1].upper()


def sha256(path):
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def bounded_copy(source, destination):
    size = 0
    with destination.open("wb") as target:
        while block := source.read(CHUNK):
            size += len(block)
            if size > MAX_IMAGE:
                raise ImageError("Source exceeds the 10 GiB staging limit")
            target.write(block)


def extract(source, target):
    suffix = source.suffix.lower()
    if suffix == ".iso":
        return source
    if suffix == ".zip":
        with zipfile.ZipFile(source) as archive:
            members = [i for i in archive.infolist() if not i.is_dir() and i.filename.lower().endswith(".iso")]
            if len(members) != 1 or members[0].file_size > MAX_IMAGE:
                raise ImageError("ZIP must contain exactly one ISO up to 10 GiB")
            with archive.open(members[0]) as member:
                bounded_copy(member, target)
        return target
    seven = os.environ.get("GP_7ZIP") or shutil.which("7z") or shutil.which("7zz")
    if not seven and os.name == "nt":
        candidate = Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "7-Zip" / "7z.exe"
        if candidate.is_file():
            seven = str(candidate)
    if not seven:
        raise ImageError("Install 7-Zip on the library server to read RAR and 7z")
    listing = subprocess.run([seven, "l", "-slt", "-ba", "-sccUTF-8", "-pGP-NoPassword", "--", str(source)],
                             capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
    members = [line[7:] for line in listing.stdout.splitlines()
               if line.startswith("Path = ") and line[7:].lower().endswith(".iso")]
    if listing.returncode or len(members) != 1:
        raise ImageError("RAR/7z must contain exactly one readable ISO")
    with subprocess.Popen([seven, "x", "-so", "-spd", "-pGP-NoPassword", "--", str(source), members[0]],
                          stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL) as process:
        try:
            bounded_copy(process.stdout, target)
            if process.wait(timeout=60):
                raise ImageError("7-Zip could not extract the ISO")
        finally:
            if process.poll() is None:
                process.kill()
    return target


def load_map(path):
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}


class Library:
    def __init__(self, root, archive_map, hashes, cache):
        self.root, self.archive_map, self.hashes, self.cache = root, archive_map, hashes, cache
        self.cache.mkdir(parents=True, exist_ok=True)

    def index(self):
        files = {}
        if self.root.is_dir():
            for file in sorted(self.root.rglob("*"), key=lambda p: (p.suffix.lower() != ".iso", str(p).casefold())):
                if file.suffix.lower() in EXTS and file.is_file() and file.resolve().is_relative_to(self.root.resolve()):
                    files.setdefault(key(file.name), file)
        raw = dict(files)
        for title, filename in load_map(self.archive_map.parent / "aliases.json").items():
            if key(filename) in raw:
                files[key(title)] = raw[key(filename)]
        return files, {key(k): v for k, v in load_map(self.archive_map).items()}

    def prepare(self, name, value, source):
        if source == "primary":
            suffix = value.suffix.lower()
            stat = value.stat()
            identity = f"{value.resolve()}|{stat.st_size}|{stat.st_mtime_ns}"
        else:
            url = value.get("url", "") if isinstance(value, dict) else value
            parsed = urlsplit(url)
            suffix = Path(parsed.path).suffix.lower()
            if parsed.scheme != "https" or not parsed.hostname or parsed.username or suffix not in EXTS:
                raise ImageError("Archive entry must point to an HTTPS ISO, ZIP, RAR or 7z file")
            identity = url + "|" + json.dumps(value, sort_keys=True)
        cache_id = hashlib.sha256(identity.encode()).hexdigest()
        staged = self.cache / (cache_id + ".iso")
        reference = load_map(self.hashes)
        ref = next((v for k, v in reference.items() if key(k) == key(name)), {})
        if source == "archive" and isinstance(value, dict):
            ref = {**ref, **{k: value[k] for k in ("sha256", "media", "serial") if k in value}}
        if source == "primary" and "media" not in ref and value.parent.name.upper() in {"CD", "DVD"}:
            ref = {**ref, "media": value.parent.name.upper()}
        if source == "primary" and suffix == ".iso":
            return self.metadata(value, ref)
        with tempfile.TemporaryDirectory(prefix=".stage-", dir=self.cache) as folder:
            temporary = Path(folder)
            if staged.is_file():
                return self.metadata(staged, ref)
            original = value
            if source == "archive":
                original = temporary / ("archive" + suffix)
                with urllib.request.urlopen(url, timeout=60) as response:
                    if urlsplit(response.url).scheme != "https":
                        raise ImageError("Archive redirected outside HTTPS")
                    bounded_copy(response, original)
            iso = extract(original, temporary / "content.iso")
            metadata = self.metadata(iso, ref)
            os.replace(iso, staged)
            return {**metadata, "file": staged}

    @staticmethod
    def metadata(path, ref):
        size = path.stat().st_size
        if size > MAX_IMAGE:
            raise ImageError("ISO size exceeds the 10 GiB library limit")
        serial = inspect_iso(path)
        digest = sha256(path)
        expected = ref.get("sha256", "").lower()
        if expected and not re.fullmatch("[0-9a-f]{64}", expected):
            raise ImageError("Invalid reference SHA-256")
        if ref.get("serial") and ref["serial"].upper() != serial:
            raise ImageError("Disc serial differs from the selected game's reference")
        return {
            "file": path, "name": path.name, "size": size, "mtime_ns": path.stat().st_mtime_ns,
            "sha256": digest, "serial": serial, "media": "CD" if ref.get("media") == "CD" else "DVD",
            "health": ("verified" if digest == expected else "hash_mismatch") if expected else "structural",
        }
