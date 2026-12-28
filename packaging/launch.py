import os
from pathlib import Path
import runpy
import sys


root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root))
if sys.argv[1:2] == ["cli"]:
    from manga_translator.cli import main

    sys.argv[0] = "FolioLingo"
    raise SystemExit(main(sys.argv[2:]))
if sys.argv[1:] == ["web"]:
    os.chdir(root)
    sys.argv = [
        "streamlit", "run", str(root / "manga_translator_ui.py"),
        "--server.address=127.0.0.1", "--browser.serverAddress=127.0.0.1",
        "--browser.gatherUsageStats=false", "--server.fileWatcherType=none",
    ]
    runpy.run_module("streamlit", run_name="__main__")
else:
    raise SystemExit("Expected web or cli.")
