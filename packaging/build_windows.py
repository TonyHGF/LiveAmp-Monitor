"""Create a Windows portable ZIP from the source tree and locked wheels."""

import argparse
import hashlib
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parents[1]
NAME = "LiveAmp-Monitor"
ARCHIVE = NAME + "-Windows-x64.zip"


def compile_launcher(folder, tag):
    """Build an x64 Windows GUI launcher using the .NET Framework compiler."""
    csc = (
        Path(os.environ["SystemRoot"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
    )
    if not csc.exists():
        raise FileNotFoundError(csc)
    metadata = folder.parent / "Version.cs"
    metadata.write_text(
        f'[assembly: System.Reflection.AssemblyVersion("{tag[1:]}.0")]\n',
        encoding="ascii",
    )
    exe = folder / (NAME + ".exe")
    subprocess.run(
        [
            csc,
            "/nologo",
            "/target:winexe",
            "/platform:x64",
            "/optimize+",
            "/r:System.Windows.Forms.dll",
            "/win32icon:" + str(ROOT / "monitor.ico"),
            "/out:" + str(exe),
            ROOT / "packaging/Launcher.cs",
            metadata,
        ],
        check=True,
    )
    return exe


def write_app(folder, tag):
    """Pack the monitor sources and two default settings files, no user state."""
    app = folder / "app"
    app.mkdir()
    for item in (
        "main.py",
        "monitor.ico",
        "configs/session.yaml",
        "configs/markers.yaml",
    ):
        path = app / item
        path.parent.mkdir(exist_ok=True)
        shutil.copyfile(ROOT / item, path)
    for src in (ROOT / "src").rglob("*.py"):
        dest = app / src.relative_to(ROOT)
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, dest)
    instructions = (ROOT / "packaging/Start Here.txt").read_text(encoding="utf-8")
    (folder / "Start Here.txt").write_text(
        instructions.replace("{version}", tag), encoding="utf-8-sig", newline="\r\n"
    )


def build(tag, output, cache):
    """Assemble and test a clean build before archiving it."""
    output.mkdir(parents=True, exist_ok=True)
    bundle = output / ARCHIVE
    with tempfile.TemporaryDirectory(prefix="pkg-", dir=output) as work:
        folder = Path(work) / NAME
        folder.mkdir()
        runtime = folder / "runtime"
        setup = [sys.executable, ROOT / "packaging/build_runtime.py", runtime]
        if cache:
            setup += ["--cache", cache.resolve()]
        subprocess.run(setup, check=True)
        write_app(folder, tag)
        exe = compile_launcher(folder, tag)
        subprocess.run([exe, "--self-test"], check=True, timeout=60)
        with zipfile.ZipFile(bundle, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
            for file in sorted(folder.rglob("*")):
                if file.is_file():
                    z.write(file, file.relative_to(work).as_posix())
    with bundle.open("rb") as file:
        digest = hashlib.file_digest(file, "sha256").hexdigest()
    checksum = f"{digest}  {ARCHIVE}\n"
    (output / "SHA256SUMS.txt").write_text(checksum, encoding="ascii")
    print(checksum)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("tag", help="Release version, e.g. v1.0.0")
    parser.add_argument("--out", type=Path, default=ROOT / "dist")
    parser.add_argument("--cache", type=Path)
    args = parser.parse_args()
    if sys.platform != "win32" or not re.fullmatch(r"v\d+\.\d+\.\d+", args.tag):
        parser.error("Use Windows x64 and a version tag in the form v1.2.3.")
    build(args.tag, args.out.resolve(), args.cache)
