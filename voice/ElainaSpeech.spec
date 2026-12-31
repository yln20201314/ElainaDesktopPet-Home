# Separate process so changing the voice never alters the desktop runtime.
from pathlib import Path
from PyInstaller.utils.hooks import collect_dynamic_libs
from PyInstaller.utils.win32.winmanifest import create_application_manifest

# audio.cpp constructs a full path before passing it to GGML's UTF-8 file API.
manifest = create_application_manifest().replace(
    b'</windowsSettings>',
    b'<activeCodePage xmlns="http://schemas.microsoft.com/SMI/2019/WindowsSettings">UTF-8</activeCodePage></windowsSettings>',
)
assert b'activeCodePage' in manifest

root = Path(SPECPATH)
a = Analysis(
    [str(root / 'worker.py')],
    pathex=[str(root)], binaries=collect_dynamic_libs('ctranslate2'),
    hiddenimports=['sentencepiece', 'ctranslate2._ext'],
    excludes=['PySide6', 'torch', 'tensorflow', 'pandas', 'matplotlib', 'pytest', 'PIL',
              'onnxruntime', 'tkinter', 'scipy', 'transformers', 'ctranslate2.converters',
              'ctranslate2.specs', 'sklearn', 'IPython'],
)
# Translation runs on CPU. Vulkan speech synthesis has no CUDA dependency.
a.binaries = [entry for entry in a.binaries if not Path(entry[0]).name.lower().startswith('cudnn')]
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name='ElainaSpeech',
          debug=False, bootloader_ignore_signals=False, strip=False, upx=False, console=True, manifest=manifest.decode('utf8'))
coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name='voice-ja')
