"""Publish a signed Android APK into the customer server update feed."""
import argparse
import hashlib
import json
import os
import tempfile
import zipfile
from pathlib import Path

BASE = Path(__file__).resolve().parent


def atomic(path, data):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as output:
        temporary = Path(output.name)
        try:
            output.write(data)
        except BaseException:
            output.close()
            temporary.unlink(missing_ok=True)
            raise
    try:
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def publish(apk, version, name, data):
    if not 0 < version <= 2100000000 or not name.strip() or len(name) > 64:
        raise ValueError("Specify a valid version code and display version")
    if apk.stat().st_size > 100 * 1024**2:
        raise ValueError("APK exceeds the updater size limit")
    payload = apk.read_bytes()
    with zipfile.ZipFile(apk) as archive:
        if not {"AndroidManifest.xml", "classes.dex"} <= set(archive.namelist()) or archive.testzip():
            raise ValueError("Invalid APK archive")
    if b"APK Sig Block 42" not in payload:
        raise ValueError("Use an APK signed by the owner")
    digest = hashlib.sha256(payload).hexdigest()
    folder = data / "android-releases"
    folder.mkdir(parents=True, exist_ok=True)
    latest = folder / "latest.json"
    if latest.is_file():
        previous = json.loads(latest.read_text())
        if version < previous["versionCode"] or (version == previous["versionCode"] and digest != previous["sha256"]):
            raise ValueError("The version code must increase for a different APK")
    name_on_disk = f"{version}-{digest}.apk"
    atomic(folder / name_on_disk, payload)
    manifest = {"versionCode": version, "versionName": name, "sha256": digest,
                "size": len(payload), "apk": "/updates/android/" + name_on_disk}
    atomic(latest, (json.dumps(manifest, indent=2) + "\n").encode("utf-8"))
    return manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("apk", type=Path)
    parser.add_argument("version_code", type=int)
    parser.add_argument("version_name")
    parser.add_argument("--data-dir", type=Path, default=Path(os.environ.get("GP_DATA", BASE / "data")))
    args = parser.parse_args()
    print(json.dumps(publish(args.apk, args.version_code, args.version_name, args.data_dir), indent=2))


if __name__ == "__main__":
    main()
