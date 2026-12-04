"""Open the local app preview with a small synthetic ISO and isolated test state."""
import os
import sys
import tempfile
import threading
import webbrowser
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "tests"))
from fixture import make_iso
from server import main

with tempfile.TemporaryDirectory(prefix="GP-PS2-preview-") as temp:
    data = Path(temp)
    library = data / "library"
    library.mkdir()
    make_iso(library / "Tekken 5.iso")
    for name in ("GP_APP_ORIGIN", "GP_PRIMARY_BRIDGE", "GP_RAZORPAY_KEY", "GP_RAZORPAY_SECRET", "GP_RAZORPAY_WEBHOOK"):
        os.environ.pop(name, None)
    os.environ.update(GP_DATA=str(data), GP_PRIMARY=str(library))
    sys.argv = [sys.argv[0], "--demo"]
    print("This preview supplies a non-playable test image under the Tekken 5 catalog entry.", flush=True)
    threading.Timer(1, lambda: webbrowser.open("http://127.0.0.1:8740")).start()
    try:
        main()
    except KeyboardInterrupt:
        pass
