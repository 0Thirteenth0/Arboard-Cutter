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
4. Add Inno Setup 6 to PATH. Run `tools/build_release.ps1 -CertificateThumbprint ''`. Verify the matching executable and installer versions, runtime notices, and the packaged self-test exit code. Check the installer on a disposable Windows runner, including job association, reinstall and removal. Never replace a working installation just to test a build.
5. Place the two upstream archives listed below in a separate folder. Run `python tools/package_release.py ..\candidate.zip --assemble ..\distribution --upstream ..\source-downloads`. The tool compares the build inputs to the snapshot, verifies upstream SHA-256 values, checks ZIP integrity and writes a new folder. It refuses to replace an earlier distribution.
6. Check each file against the manifest, including after transfer. Store test results and proof files separately. Confirm the final release commit and tag reproduce the snapshot inputs. Obtain publishing approval before uploading any files. Pin a draft release to that commit, verify the assets and then publish. Keep the previous release available for rollback.

## Test the Windows installer

Run `tools/test_installer.ps1 -PackageDirectory <folder>` on a fresh GitHub-hosted Windows x64 runner. The script refuses to run on an ordinary developer workstation. Supply the portable executable, installer and license ZIP from the same candidate. The Windows workflow also runs the script on each CI build.

The test downloads the official 1.2.4 installer and notices and checks their pinned hashes before use. It exercises a clean install and removal, then installs 1.2.4 with a custom path and the desktop shortcut disabled, upgrades without repeating those choices, reinstalls and removes the application. It checks the installed bytes, shortcuts, job association, notices, self-tests and survival of settings and a saved job file. Release verification should use the final distribution binaries and record their hashes alongside the test result. Update the baseline version and hashes when the previous public release changes.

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
environment into `build/licenses/` and writes a version manifest. Both the batch
build and CI run it before PyInstaller; missing required notices fail the build.
The installer then includes the same license directory. No signing certificate,
commercial PyMuPDF key, or signing charge is involved.
