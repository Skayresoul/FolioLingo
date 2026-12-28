# Install FolioLingo 1.0.0

## Prerequisites

The Python tools use 64-bit Python 3.11 or later with venv and pip. Setup downloads the packages in requirements-manga.txt into a private .venv folder. On Linux, install your distribution's venv package and the runtime libraries for OpenCV, including libGL if required. Package availability depends on your OS, CPU and Python release.

For translation, start a compatible local translation service at http://127.0.0.1:8080/v1 with the alias foliolingo. See README.md for configuration. The service and its data files are installed separately. Keep the service bound to loopback.

For additional OCR languages, install Tesseract separately and install the relevant traineddata files. For vertical text, include the matching *_vert language packs. The app can use Tesseract on PATH or TESSERACT_CMD pointing to its executable. To use a custom language directory, set TESSDATA_PREFIX to that directory before launching. See NOTICE.md for dependency and license information.

## Windows x64

1. Run FolioLingo-1.0.0-Windows-x64-Setup.exe. It installs for the current account.
2. Leave the Python task selected for PDF, scans, the web interface and the CLI. An internet connection is needed for the default pip installation.
3. Open FolioLingo from the Start menu. If Python setup failed or you skipped it, install Python and run Setup-Python.cmd from the application folder.

Web.cmd starts the local web interface. CLI.cmd --help lists command-line options. Setup-Python.cmd --check verifies the Python installation. To install offline from a complete folder of compatible wheels, skip the Python task and run Setup-Python.cmd --wheelhouse "D:\wheels".

Uninstall through Windows Settings. A private Python environment and any files created after installation can remain in the installation folder. Back up your own files before deleting a leftover environment.

## Linux

Extract the archive into a writable folder that you intend to keep. Run the following commands in the extracted FolioLingo-1.0.0 folder.

    ./install.sh
    ./web.sh

For command-line help, run ./cli.sh --help. If an archive manager omitted executable permissions, run the scripts through sh, for example sh ./install.sh.

## macOS

Extract the ZIP into a writable folder. Run Install.command with Terminal, then Web.command. The Linux terminal commands above are also available in the Mac archive. The scripts are unsigned. Inspect the files and follow your organization's software policy.

On both systems the extracted folder is the installation. No global Python packages, system services or shell aliases are installed. Keep that folder in place. After moving it, recreate its private environment with the installer. Use ./install.sh --check for diagnostics or ./install.sh --wheelhouse /path/to/wheels for an offline installation. To uninstall, back up your output and remove the extracted folder.

## Using the web interface

Open the local address printed by Streamlit if a browser does not open automatically. Leave the terminal running while using the app. Press Ctrl+C there to stop it. The native Rust desktop interface is available on Windows only.
