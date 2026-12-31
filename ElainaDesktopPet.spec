# -*- mode: python ; coding: utf-8 -*-
import sys
from importlib.metadata import distribution
from pathlib import Path

project = Path(SPECPATH)
sys.path.insert(0, str(project))
from src.resources import runtime_paths
from src.artwork import is_artwork
from tools.build_artwork import build as build_artwork

icon_file = project / 'assets/icons/elaina-shortcut.ico'
# Only runtime content. Never ship backup sprites, development logs or local profiles.
paths = runtime_paths(project)
archive = build_artwork(project, paths)
files = [(str(project/rel), str(rel.parent)) for rel in paths if not is_artwork(rel)]
files.append((str(archive), "."))
files.append((str(project / 'build/voice/ElainaVoice.exe'), '.'))
for name in ('index.js', 'events.js', 'package.json', 'cordis.patch.yml', 'README.md', 'LICENSE'):
    files.append((str(project / 'plugins/dsh-elaina-pet' / name), 'plugins/dsh-elaina-pet'))
files.extend([(str(project / 'licenses'), 'licenses'),
              (str(Path(sys.base_prefix)/'LICENSE.txt'), 'licenses/Python'),
              (str(distribution('pyinstaller').locate_file(next(f for f in distribution('pyinstaller').files
                   if str(f).endswith('licenses/COPYING.txt')))), 'licenses/PyInstaller')])

a = Analysis(
    ['main.py'], pathex=[str(project), str(archive.parent)], binaries=[], datas=files,
    hiddenimports=['elaina_release_index', 'PySide6.QtTextToSpeech', 'PySide6.QtSvg', 'PySide6.QtNetwork'],
    hookspath=[], hooksconfig={}, runtime_hooks=[],
    excludes=['PySide6.QtWebEngineCore', 'PySide6.QtWebEngineWidgets', 'numpy', 'PIL', 'pytest', 'tkinter'],
    noarchive=False,
)
# QWidget raster rendering, PNG/ICO/SVG, SAPI and Schannel only. Omit unrelated
# media codecs, Qt Quick virtual keyboard, PDF renderer and OpenGL software stack.
unused = ("qt6qml", "qt6quick", "qt6virtualkeyboard", "qt6pdf", "qt6opengl", "opengl32sw",
          "avcodec-", "avformat-", "avutil-", "swscale-", "swresample-", "ffmpegmedia",
          "qtvirtualkeyboard", "qpdf.", "qtexttospeech_mock", "qtexttospeech_winrt")
a.binaries = [entry for entry in a.binaries if not Path(entry[0]).name.lower().startswith(unused)]
a.datas = [entry for entry in a.datas if not entry[0].endswith(".qm") or entry[0].endswith("_zh_CN.qm")]
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name='ElainaDesktopPetSource',
          icon=str(icon_file), version=str(project/'tools/version.txt'),
          debug=False, bootloader_ignore_signals=False, strip=False, upx=False, console=False)
coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name='ElainaDesktopPetSource')
