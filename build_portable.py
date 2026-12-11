"""Build the Windows x64 portable release with CPython 3.12 and Tk installed."""
import argparse
import hashlib
import importlib.metadata
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parent
FILES = ("converter.py", "window.py", "archive_io.py", "install.py", "silhouette.py",
         "rules.s115", "使用说明.txt", "Launcher.cs")
TOOLS = {
    "retoc.exe": ("trumank/retoc", "v0.1.5", "retoc_cli-x86_64-pc-windows-msvc.zip"),
    "retoc-rivals-cli.exe": ("natimerry/repak-rivals", "v3.11.1", "retoc-rivals-cli-x86_64-pc-windows-msvc.zip"),
}
PACKAGE_TREES = {"numpy": ("numpy", "numpy.libs"), "scipy": ("scipy", "scipy.libs"), "pillow": ("PIL",)}


def copy(source, target):
    target.parent.mkdir(exist_ok=True, parents=True)
    shutil.copy2(source, target)


def sha256(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def include_helpers(app, stage):
    expected = json.loads((ROOT/"tools"/"checksums.json").read_text("utf-8"))
    copy(ROOT/"tools"/"checksums.json", app/"tools"/"checksums.json")
    for name, (repo, tag, archive) in TOOLS.items():
        source = ROOT/"tools"/name
        target = app/"tools"/name
        if source.is_file():
            copy(source, target)
        else:
            url = f"https://github.com/{repo}/releases/download/{tag}/{archive}"
            download = stage/archive
            curl = Path(os.environ["WINDIR"])/"System32"/"curl.exe"
            subprocess.run([str(curl), "--fail", "--location", "--silent", "--show-error",
                            "--proto", "=https", "--proto-redir", "=https", "--retry", "2",
                            "--connect-timeout", "15", "--max-time", "120",
                            "--output", str(download), url], check=True)
            with zipfile.ZipFile(download) as package:
                matches = [p for p in package.namelist() if Path(p).name.lower() == name]
                if len(matches) != 1:
                    raise ValueError(f"Unexpected archive contents for {name}")
                with package.open(matches[0]) as item, target.open("wb") as out:
                    shutil.copyfileobj(item, out)
        if sha256(target) != expected[name]:
            raise ValueError(f"Checksum mismatch for {name}")


def include_runtime(app):
    runtime = app/"runtime"
    source = Path(sys.base_prefix)
    if not (source/"tcl").is_dir() or not (source/"DLLs"/"_tkinter.pyd").is_file():
        raise RuntimeError("CPython's Tcl/Tk component is required.")
    for f in source.iterdir():
        if f.suffix.lower() in (".exe", ".dll"):
            copy(f, runtime/f.name)
    copy(source/"LICENSE.txt", app/"licenses"/"Python.txt")
    shutil.copytree(source/"DLLs", runtime/"DLLs")
    shutil.copytree(source/"tcl", runtime/"tcl")
    skip = {"site-packages", "__pycache__", "test", "tests", "idlelib", "turtledemo", "ensurepip", "venv"}
    with zipfile.ZipFile(runtime/"python312.zip", "w", zipfile.ZIP_DEFLATED) as z:
        for path in sorted((source/"Lib").rglob("*")):
            relative = path.relative_to(source/"Lib")
            if path.is_file() and not skip.intersection(relative.parts):
                z.write(path, relative.as_posix())
    for package, trees in PACKAGE_TREES.items():
        dist = importlib.metadata.distribution(package)
        directory = Path(dist.locate_file(""))
        if f"{package}=={dist.version}" not in (ROOT/"requirements.txt").read_text().splitlines():
            raise ValueError(f"Install the pinned version of {package} from requirements.txt")
        for tree in trees:
            shutil.copytree(directory/tree, runtime/"packages"/tree,
                            ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "tests", "*.pdb"))
        record = next(i for i in dist.files if i.name == "METADATA" and ".dist-info" in i.parent.name)
        shutil.copytree(directory/record.parent, runtime/"packages"/record.parent.name)
    (runtime/"python312._pth").write_text("python312.zip\nDLLs\npackages\n.\n..\n", encoding="ascii")


def build(output):
    if sys.platform != "win32" or sys.version_info[:2] != (3, 12) or platform.machine().lower() not in ("amd64", "x86_64"):
        raise RuntimeError("Use 64-bit CPython 3.12 on Windows.")
    output.mkdir(parents=True, exist_ok=True)
    release = output/"RivalsModConverter-S11.5-v1.0.0-win64.zip"
    with tempfile.TemporaryDirectory(dir=output) as tmp:
        stage = Path(tmp)
        app = stage/"RivalsModConverter-1.0"
        app.mkdir()
        for name in FILES:
            copy(ROOT/name, app/name)
        shutil.copytree(ROOT/"licenses", app/"licenses")
        include_helpers(app, stage)
        include_runtime(app)
        compiler = Path(os.environ["WINDIR"])/"Microsoft.NET"/"Framework64"/"v4.0.30319"/"csc.exe"
        subprocess.run([str(compiler), "/nologo", "/target:winexe", "/r:System.Windows.Forms.dll",
                        "/out:"+str(app/"一键转换.exe"), str(app/"Launcher.cs")], check=True)
        subprocess.run([str(app/"runtime"/"python.exe"), "-B", "-c",
                        "import tkinter, converter, silhouette; tkinter.Tcl()"], cwd=app, check=True)
        archive = stage/release.name
        with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
            for f in sorted(app.rglob("*")):
                if f.is_file() and "__pycache__" not in f.parts:
                    z.write(f, f.relative_to(stage).as_posix())
        with zipfile.ZipFile(archive) as z:
            if z.testzip() is not None:
                raise ValueError("Release ZIP failed verification")
        os.replace(archive, release)
    print(f"{sha256(release)}  {release.name}")
    return release


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT/"dist")
    build(parser.parse_args().output.resolve())
