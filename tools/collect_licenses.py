"""Collect unmodified dependency notices for Windows release packaging."""
from __future__ import annotations

import json
import shutil
import sys
from importlib import metadata
from pathlib import Path

DISTRIBUTIONS = (
    'PyMuPDF', 'Pillow', 'PySide6-Essentials', 'shiboken6', 'pywin32', 'numpy',
    'tifffile', 'imagecodecs', 'pyinstaller',
)


def is_license_file(path: Path) -> bool:
    name = path.name.lower()
    return ('licenses' in (part.lower() for part in path.parts)
            or name in {'license', 'copying', 'notice', 'license.terms'}
            or name.startswith(('license.', 'license-', 'copying.', 'notice.')))


def collect_licenses(target: Path) -> dict:
    target.mkdir(parents=True, exist_ok=True)
    manifest = {'python': sys.version.split()[0], 'distributions': {}}
    copies = {}
    for name in DISTRIBUTIONS:
        distribution = metadata.distribution(name)
        files = [p for p in (metadata.files(name) or []) if is_license_file(Path(p))]
        if not files:
            raise RuntimeError(f'No license files found for {name}')
        copied = []
        for file in files:
            relative = Path(file)
            if relative.is_absolute() or '..' in relative.parts:
                raise RuntimeError(f'Unsafe license path for {name}: {file}')
            source = Path(distribution.locate_file(file))
            destination = Path(name) / relative
            copies[destination] = source
            copied.append(destination.as_posix())
        manifest['distributions'][name] = {
            'version': distribution.version, 'files': sorted(copied),
        }

    # CPython's combined license includes notices for its bundled libraries.
    runtime = Path(sys.base_prefix)
    # The wheels do not always include the open-source license texts.
    root = Path(__file__).resolve().parents[1]
    qt = root / 'assets' / 'licenses'
    look = root / 'src' / 'artboard_cutter_desk' / 'look'
    runtime_files = {
        Path('Python/LICENSE.txt'): runtime / 'LICENSE.txt',
        Path('Qt/gpl-3.0.txt'): qt / 'gpl-3.0.txt',
        Path('Qt/lgpl-3.0.txt'): qt / 'lgpl-3.0.txt',
        Path('Barlow/OFL.txt'): look / 'fonts' / 'OFL.txt',
        Path('Phosphor Icons/LICENSE'): look / 'icons' / 'LICENSE',
    }
    copies.update(runtime_files)
    manifest['runtime_files'] = sorted(path.as_posix() for path in runtime_files)

    # The installer and executable both package this directory recursively.
    # Reject untracked material before overwriting existing notices.
    expected = {*copies, Path('manifest.json')}
    for path in (target, *target.rglob('*')):
        if path.is_symlink() or path.is_junction():
            raise RuntimeError(f'Unexpected link in license directory: {path}')
        if not path.is_dir() and path.relative_to(target) not in expected:
            raise RuntimeError(f'Unexpected file in license directory: {path}. Use a clean build directory.')
    for source in copies.values():
        if not source.is_file():
            raise RuntimeError(f'Required runtime license file is missing: {source}')
    for relative, source in copies.items():
        destination = target / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, destination)
    (target / 'manifest.json').write_text(json.dumps(manifest, indent=2) + '\n', encoding='utf-8')
    return manifest


if __name__ == '__main__':
    root = Path(__file__).resolve().parents[1]
    result = collect_licenses(root / 'build' / 'qt' / 'licenses')
    print(f"Collected notices for {len(result['distributions'])} distributions and Python/Qt")
