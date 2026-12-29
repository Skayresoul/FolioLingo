<p align="center">
  <img src="assets/mark.svg" width="104" alt="FolioLingo">
</p>

<h1 align="center">FolioLingo</h1>
<p align="center"><b>Translate comics with a local LLM.</b><br>
Read manga, edit dialogue and export a new PDF with the translation inside the speech bubbles.</p>

<p align="center">
  <a href="https://github.com/Skayresoul/FolioLingo/releases/latest"><b>Download</b></a> ·
  <a href="packaging/INSTALL.md">Installation</a> ·
  <a href="https://github.com/Skayresoul/FolioLingo/issues">Report a problem</a>
</p>

## Demo

<picture>
  <source media="(prefers-reduced-motion: reduce)" srcset="https://raw.githubusercontent.com/Skayresoul/FolioLingo/main/assets/demo.png">
  <img src="https://raw.githubusercontent.com/Skayresoul/FolioLingo/main/assets/foliolingo-demo.gif" width="896" alt="A cat rushes to catch a train. The Japanese line becomes “Oh no, we only have three minutes left!” in the same speech bubble.">
</picture>

**Download the 10-second demo** · [Japanese → English](https://github.com/Skayresoul/FolioLingo/raw/refs/heads/main/assets/FolioLingo-JA-EN.mp4) · [Japanese → Russian](https://github.com/Skayresoul/FolioLingo/raw/refs/heads/main/assets/FolioLingo-JA-RU.mp4) · [Still comparison](assets/demo.png)

The clip compares the original and exported PDFs. Actual translation time depends on your hardware.

## Get started

| Platform | Download | First launch |
| --- | --- | --- |
| Windows x64 | [Setup.exe](https://github.com/Skayresoul/FolioLingo/releases/download/v1.1.1/FolioLingo-1.1.1-Windows-x64-Setup.exe) | Install and open **FolioLingo** |
| macOS, Apple Silicon or Intel | [ZIP](https://github.com/Skayresoul/FolioLingo/releases/download/v1.1.1/FolioLingo-1.1.1-macOS.zip) | Extract and run `Web.command` |
| Linux, x64 or ARM64 with glibc | [tar.gz](https://github.com/Skayresoul/FolioLingo/releases/download/v1.1.1/FolioLingo-1.1.1-Linux.tar.gz) | Extract and run `sh ./web.sh` |

**The first launch needs internet access.** Allow about 3 GB of downloads and 8 GB of free disk space. FolioLingo prepares a private Python environment, installs OCR, downloads llama.cpp and [Qwen3-4B-Instruct-2507](https://huggingface.co/unsloth/Qwen3-4B-Instruct-2507-GGUF) (Q4_K_M, 2.50 GB), and runs a test translation. No account, API key or separate model server is required. Subsequent translations work offline.

Windows includes the native Rust desktop app. All three packages include a local web interface and a CLI. The macOS and Linux archives are experimental. See the [setup and recovery guide](packaging/INSTALL.md) for system requirements and upgrade notes.

## Translate a chapter on Windows

1. Open a PDF, CBZ, ZIP, image or folder. Select the source language for scans, then choose the output language.
2. Check a few pages. Use **Edit text** to correct names, dialogue or line breaks.
3. Choose **Translate and save PDF**. The app writes a new file next to the original.

If a translation stops, keep the document open and start the translation again. The Windows app resumes at the first unfinished page when the text, languages, glossary and proofreading setting are unchanged. This progress is held in memory for a single open document. Closing the app clears it.

Queue several books, reorder images or combine them into a PDF without translation. Adjust lettering and export again without retranslating the dialogue. For a text-only workflow the CLI accepts plain text, Markdown and OCR JSON.

### Interface languages

English · Русский · 简体中文 · 日本語 · 한국어 · Deutsch · Français · Español · Italiano · Português (Brasil) · Українська

Choose **More → Interface language** in the Windows app. Translation direction is independent of the interface language.

### How it works

FolioLingo reads embedded PDF text where possible and uses local OCR for scans. It groups dialogue, translates it with a glossary and an optional second pass, then fits the text to the page. Vertical Japanese and Chinese scans benefit from the extra Tesseract packs. Translated text is laid out horizontally.

The default engine listens on a temporary loopback port and requires a session key. Document images stay in the document tools. Only dialogue, context and glossary entries go to the local LLM. Python tools can cache translations locally. Disable the cache in settings or pass `--no-cache` to the CLI.

### From source

Use a clean checkout in a writable folder. On Windows run the following in PowerShell to set up the runtime and try the CLI.

```powershell
.\packaging\setup.ps1
.\.venv\Scripts\python.exe -I packaging\launch.py cli --from ja --to en --text "駅はどこですか？" --fast
```

To build the desktop app with Rust MSVC and the Windows SDK, run

```powershell
cargo build --release --locked --manifest-path desktop/Cargo.toml
Copy-Item desktop/target/release/manga-desk.exe ./FolioLingo.exe
```

On Linux or macOS, build a portable archive with Python 3.11+ and launch it from the extracted folder.

```sh
python3 packaging/build.py --portable --out dist
```

Advanced users of the Python interfaces can specify a compatible loopback endpoint with `MANGA_BASE_URL` and its alias with `MANGA_MODEL`. These change the translation endpoint only. Packaged launchers still prepare the default engine.

### Limitations

Decorative lettering, transparent balloons and text across drawings can leave artifacts. Review names, implied subjects, jokes and time expressions. Use material you have permission to process. For bug reports, share a minimal example you can distribute and remove personal paths.

[Third-party notices](NOTICE.md) · [Build installers](packaging/build.py)
