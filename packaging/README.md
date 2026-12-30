# Build the installers

Run these commands from a clean standalone FolioLingo checkout. Use Python 3.11 or newer. The archives include the application code, notices, launchers and installer scripts. The Windows installer also includes the Rust GUI and bundled license texts. The private Python runtime, dependencies, OCR packs, local LLM and model weights are fetched on first launch.

    python packaging/build.py --portable --out dist

For all three artifacts, build on Windows x64 with stable Rust MSVC, the rust-docs component, Visual Studio C++ build tools, the Windows SDK and Inno Setup 6. Set ISCC to the compiler path if it is outside a standard installation directory. Cargo may need access to crates.io for locked packages.

    python packaging/build.py --all --out dist

For just the Windows installer, use --windows. Each invocation writes SHA256SUMS.txt for the artifacts it built. Do not combine manifests from outdated releases.

## Local verification

The --extract-test build omits uninstall registration and shortcuts. It has a TEST- filename and must never be distributed. To test extraction without downloading Python dependencies, use an empty temporary folder and the following Inno Setup arguments.

    /VERYSILENT /SUPPRESSMSGBOXES /NORESTART /SP- /TASKS="" /DIR="C:\path\to\empty\test-folder"

Verify the installed files against the release tree, then run the checks from INSTALL.md. Test the scripts on each target OS before claiming platform support. Only publish production builds made with --all, --portable or --windows.

## Script identification

The archives include `manga_translator/script_weights.npz`. To regenerate the linear classifier on a Windows development system, run `python packaging/train_script.py` with NumPy, OpenCV and Pillow installed. The script uses locally installed fonts and a fixed seed to typeset random strings for nine writing systems. Only numeric coefficients are packaged. The reader can still transcribe without the classifier when the file is missing. Script scores are routing hints for OCR.
