"""Freeze reviewed build inputs, then assemble a local Windows release without publishing."""

from __future__ import annotations

import argparse
import hashlib
import shutil
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile

ROOT = Path(__file__).resolve().parents[1]
if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))

from src.artboard_cutter_core.version import APP_VERSION
from tools.generate_version_metadata import version_parts

PREFIX = f"ArtboardCutter-{APP_VERSION}"
NOTICES = ("LICENSE", "NOTICE", "THIRD_PARTY_NOTICES.md")
UPSTREAM = {
    "pymupdf-1.28.2.tar.gz": "5e0be7908a715aa20333caddd73f1d6f01e4cd0c26e869fa2dd0b7f344da2249",
    "mupdf-1.28.2-source.tar.gz": "44075a84e329db55b9bef5f342a70fd26d69e48ad1d33cb89d9664581c641156",
}


def source_inputs(root: Path) -> list[str]:
    """Include new modules and tests even when the checkout has uncommitted fixes."""
    names = {
        *NOTICES, ".github/workflows/windows-build.yml", ".gitignore", "README.md", "CHANGELOG.md",
        "artboard_cutter.py", "artboard_cutter_gui_advanced.py", "ArtboardCutter.spec",
        "requirements.txt", "requirements-dev.txt", "build_exe.bat",
        "installer/ArtboardCutter.iss", "installer/version.iss", "installer/version_info.txt",
        "assets/artboard_cutter.ico", "assets/artboard_cutter_icon.png", "tests/helpers.py",
        "tools/build_release.ps1", "tools/test_installer.ps1", "tools/collect_licenses.py", "tools/generate_version_metadata.py",
        "tools/generate_icon.py", "tools/package_release.py", "docs/releasing.md", "docs/testing.md",
        "tests/tk_reference.py", "tests/tk_style.py", "tests/qt_case.py", "tests/file_holders.py",
        "tools/benchmark_ui.py", "tools/benchmark_canvas.py", "tools/compare_outputs.py", "tools/ui_reference.py",
        "docs/screenshots/shared-canvas.png",
        "docs/examples/Harbor.pdf", "docs/qt-migration.md", "docs/screenshots/studio-qt.png",
        "docs/screenshots/manual-qt.png", "docs/screenshots/led-qt.png", "docs/screenshots/output-qt.png",
        "assets/brand/wave.svg", "assets/brand/fold.svg", "assets/brand/cut.svg",
        "docs/benchmarks/queue-100.json", "docs/benchmarks/queue-1000.json", "docs/benchmarks/export-100.json",
        "docs/benchmarks/export-1000.json",
        "assets/licenses/gpl-3.0.txt", "assets/licenses/lgpl-3.0.txt",
        "docs/guide.md", "docs/update-manifest.example.json", "docs/screenshots/print-1.3.png",
        "docs/screenshots/studio-1.4.png", "docs/screenshots/overlap-1.4.png",
        "docs/screenshots/harbor-1.png", "docs/screenshots/harbor-2.png", "docs/screenshots/harbor-3.png",
    }
    for pattern in ("src/**/*.py", "src/**/*.svg", "src/**/*.ttf", "src/**/OFL.txt", "src/**/LICENSE", "tests/test_*.py", "assets/icons/icon_*.png",
                    "docs/releases/v*.md"):
        names.update(p.relative_to(root).as_posix() for p in root.glob(pattern))
    for name in names:
        path = root / name
        if not path.is_file() or path.resolve() != root.resolve() / name:
            raise ValueError(f"Missing or redirected release input: {name}")
    return sorted(names)


def create_snapshot(root: Path, snapshot: Path) -> None:
    inputs = source_inputs(root)
    with ZipFile(snapshot, "x", compression=ZIP_DEFLATED) as archive:
        for name in inputs:
            archive.write(root / name, name)


def check_snapshot(root: Path, snapshot: Path) -> None:
    with ZipFile(snapshot) as archive:
        if sorted(archive.namelist()) != source_inputs(root):
            raise ValueError("Source file list changed after the snapshot.")
        for name in archive.namelist():
            if archive.read(name) != (root / name).read_bytes():
                raise ValueError(f"Build input changed after the snapshot: {name}")


def sha256(path: Path) -> str:
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def verify_upstream(folder: Path) -> None:
    for name, expected in UPSTREAM.items():
        if sha256(folder / name) != expected:
            raise ValueError(f"Wrong upstream source SHA-256: {name}")


def verify_binary_version(path: Path) -> None:
    """Check the numeric PE fields so trailing spaces in Inno's strings are harmless."""
    import win32api

    info = win32api.GetFileVersionInfo(str(path.resolve()), "\\")
    expected = version_parts(APP_VERSION)
    for field in ("FileVersion", "ProductVersion"):
        high, low = info[field + "MS"], info[field + "LS"]
        actual = (high >> 16, high & 0xFFFF, low >> 16, low & 0xFFFF)
        if actual != expected:
            raise ValueError(f"Wrong {field} for {path.name}. Expected {APP_VERSION}, got {actual}.")


def assemble(snapshot: Path, upstream: Path, target: Path) -> None:
    """Run inside the checkout that produced dist/ and release/ after validating its binaries."""
    if target.exists():
        raise FileExistsError(f"Choose a new release folder: {target}")
    check_snapshot(ROOT, snapshot)
    verify_upstream(upstream)
    licenses = ROOT / "build/qt/licenses"
    if not (licenses / "manifest.json").is_file():
        raise ValueError("Collect third-party notices before packaging.")
    target.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=target.parent) as temp:
        bundle = Path(temp) / "package"
        bundle.mkdir()
        for src in (ROOT / "dist/ArtboardCutter.exe", ROOT / f"release/{PREFIX}-Setup.exe"):
            shutil.copyfile(src, bundle / src.name)
            verify_binary_version(bundle / src.name)
        with ZipFile(bundle / f"{PREFIX}-Licenses.zip", "w", compression=ZIP_DEFLATED) as archive:
            for name in NOTICES:
                archive.write(ROOT / name, name)
            for file in sorted(licenses.rglob("*")):
                if file.is_file():
                    archive.write(file, file.relative_to(licenses.parent))
        with ZipFile(bundle / f"{PREFIX}-Source.zip", "w") as archive:
            archive.write(snapshot, f"{PREFIX}-Application-Source.zip")
            for name in UPSTREAM:
                archive.write(upstream / name, name)
            archive.writestr("README-SOURCE.md", (
                f"# Artboard Cutter {APP_VERSION}\n\n"
                f"Extract {PREFIX}-Application-Source.zip and follow README.md to build on Windows x64. "
                "The application archive contains the complete build inputs, pinned dependencies, tests "
                "and installer script. The two unmodified upstream source archives are supplied separately. "
                "Their source URLs and hashes are in docs/releasing.md.\n"
            ))
        for file in bundle.glob("*.zip"):
            with ZipFile(file) as archive:
                if bad := archive.testzip():
                    raise ValueError(f"Corrupt archive member: {bad}")
        checks = "".join(f"{sha256(p).upper()}  {p.name}\n" for p in sorted(bundle.iterdir()))
        (bundle / "SHA256SUMS.txt").write_text(checks, encoding="ascii")
        bundle.rename(target)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", type=Path, help="Application source ZIP file")
    parser.add_argument("--assemble", type=Path, help="Assemble a new distribution folder using that source ZIP")
    parser.add_argument("--upstream", type=Path, default=ROOT / "release/source-downloads")
    args = parser.parse_args()
    if args.assemble:
        assemble(args.snapshot, args.upstream, args.assemble)
    else:
        create_snapshot(ROOT, args.snapshot)
        check_snapshot(ROOT, args.snapshot)


if __name__ == "__main__":
    main()
