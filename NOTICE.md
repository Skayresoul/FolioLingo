# FolioLingo

A project by [Skayresoul](https://github.com/Skayresoul).

## Distribution

This repository contains application source and packaging instructions. Font files, OCR data packs, translation weights and external server executables are not included. Check the applicable terms for any files you install separately.

The Windows installer includes third-party license texts for the Rust runtime, linked crates and Inno Setup in the notices directory. See [Cargo.lock](desktop/Cargo.lock) for the crate versions.

## Python components

The setup scripts install dependencies into a separate environment using [requirements-manga.txt](requirements-manga.txt). Retain the notices supplied with those dependencies. Upstream projects include [PyMuPDF](https://github.com/pymupdf/PyMuPDF), [Pillow](https://github.com/python-pillow/Pillow), [NumPy](https://github.com/numpy/numpy), [OpenCV](https://github.com/opencv/opencv), [RapidOCR](https://github.com/RapidAI/RapidOCR), [ONNX Runtime](https://github.com/microsoft/onnxruntime), [Requests](https://github.com/psf/requests) and [Streamlit](https://github.com/streamlit/streamlit).

## First launch

The setup program retrieves separate upstream files. Their licenses and notices apply independently of this project.

- [CPython](https://docs.python.org/3/license.html) via [python-build-standalone](https://github.com/astral-sh/python-build-standalone/releases/tag/20261215) and its bundled libraries.
- [llama.cpp](https://github.com/ggml-org/llama.cpp) (MIT).
- Windows 1.1.5 uses [Tencent Hy-MT3-7B Q4_K_M](https://huggingface.co/tencent/Hy-MT3-7B-GGUF/tree/4447cb3fa166b0a9b7219fe942a7fa979ac46423). See [Tencent’s model card](https://huggingface.co/tencent/Hy-MT3-7B-GGUF) for the applicable terms.
- macOS and Linux use [Qwen3-4B-Instruct-2507](https://huggingface.co/Qwen/Qwen3-4B-Instruct-2507) (Apache 2.0), using the [Unsloth GGUF conversion](https://huggingface.co/unsloth/Qwen3-4B-Instruct-2507-GGUF/tree/a06e946bb6b655725eafa393f4a9745d460374c9).
- [Tesseract](https://github.com/tesseract-ocr/tesseract), [tessdata_fast](https://github.com/tesseract-ocr/tessdata_fast/tree/87416418657359cb625c412a48b6e1d6d41c29bd) and [tesserocr](https://pypi.org/project/tesserocr/2.13.0/) where compatible.
- [Microsoft Visual C++ runtime](https://pypi.org/project/msvc-runtime/) on Windows when the system libraries are missing.

No third-party endorsement is implied.
