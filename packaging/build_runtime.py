"""Assemble an isolated Windows x64 interpreter from hash-locked upstream releases."""

import argparse
import hashlib
import json
import posixpath
import shutil
import subprocess
import sys
import urllib.request
from pathlib import Path, PurePosixPath
from zipfile import ZipFile

HERE = Path(__file__).resolve().parent
QT_MODULES = {
    "Core", "Gui", "Widgets", "Test", "PrintSupport", "Svg", "Network", "Xml",
    "OpenGL", "OpenGLWidgets",
}
QT_FILES = {f"Qt6{name}.dll" for name in QT_MODULES} | {f"Qt{name}.pyd" for name in QT_MODULES}
QT_PLUGINS = {
    "plugins/platforms/qwindows.dll",
    "plugins/platforms/qoffscreen.dll",
    "plugins/styles/qmodernwindowsstyle.dll",
    "plugins/iconengines/qsvgicon.dll",
    "plugins/imageformats/qsvg.dll",
    "plugins/imageformats/qico.dll",
    "plugins/imageformats/qjpeg.dll",
}


def fetch(item, cache):
    """Check the entire file before extraction, including on offline builds."""
    path = cache / item["file"]
    if not path.exists():
        print("Downloading", path.name, flush=True)
        temp = path.with_suffix(path.suffix + ".part")
        with urllib.request.urlopen(item["url"], timeout=120) as response, temp.open("wb") as file:
            shutil.copyfileobj(response, file)
        temp.replace(path)
    with path.open("rb") as file:
        digest = hashlib.file_digest(file, "sha256").hexdigest()
    if digest != item["sha256"]:
        raise ValueError(f"SHA-256 mismatch. Discard {path} and retry.")
    return path


def keep_file(filename):
    """Keep only desktop widgets and their providers, omitting SDK tools and tests."""
    path = PurePosixPath(filename)
    if ".dist-info" in path.parts[0]:
        return path.name not in {"RECORD", "entry_points.txt"}
    if {"tests", "examples", "__pycache__"} & set(path.parts):
        return False
    if path.suffix in {
        ".pyc", ".lib", ".pyi", ".exe", ".whl", ".h", ".pxd", ".cmake", ".pc", ".a",
    }:
        return False
    if path.parts[0] == "PySide6":
        relative = str(path.relative_to("PySide6"))
        return (
            relative in QT_FILES
            or relative in QT_PLUGINS
            or relative == "pyside6.abi3.dll"
            or path.suffix == ".py" and len(path.parts) == 2
        )
    return True


def install_wheel(archive, runtime):
    """Extract these pinned, flat wheels without executing their code."""
    site = runtime / "Lib" / "site-packages"
    with ZipFile(archive) as wheel:
        for member in wheel.infolist():
            if member.is_dir() or not keep_file(member.filename):
                continue
            if ".data/" in member.filename:
                raise ValueError(f"This wheel needs an installer: {archive.name}")
            path = Path(wheel.extract(member, site))
            # The LSL binary can load before Qt. Make the redistributable C++
            # runtime available beside the interpreter even in that case.
            if path.parent.name == "shiboken6" and path.name.startswith(("msvcp", "concrt")):
                shutil.copyfile(path, runtime / path.name)


def qt_notices(archive, notices):
    """Collect upstream legal notices and attribution documents from the source ZIP."""
    output = notices / archive.name.split("-")[0]
    output.mkdir()
    with ZipFile(archive) as source:
        attributions = []
        for member in source.namelist():
            path = PurePosixPath(member)
            if path.parent.name == "LICENSES" and path.suffix == ".txt":
                (output / path.name).write_bytes(source.read(member))
            if path.name != "qt_attribution.json" or "examples" in path.parts:
                continue
            entries = json.loads(source.read(member), strict=False)
            for entry in entries if isinstance(entries, list) else [entries]:
                attributions.append(json.dumps(entry, ensure_ascii=False, indent=2))
                files = entry.get("LicenseFiles", entry.get("LicenseFile", []))
                for filename in files if isinstance(files, list) else [files]:
                    key = posixpath.normpath(str(path.parent / filename))
                    attributions.append(source.read(key).decode("utf8").replace("\r\n", "\n"))
    if attributions:
        (output / "Attributions.txt").write_text("\n".join(attributions) + "\n", encoding="utf8")


def build(runtime, cache):
    cache.mkdir(exist_ok=True, parents=True)
    lock = json.loads((HERE / "windows.lock.json").read_text(encoding="utf8"))
    files = [fetch(item, cache) for item in lock]
    runtime.mkdir(parents=True, exist_ok=False)
    notices = runtime / "notices"
    notices.mkdir()
    for archive in files:
        if archive.name.startswith("python-"):
            with ZipFile(archive) as python:
                python.extractall(runtime)
        elif archive.suffix == ".whl":
            install_wheel(archive, runtime)
        elif archive.suffix == ".txt":
            shutil.copyfile(archive, notices / archive.name)
        else:
            qt_notices(archive, notices)
    # Isolate imports from global installs, the user site and the working directory.
    (runtime / "python314._pth").write_text("python314.zip\n.\nLib/site-packages\n", encoding="ascii")
    shutil.copyfile(HERE / "THIRD_PARTY.md", runtime / "THIRD_PARTY.md")
    subprocess.run([runtime / "python.exe", "-I", "-B", HERE / "check_runtime.py"], check=True)


if __name__ == "__main__":
    if sys.platform != "win32":
        raise SystemExit("Run the Windows x64 build on Windows.")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("runtime", type=Path, help="New runtime directory")
    parser.add_argument("--cache", type=Path, default=Path.home() / ".cache" / "liveamp-monitor")
    args = parser.parse_args()
    build(args.runtime.resolve(), args.cache.resolve())
