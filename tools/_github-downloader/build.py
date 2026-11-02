# -*- coding: utf-8 -*-
"""GitHub 下载器 · 本地 PyInstaller 打包脚本"""

import subprocess
import sys
from pathlib import Path

def main():
    src = Path("src/core.py")
    version = next(l for l in src.read_text().splitlines() if l.startswith('VERSION = ')).split('"')[1]
    
    # 生成 VERSION.txt
    VersionTxt = Path("src/VERSION.txt")
    VersionTxt.write_text(version)
    
    spec_content = f"""
# -*- mode: python ; coding: utf-8 -*-
block_cipher = None

a = Analysis(
    ['src/main.py'],
    pathex=[],
    binaries=[],
    datas=[('src/VERSION.txt', 'src')],
    hiddenimports=['tkinter'],
    hookspath=[],
    hooksconfig={{}},
    runtime_tmpdir=None,
    runtime_bin_dir=None,
    strip=False,
    upx=True,
    upx_exclude=[],
    name='GithubDownloader',
    debug=False,
    bootloader_ignore_signals=False,
    target_dir=None,
    bundle_resources=[],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=None,
    noarchive=False,
)

pyz = PYZ(a.pure, a.zipped_data, cipher=None)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name='GithubDownloader',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_dir='',
    console=True,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    icons=None,
    manifest=None,
    versions=None,
    icon=None,
)
"""
    
    dist = Path("dist")
    dist.mkdir(exist_ok=True)
    
    spec_path = dist / "GithubDownloader.spec"
    spec_path.write_text(spec_content)
    
    print(f"构建 GithubDownloader v{version}")
    subprocess.run([sys.executable, "-m", "PyInstaller", str(spec_path)], check=True)


if __name__ == "__main__":
    main()
