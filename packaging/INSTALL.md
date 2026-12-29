# Install FolioLingo 1.1.1

Use a writable folder, a 64-bit system and an internet connection for the first launch. Allow about 3 GB of downloads and 8 GB of free disk space. Keep extra space for books, output files and any previous installation. We recommend 8 GB of RAM or more for the local model. Translation speed depends on the processor and available memory.

## Windows x64

1. Run `FolioLingo-1.1.1-Windows-x64-Setup.exe` on Windows 10 (1809 or later) or Windows 11. The default folder is `%LOCALAPPDATA%\Programs\FolioLingo`.
2. Open FolioLingo at the end of installation or from the Start menu. Watch the progress in the setup window. If a download stops, retry after reconnecting.
3. Open a book, choose the translation language and save a new PDF. Keep the original for comparison.

`Web.cmd` launches the local web interface. `CLI.cmd --help` lists command-line options. Setup uses Windows PowerShell, curl and tar. No separate Python or model installation is needed.

## macOS and Linux

These portable editions are experimental. Extract the entire archive into a writable folder you intend to keep. Start the local web interface with one command from that folder.

| System | Launch |
| --- | --- |
| macOS, Apple Silicon or Intel | Open `Web.command` in Terminal or run `sh ./web.sh` |
| Linux, x86_64 or ARM64 | Run `sh ./web.sh` |

Use a recent OS with curl, tar and sha256sum or shasum. Linux requires glibc, compatible system libraries for the Ubuntu build of llama.cpp, OpenMP and OpenCV (including libGL where applicable). Availability of binary Python packages varies by OS version. The additional Tesseract wheels for macOS require macOS 15 or later. The files are unsigned. Follow your organization's software policy.

Open the loopback address printed by Streamlit if a browser does not open. Keep the terminal running and press Ctrl+C to stop. For a command-line translation, run

```sh
sh ./cli.sh --from ja --to en --text "駅はどこですか？" --fast
```

## What first launch installs

- A private Python 3.12 runtime, a virtual environment, PDF tools and RapidOCR.
- A local llama.cpp engine and the Qwen3-4B-Instruct-2507 Q4_K_M model. The model alone is 2,497,281,120 bytes. Setup verifies its SHA-256 and checks that the engine can answer a translation request.
- Where supported, tesserocr and 24 Tesseract language and vertical writing packs. If this optional step fails, RapidOCR remains available with more limited language coverage. Install appropriate system fonts if characters appear as empty boxes.

Setup downloads from GitHub and its file hosts, PyPI and Hugging Face. Keep these sites accessible during setup. The managed files are under `.runtime`, `.venv`, `bin/llama` and `models` in the application folder. Translations run on your device and require no API key. See [notices](https://github.com/Skayresoul/FolioLingo/blob/v1.1.1/NOTICE.md).

## Repair or upgrade

To update from 1.1.0 on Windows, close FolioLingo and run the new installer in the same folder. Version 1.1.1 reuses the existing runtime, OCR packs and local model when the installation is complete.

Close the app before running a repair. From a terminal in the application folder, use these commands.

| Purpose | Windows | macOS and Linux |
| --- | --- | --- |
| Finish interrupted setup | `.\Setup-Python.cmd` | `sh ./install.sh` |
| Check the installed components offline | `.\Setup-Python.cmd --check` | `sh ./install.sh --check` |
| Reinstall packages and check downloads | `.\Setup-Python.cmd --repair` | `sh ./install.sh --repair` |

Setup can resume an incomplete model download when the server supports byte ranges. A mismatched model or server directory is preserved with a `.previous-…` suffix before replacement. A previous Python environment may be retained under `.runtime`. Back up custom files before upgrading. If you move a portable installation, run setup again in its new folder.

To uninstall on Windows, use Windows Settings. Downloaded runtime files can remain in the application directory. On macOS and Linux the extracted folder is the installation. Back up your own documents and custom files before removing that folder.
