"""Pure Python Excel dependencies. Imported on the first upload only."""
from importlib.metadata import distribution
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo


def bundle(engine):
    with ZipFile(engine / "spreadsheets.zip", "w") as archive:
        for package in ("openpyxl", "et_xmlfile"):
            dist = distribution(package)
            if not dist.files:
                raise ValueError(f"{package} 缺少已安装文件清单")
            for file in sorted(dist.files):
                name = file.as_posix()
                if file.is_absolute() or ".." in file.parts:
                    continue
                if not ((file.parts[0] == package and file.suffix == ".py") or
                        (".dist-info" in file.parts[0] and file.name.upper().startswith("LICEN"))):
                    continue
                archive.writestr(ZipInfo(name), file.locate().read_bytes(), compress_type=ZIP_DEFLATED)
            if package + "/__init__.py" not in archive.namelist():
                raise ValueError(f"{package} 的 Python 源码缺失")
