# Windows release packaging

An unsigned x64 distribution contains exactly five files. Keep the standalone program, setup, notices, source and checksums together when publishing a release.

- `ArtboardCutter-<version>-Setup.exe` installs the program, notices and job-file association.
- `ArtboardCutter.exe` is the portable executable.
- `ArtboardCutter-<version>-Licenses.zip` contains the project license, notices and runtime license texts.
- `ArtboardCutter-<version>-Source.zip` contains an application ZIP, PyMuPDF and MuPDF source archives, and build directions.
- `SHA256SUMS.txt` lists the SHA-256 hashes of those four files.

## Build and verify a candidate

1. Choose a new version in `src/artboard_cutter_core/version.py`. Update release notes and run `python tools/generate_version_metadata.py`. Check the application inputs, including new modules, tests and published screenshots. Local logs, job files, artwork, build output and private development notes stay outside the application ZIP.
2. Run `python tools/package_release.py ..\candidate.zip` in the prepared checkout. Choose a new filename each time. Extract the snapshot into an empty directory and run the remaining steps from that copy. The snapshot has no Git dependency.
3. Install the pinned dependencies as described in the README. Run `python -m unittest discover -s tests -v`, `python -m pip check` and the compile checks. Test with Poppler available for independent rendering.
4. Install Inno Setup 6 and run `.\tools\build_release.ps1 -CertificateThumbprint ''`. The script looks for `ISCC.exe` on PATH and in the usual per-user and system folders. It fails if the compiler is missing. Use `build_exe.bat` for the portable application alone. Verify the executable and installer versions, runtime notices and packaged self-test exit code.
5. Place the two upstream archives listed below in a separate folder. Run `python tools/package_release.py ..\candidate.zip --assemble ..\distribution --upstream ..\source-downloads`. The tool compares the build inputs to the snapshot, verifies upstream SHA-256 values, checks ZIP integrity and writes a new folder. It refuses to replace an earlier distribution.
6. Check each file against the manifest. [Test installation and upgrade](#test-the-windows-installer) on a disposable Windows runner using the files from this distribution. Compare the recorded hashes with the manifest. Repeat those checks if either executable changes. Store test results and proof files separately.
7. Obtain publishing approval before uploading a release. Confirm that the tagged commit reproduces the snapshot inputs. Pin a draft release to that commit, verify the assets and then publish. Download the public assets, compare them with the local manifest and keep the previous release available for rollback.

## Test the Windows installer

Run `.\tools\test_installer.ps1 -PackageDirectory <folder>` on a fresh GitHub-hosted Windows x64 runner. Supply the portable executable, installer and license ZIP from the same candidate. The script refuses to run on an ordinary developer workstation. Never replace a working installation to test a build. The Windows workflow also runs the script on each CI build.

The upgrade baseline is the [published 1.7.2 release](https://github.com/0Thirteenth0/Artboard-Cutter/releases/tag/v1.7.2). The test verifies the pinned installer, executable, icon and notice hashes. It checks a clean install and removal, then upgrades a default installation after asking Windows to render the desktop icon. A second upgrade and reinstall must preserve a custom path and the choice to omit the desktop shortcut. The installed notices must match the candidate license bundle. Both the installed and portable versions open a shared canvas with two artboards and check their relative positions, selection, cuts and export formats.

The test compares the installed icon against the source artwork and checks how Windows renders the shortcuts at 16, 32, 48, 64 and 96 pixels. When testing only the packaged files, pass the approved ICO file's SHA-256 as `-ExpectedIconSHA256`. The script saves rendered PNGs under `Artboard installation checks\Icon checks` in the runner's temporary directory.

Check the installed bytes against the portable executable, verify the shortcuts, job association and notices, and run the application self-tests. After removal, verify that the application files and registrations are gone, settings and saved jobs survive, and the portable program still works. Update the baseline version and hashes in `tools/test_installer.ps1` when preparing the next release.

The installer test gives each setup, uninstall and self-test process two minutes. If one fails or times out, check the last process named in the workflow output and the final lines of its Inno Setup or self-test log, when available.

Before reverting to 1.3.0, keep the original job files or save [version 1 copies](guide.md#save-job--load-job). Jobs with overlap marks enabled or an unapplied panel count use format 2 and require 1.4.0.

## Source provenance

PyMuPDF's unmodified source distribution was obtained from PyPI:

- Filename: `pymupdf-1.28.2.tar.gz`
- URL: https://files.pythonhosted.org/packages/a3/fb/b6761fa2d5266f2cdb24c3b91f4023070ab7848381417678e7a289a1d52a/pymupdf-1.28.2.tar.gz
- SHA-256: `5e0be7908a715aa20333caddd73f1d6f01e4cd0c26e869fa2dd0b7f344da2249`

The separate MuPDF archive, including third-party sources, was downloaded from
the official MuPDF server:

- URL: https://mupdf.com/downloads/archive/mupdf-1.28.2-source.tar.gz
- SHA-256: `44075a84e329db55b9bef5f342a70fd26d69e48ad1d33cb89d9664581c641156`

`tools/collect_licenses.py` copies upstream notices verbatim from the pinned build
environment into `build/qt/licenses/` and writes a version manifest. It also includes the GPLv3 and LGPLv3 texts under `assets/licenses/`. Both the batch
build and CI run it before PyInstaller. Missing required notices fail the build.
The installer then includes the same license directory. No signing certificate,
commercial PyMuPDF key, or signing charge is involved.
