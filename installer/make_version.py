"""Ghi số phiên bản (từ tag git hoặc tham số) vào core/version.py và version_info.txt cho exe."""
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
vfile = ROOT / "core" / "version.py"

ver = (sys.argv[1] if len(sys.argv) > 1 else "").lstrip("vV")
if ver:
    s = vfile.read_text(encoding="utf-8")
    s = re.sub(r'__version__ = "[^"]*"', f'__version__ = "{ver}"', s)
    vfile.write_text(s, encoding="utf-8")
else:
    ver = re.search(r'__version__ = "([^"]+)"', vfile.read_text(encoding="utf-8")).group(1)

nums = [int(n) for n in re.findall(r"\d+", ver)[:3]] + [0] * 4
t = tuple(nums[:4])
(ROOT / "installer" / "version_info.txt").write_text(f"""VSVersionInfo(
  ffi=FixedFileInfo(filevers={t}, prodvers={t}, mask=0x3f, flags=0x0, OS=0x40004, fileType=0x1, subtype=0x0, date=(0, 0)),
  kids=[
    StringFileInfo([StringTable('040904B0', [
      StringStruct('CompanyName', 'FDown'),
      StringStruct('FileDescription', 'FDown - Tai video Facebook, TikTok, YouTube'),
      StringStruct('FileVersion', '{ver}'),
      StringStruct('InternalName', 'FDown'),
      StringStruct('OriginalFilename', 'FDown.exe'),
      StringStruct('ProductName', 'FDown'),
      StringStruct('ProductVersion', '{ver}')])]),
    VarFileInfo([VarStruct('Translation', [1033, 1200])])
  ]
)
""", encoding="utf-8")
print(ver)
