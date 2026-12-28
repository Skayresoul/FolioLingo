# FolioLingo

A project by [Skayresoul](https://github.com/Skayresoul).

## Distribution

This repository contains application source and packaging instructions. Font files, OCR data packs, translation weights and external server executables are not included. Check the applicable terms for any files you install separately.

The Windows installer includes third-party license texts for the Rust runtime, linked crates and Inno Setup in the notices directory. See [Cargo.lock](desktop/Cargo.lock) for the crate versions.

## Python components

The setup scripts install dependencies into a separate environment using [requirements-manga.txt](requirements-manga.txt). Retain the notices supplied with those dependencies. Upstream projects include [PyMuPDF](https://github.com/pymupdf/PyMuPDF), [Pillow](https://github.com/python-pillow/Pillow), [NumPy](https://github.com/numpy/numpy), [OpenCV](https://github.com/opencv/opencv), [RapidOCR](https://github.com/RapidAI/RapidOCR), [ONNX Runtime](https://github.com/microsoft/onnxruntime), [Requests](https://github.com/psf/requests) and [Streamlit](https://github.com/streamlit/streamlit).

## Optional tools

[Tesseract](https://github.com/tesseract-ocr/tesseract) and [llama.cpp](https://github.com/ggml-org/llama.cpp) are independent projects. Use their own instructions and licenses when installing them. No third-party endorsement is implied.
