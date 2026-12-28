<p align="center">
  <img src="assets/mark.svg" width="104" alt="FolioLingo">
</p>

<h1 align="center">FolioLingo</h1>
<p align="center"><b>Translate a comic and keep its artwork.</b><br>
Open a book, edit the dialogue and save a new PDF with the translation inside the speech bubbles.</p>

<p align="center">
  <a href="https://github.com/Skayresoul/FolioLingo/releases/latest"><b>Download</b></a> ·
  <a href="packaging/INSTALL.md">Installation</a> ·
  <a href="https://github.com/Skayresoul/FolioLingo/issues">Report a problem</a>
</p>

![Sample page showing dialogue before and after translation](assets/demo.png)

## Choose an edition

| Platform | Download | Interface |
| --- | --- | --- |
| Windows x64 | [Setup.exe](https://github.com/Skayresoul/FolioLingo/releases/download/v1.0.0/FolioLingo-1.0.0-Windows-x64-Setup.exe) | Native Rust app, local web app and CLI |
| macOS | [ZIP](https://github.com/Skayresoul/FolioLingo/releases/download/v1.0.0/FolioLingo-1.0.0-macOS.zip) | Local web app and CLI |
| Linux | [tar.gz](https://github.com/Skayresoul/FolioLingo/releases/download/v1.0.0/FolioLingo-1.0.0-Linux.tar.gz) | Local web app and CLI |

**Before translating**, set up a local translation service. The downloads include the app and setup scripts. Translation data and Tesseract language packs are separate. PDF and image tools require Python 3.11+ and an initial dependency download. See the [installation guide](packaging/INSTALL.md).

## Read a chapter in another language

1. Select the source language for scans. Use automatic detection for mixed pages. Choose the output language.
2. Open a PDF, CBZ, ZIP, image or folder of pages. Check the recognized text before translating an entire volume.
3. Choose **Translate and save PDF** on Windows. The app writes a new file next to the original. Use **Edit text** to change a line, then export again.

The Windows edition can batch books, arrange pages, merge pictures into a PDF without translation and change lettering without repeating the translation. The CLI exports text or a text-only PDF.

| Input | What happens |
| --- | --- |
| PDF with selectable text | Reads the existing text where possible |
| Scans, images and comics | Groups recognized text into dialogue and fits translated lines to the page |
| TXT, Markdown or OCR JSON | Translates text with optional glossary entries and a second review pass |

### Interface languages

English · Русский · 简体中文 · 日本語 · 한국어 · Deutsch · Français · Español · Italiano · Português (Brasil) · Українська

Interface language and translation direction are independent. Choose **More → Interface language** in the Windows app.

### Local setup

Run a compatible translation service on `127.0.0.1:8080` with the alias `foliolingo`. It must support `GET /v1/models` and `POST /v1/chat/completions`, including structured JSON responses. For example, with a compatible local llama.cpp installation and a translation file you have permission to use, run

```sh
llama-server -m /path/to/translation.gguf --alias foliolingo --host 127.0.0.1 --port 8080 -c 12288
```

The Windows app also looks for `bin/llama/llama-server.exe` and `models/translation.gguf` in the app directory if the service is unavailable. The Python interfaces accept `MANGA_BASE_URL` for a different loopback address and `MANGA_MODEL` for a different service alias.

For vertical Japanese or Chinese scans, install Tesseract with `jpn` and `jpn_vert`, `chi_sim` and `chi_sim_vert`, or `chi_tra` and `chi_tra_vert`. The app lays out translations horizontally. A compatible system font improves regional glyph forms.

### From source

```sh
python -m venv .venv
# Linux or macOS
. .venv/bin/activate
python -m pip install -r requirements-manga.txt
python -m streamlit run manga_translator_ui.py --server.address 127.0.0.1
```

On Windows, use `.venv\Scripts\Activate.ps1` in PowerShell. To build the native app with Rust MSVC and the Windows SDK, run

```powershell
cargo build --release --locked --manifest-path desktop/Cargo.toml
Copy-Item desktop/target/release/manga-desk.exe ./FolioLingo.exe
```

Keep the executable beside `manga_translator` and the environment. For a text-only command try

```sh
python -m manga_translator.cli --from ja --to en --text "駅はどこですか？" --fast
```

### Privacy and limitations

The translation client sends dialogue, context and glossary entries to your local service. Page images stay in the document tools. The Python interfaces support a local translation cache. Disable it in settings or pass `--no-cache` to the CLI if needed.

Decorative lettering, transparent balloons and text across drawings can leave artifacts. Review names, implied subjects, jokes and time expressions. Use only material you have permission to process. When reporting a bug, share a minimal example you can distribute and remove personal paths.

[Third-party notices](NOTICE.md) · [Build installers](packaging/build.py)
