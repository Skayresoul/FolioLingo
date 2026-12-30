# Install FolioLingo 1.1.6

Use a writable folder, a 64-bit system and an internet connection for the first launch. Keep extra space for books, output files and any previous installation. Translation speed depends on the processor and available memory.

| Platform | Approximate download | Recommended free disk space | Model |
| --- | --- | --- | --- |
| Windows | 6 GB | 10 GB | Tencent Hy-MT3-7B Q4_K_M (5,145,531,232 bytes) |
| macOS and Linux | 3 GB | 8 GB | Qwen3-4B-Instruct-2507 Q4_K_M (2,497,281,120 bytes) |

## Windows x64

1. Run `FolioLingo-1.1.6-Windows-x64-Setup.exe` on Windows 10 (1809 or later) or Windows 11. The default folder is `%LOCALAPPDATA%\Programs\FolioLingo`.
2. Open FolioLingo at the end of installation or from the Start menu. Watch the progress in the setup window. If a download stops, retry after reconnecting.
3. Open a book, choose the translation language and save a new PDF. Keep the original for comparison.

`Web.cmd` launches the local web interface. `CLI.cmd --help` lists command-line options. Setup uses Windows PowerShell, curl and tar. No separate Python or model installation is needed.

### Reuse an existing Hy-MT3 model

Before the first launch, copy the [pinned Tencent file](https://huggingface.co/tencent/Hy-MT3-7B-GGUF/resolve/4447cb3fa166b0a9b7219fe942a7fa979ac46423/Hy-MT3-7B-Q4_K_M.gguf) to `models\Hy-MT3-7B-Q4_K_M.gguf` in the application folder. The drive must support files larger than 4 GB. Setup reuses the file after verifying the size and SHA-256 digest (`e08a5098918c6615e1a84fbe714637237bfdc832e17761bdde4bb65878eb17c9`). Run `.\Setup-Python.cmd` or open FolioLingo to complete the test translation.

### Optional CUDA acceleration

Setup installs and tests the CPU engine in `bin\llama`. To use CUDA in the desktop app, place a compatible Windows x64 CUDA build of llama.cpp and its matching DLLs in `bin\llama-cuda`. The app checks for `llama-server.exe` and `ggml-cuda.dll` there. Setup never downloads a CUDA build. Set `FOLIOLINGO_CPU_ONLY=1` before launching to force CPU use.

If the local CUDA engine fails, the app can switch to CPU for the rest of the session. Restart the app to try CUDA again. The desktop app uses three CPU threads, one slot and a 4,096-token context. Windows limits the prompt cache to 256 MiB in addition to model and working memory. A compatible CUDA engine automatically adjusts the number of layers on the GPU to the available memory. The desktop app releases the model before rendering an individual book. It pauses for up to three seconds between requests.

### Recover an interrupted book on Windows

Open the same file or image folder and start translation again. The desktop app repeats text extraction and checks the page text, order, language pair, glossary and proofreading setting before reusing completed pages. If you edited the source text, repeat those edits first. Save manual edits to the translated text separately.

For a single multipage book the app writes a recovery file under `%LOCALAPPDATA%\FolioLingo\Recovery`. This includes source text, translations and the glossary, protected by Windows DPAPI for the current account. After automatic PDF export succeeds, the app clears that file. To discard unfinished work, close FolioLingo and remove the recovery files from that folder. If the folder is unavailable, translation continues in memory. Text-only work, batch jobs and the web interface do not use this recovery folder.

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
- A local llama.cpp engine and the model listed above for your platform. Setup verifies the model's SHA-256 digest and runs a test translation.
- Where supported, tesserocr and 24 Tesseract language and vertical writing packs. If this optional step fails, RapidOCR remains available with more limited language coverage. Install appropriate system fonts if characters appear as empty boxes.

Setup downloads from GitHub and its file hosts, PyPI and Hugging Face. Keep these sites accessible during setup. The managed files are under `.runtime`, `.venv`, `bin/llama` and `models` in the application folder. Translations run on your device and require no API key. See `NOTICE.md` in the application folder.

## Repair or upgrade

With **Detect language**, the reader checks each line locally. A small script classifier is bundled. The optional OCR packs enable alternative readings for ambiguous regions and vertical text. The Windows app shows the page language and confidence when available. If the hint is missing or the reading looks wrong, select the original language and reopen the file.

To update from 1.1.0, 1.1.1, 1.1.2, 1.1.3, 1.1.4 or 1.1.5 on Windows, close FolioLingo and run the new installer in the same folder. Version 1.1.6 reuses a healthy Python environment, OCR packs and CPU engine. It downloads and verifies Hy-MT3 separately and leaves the old `models\translation.gguf` in place. macOS and Linux continue to use `models/translation.gguf`.

Close the app before running a repair. From a terminal in the application folder, use these commands.

| Purpose | Windows | macOS and Linux |
| --- | --- | --- |
| Finish interrupted setup | `.\Setup-Python.cmd` | `sh ./install.sh` |
| Check the installed components offline | `.\Setup-Python.cmd --check` | `sh ./install.sh --check` |
| Reinstall packages and check downloads | `.\Setup-Python.cmd --repair` | `sh ./install.sh --repair` |

Setup can resume an incomplete model download when the server supports byte ranges. A mismatched model or server directory is preserved with a `.previous-…` suffix before replacement. A previous Python environment may be retained under `.runtime`. Back up custom files before upgrading. If you move a portable installation, run setup again in its new folder.

To uninstall on Windows, use Windows Settings. Downloaded runtime files can remain in the application directory. On macOS and Linux the extracted folder is the installation. Back up your own documents and custom files before removing that folder.
