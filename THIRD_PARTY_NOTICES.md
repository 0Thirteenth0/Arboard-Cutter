# Third-party notices and source

Artboard Cutter is distributed under AGPL-3.0-only. See [LICENSE](LICENSE) and
[NOTICE](NOTICE). Dependencies are used unmodified and retain their own terms.
This notice does not replace any dependency's full license text.

The installer includes a `licenses/` directory. The standalone download is
accompanied by `ArtboardCutter-<version>-Licenses.zip` from the same release.
The executable also embeds these notices. `licenses/manifest.json` records
the Python and dependency versions, runtime notices and license files copied
from each distribution at build time.
Some upstream notices cover optional codecs that the application does not use.

## Components

| Component | Version in this release | License / upstream source |
| --- | --- | --- |
| PyMuPDF and MuPDF | 1.28.2 | AGPLv3; [PyMuPDF source](https://pypi.org/project/PyMuPDF/1.28.2/#files) and [MuPDF source](https://mupdf.com/downloads/archive/mupdf-1.28.2-source.tar.gz) |
| Pillow | 13.0.0 | MIT-CMU/Pillow license and bundled-library notices; [source](https://pypi.org/project/Pillow/13.0.0/#files) |
| Qt 6 | 6.12.1 | Open-source Qt libraries and plugins. [Module notices](https://doc.qt.io/qt-6/licenses-used-in-qt.html) and [Qt source](https://download.qt.io/archive/qt/6.12/6.12.1/submodules/) |
| PySide6 Essentials and Shiboken6 | 6.12.1 | [Qt for Python licenses](https://doc.qt.io/qtforpython-6/licenses.html) and [source](https://code.qt.io/cgit/pyside/pyside-setup.git/tree/?h=v6.12.1). See `licenses/Qt/gpl-3.0.txt` and `licenses/Qt/lgpl-3.0.txt`. |
| pywin32 | 312 | Python/PSF-style and component-specific notices; [source](https://github.com/mhammond/pywin32/tree/b312) |
| NumPy | 2.5.1 | BSD-3-Clause and bundled-library notices/exceptions; [source](https://pypi.org/project/numpy/2.5.1/#files) |
| tifffile | 2026.7.31 | BSD-3-Clause; [source](https://pypi.org/project/tifffile/2026.7.31/#files) |
| imagecodecs | 2026.6.26 | BSD-3-Clause and codec-specific terms; [source](https://pypi.org/project/imagecodecs/2026.6.26/#files) |
| CPython | See `python` in `licenses/manifest.json` | PSF and bundled-library notices. [Source releases](https://www.python.org/downloads/source/) |
| Barlow typeface | Bundled in `src/artboard_cutter_desk/look/fonts` | SIL Open Font License 1.1; [source](https://github.com/jpt/barlow). See `licenses/Barlow/OFL.txt`. |
| Phosphor Icons | Bundled in `src/artboard_cutter_desk/look/icons` | MIT; [source](https://github.com/phosphor-icons/core). See `licenses/Phosphor Icons/LICENSE`. |
| PyInstaller bootloader/runtime | 6.22.0 | GPL with bootloader distribution exception; [source](https://pypi.org/project/pyinstaller/6.22.0/#files) |

## Corresponding source and rebuilding

Download `ArtboardCutter-<version>-Source.zip` from the [release](https://github.com/0Thirteenth0/Artboard-Cutter/releases)
matching your application version. It includes the application source,
build scripts and the official `pymupdf-1.28.2.tar.gz` and
`mupdf-1.28.2-source.tar.gz` source distributions. MuPDF's archive includes its
third-party sources. See the
archive's `README-SOURCE.md`, PyMuPDF's `setup.py`, and MuPDF's build instructions.
The release also provides GitHub's ordinary source archives for the application
alone. The other unmodified dependencies' source locations are listed above.

To rebuild the app, follow the source repository's README and pinned
`requirements.txt` / `requirements-dev.txt`. No signing certificate or license
key is needed for the AGPL build. Do not remove license/source notices when
redistributing. Keep the corresponding sources available alongside binaries.
