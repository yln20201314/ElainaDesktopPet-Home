from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
import struct, json, re

from PySide6.QtGui import QImage
try:
    from .image_utils import alpha_bounds
except ImportError:  # Support running this file directly as a script.
    from image_utils import alpha_bounds

ASSET_ROOT = ROOT / 'assets' / 'elaina'
CONFIG_ROOT = ROOT / 'config'
INITIAL_NAME = 'OpJdKkSK6sGeMRWhGHUysa.png'
INITIAL_CANDIDATES = [ASSET_ROOT / INITIAL_NAME, ASSET_ROOT / (INITIAL_NAME + '.png')]

def _png_info(path: Path):
    raw = path.read_bytes()
    info = {'readable': False, 'width': None, 'height': None, 'bit_depth': None, 'color_type': None, 'has_alpha': False, 'interlaced': None, 'alpha_bbox': None}
    if raw[:8] != b'\x89PNG\r\n\x1a\n':
        return info
    try:
        if raw[12:16] != b'IHDR' or struct.unpack('>I', raw[8:12])[0] != 13:
            return info
        width, height, depth, color_type, compression, filt, interlace = struct.unpack('>IIBBBBB', raw[16:29])
        image = QImage.fromData(raw, 'PNG')
        if image.isNull():
            return info
        info.update(width=width, height=height, bit_depth=depth, color_type=color_type,
                    has_alpha=image.hasAlphaChannel(), interlaced=bool(interlace), readable=True)
        bounds = alpha_bounds(image) if info['has_alpha'] else None
        if bounds is not None:
            left, top, right, bottom = bounds
            info['alpha_bbox'] = {'left': left, 'top': top, 'right': right, 'bottom': bottom,
                                  'width': right - left + 1, 'height': bottom - top + 1}
        return info
    except (struct.error, ValueError, IndexError):
        return info

def _frame_number(path: Path):
    match = re.fullmatch(r'(\d+)\.png', path.name, flags=re.I)
    return int(match.group(1)) if match else None

def scan_assets():
    report = {
        'generated_by': 'ElainaDesktopPetSource asset scanner',
        'asset_root': 'assets/elaina',
        'initial_image': None,
        'directories': {},
        'ignored_directories': [],
        'warnings': [],
    }
    for directory in sorted(ASSET_ROOT.iterdir()):
        if not directory.is_dir():
            continue
        frames = []
        if directory.name == "walk" and any(child.is_dir() for child in directory.iterdir()):
            # Nested walk assets are described in config/walk.json. Preserve a
            # useful report entry by scanning all descendant PNGs here.
            candidates = directory.rglob("*.png")
        else:
            candidates = directory.glob('*.png')
        for path in candidates:
            info = _png_info(path)
            frames.append({'file': str(path.relative_to(directory)).replace('\\', '/'), 'number': _frame_number(path), **info, 'bytes': path.stat().st_size})
        frames.sort(key=lambda item: (item['number'] is None, item['number'] if item['number'] is not None else item['file']))
        numbers = [frame['number'] for frame in frames if frame['number'] is not None]
        missing = []
        if numbers:
            missing = [i for i in range(min(numbers), max(numbers) + 1) if i not in numbers]
        dimensions = sorted({(f['width'], f['height']) for f in frames if f['readable']})
        invalid = [f['file'] for f in frames if not f['readable'] or not f['has_alpha']]
        report['directories'][directory.name] = {
            'frames': len(frames),
            'files': [f['file'] for f in frames],
            'frame_numbers': numbers,
            'missing_numbers': missing,
            'dimensions': [{'width': w, 'height': h} for w, h in dimensions],
            'valid': bool(frames) and not invalid and not missing and len(dimensions) <= 1,
            'anchor_reference': {'x': 0.5, 'y': 1.0},
            'issues': {
                'invalid_or_missing_alpha': invalid,
                'dimension_mismatch': len(dimensions) > 1,
                'missing_numbers': missing,
            },
            'frames_detail': frames,
        }
    for candidate in INITIAL_CANDIDATES:
        if candidate.exists():
            report['initial_image'] = {'requested': 'assets/elaina/OpJdKkSK6sGeMRWhGHUysa.png', 'actual_file': str(candidate.relative_to(ROOT)).replace('\\', '/'), 'exists': True, **_png_info(candidate)}
            if candidate.name != INITIAL_NAME:
                report['warnings'].append('Initial image exists as OpJdKkSK6sGeMRWhGHUysa.png.png; source asset was not modified.')
            break
    if not report['initial_image']:
        report['warnings'].append('Initial image was not found under the expected name or the observed double-extension filename.')
    for name in ('magic', 'fly'):
        if name in report['directories']:
            report['ignored_directories'].append(name)
            del report['directories'][name]
    return report

def write_report(path=CONFIG_ROOT / 'asset_report.json'):
    report = scan_assets()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    return report

if __name__ == '__main__':
    print(json.dumps(write_report(), ensure_ascii=False, indent=2))
