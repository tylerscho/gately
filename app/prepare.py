"""Workshop only: fill the app's bundle with its own Python and gately's committed code.

    python3 -I -B app/prepare.py --target aarch64-apple-darwin [--sign "Developer ID Application: NAME (TEAMID)"]

It fills app/src-tauri/resources/python/ and app/src-tauri/resources/gately/ from scratch. The Python is a pinned
python-build-standalone download, checked by sha256 before anything is unpacked. Standard library only.
"""
import argparse
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unicodedata
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
CACHE = HERE / ".cache"
RESOURCES = HERE / "src-tauri" / "resources"
MAGIC = {bytes.fromhex(h) for h in ("feedface", "feedfacf", "cefaedfe", "cffaedfe", "cafebabe")}
PRUNE = ("test", "idlelib", "ensurepip", "turtledemo")


def fetch(pin, cache):
    """Download pin["url"] into cache once. A file with the wrong sha256 is deleted and refused."""
    cache = Path(cache)
    cache.mkdir(parents=True, exist_ok=True)
    target = cache / pin["url"].rsplit("/", 1)[-1]
    if not target.is_file():
        part = target.with_name(target.name + ".part")
        with urllib.request.urlopen(pin["url"], timeout=120) as response, open(part, "wb") as out:
            shutil.copyfileobj(response, out)
        part.replace(target)
    found = hashlib.sha256(target.read_bytes()).hexdigest()
    if found != pin["sha256"]:
        target.unlink()
        raise SystemExit(f"sha256 of {target.name} is wrong: expected {pin['sha256']}, got {found}")
    return target


def _parts(name):
    return [p for p in name.split("/") if p not in ("", ".")]


def _fold(part):
    """APFS folds case and Unicode form, so two names that fold the same are the same file."""
    return unicodedata.normalize("NFD", part).casefold()


def _refuse(message):
    raise SystemExit("refused: " + message)


def _extract_tar(tar, dest):
    """Check every member first, by name only, then write. Nothing is trusted that an earlier member could change.
    A symlink may only point to a plain name beside itself, so no chain of links can leave the folder it starts in."""
    members = tar.getmembers()
    names = {}
    for m in members:
        if m.name.startswith("/") or "\\" in m.name or re.match(r"^[A-Za-z]:", m.name):
            _refuse(f"the archive has an absolute name or a backslash: {m.name}")
        parts = _parts(m.name)
        if ".." in parts:
            _refuse(f"the archive has '..' in a name: {m.name}")
        if m.islnk():
            _refuse(f"the archive has a hard link: {m.name}")
        if not (m.isfile() or m.isdir() or m.issym()):
            _refuse(f"{m.name} is a special file")
        key = tuple(_fold(p) for p in parts)
        if key in names and not (m.isdir() and names[key].isdir()):
            _refuse(f"the archive names {m.name} twice")
        names[key] = m
        if m.issym() and (m.linkname in ("", ".", "..") or "/" in m.linkname or "\\" in m.linkname
                          or re.match(r"^[A-Za-z]:", m.linkname)):
            _refuse(f"{m.name} must point to a plain name beside it: {m.linkname}")
    links = {k for k, m in names.items() if m.issym()}
    for key, m in names.items():
        if any(key[:i] in links for i in range(1, len(key))):
            _refuse(f"{m.name} sits below a symlink")
    dest = Path(dest).resolve()
    dest.mkdir(parents=True, exist_ok=True)
    # "data" also refuses unsafe links on 3.12+; 3.9 has no filters and relies on the checks above
    extra = {"filter": "data"} if hasattr(tarfile, "data_filter") else {}
    tar.extractall(dest, members, **extra)


def extract(archive, dest):
    with tarfile.open(archive) as tar:
        _extract_tar(tar, dest)


def prune(python_dir):
    for name in PRUNE:
        shutil.rmtree(Path(python_dir) / "lib" / "python3.12" / name, ignore_errors=True)


def copy_gately(dest, version):
    """Only committed code goes in: git archive reads HEAD of the repository, not the working folder."""
    done = subprocess.run(["git", "-C", str(ROOT), "archive", "--format=tar", "HEAD", "gately", "gately_main.py"],
                          capture_output=True)
    if done.returncode:
        raise SystemExit("git archive failed: " + done.stderr.decode("utf-8", "replace").strip()[:300])
    with tarfile.open(fileobj=io.BytesIO(done.stdout)) as tar:
        _extract_tar(tar, dest)
    (Path(dest) / ".gately-app").write_text(version + "\n", encoding="utf-8")


def compile_all(python, folders):
    try:
        runs = subprocess.run([str(python), "-I", "-c", "pass"], capture_output=True).returncode == 0
    except OSError:
        runs = False
    if not runs:
        print("This Python does not run on this computer, so its files are not compiled.")
        return
    subprocess.run([str(python), "-I", "-m", "compileall", "-q", "-f", "--invalidation-mode", "unchecked-hash",
                    *map(str, folders)], check=True)


def macho_files(root):
    found = []
    for path in sorted(Path(root).rglob("*")):
        if path.is_file() and not path.is_symlink():
            with open(path, "rb") as f:
                if f.read(4) in MAGIC:
                    found.append(path)
    return found


def sign(paths, identity):
    if sys.platform != "darwin":
        return
    for path in paths:
        subprocess.run(["codesign", "--force", "--options", "runtime", "--timestamp", "--sign", identity, str(path)],
                       check=True)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--target", required=True)
    parser.add_argument("--sign", metavar="IDENTITY")
    args = parser.parse_args(argv)
    pins = json.loads((HERE / "python.json").read_text(encoding="utf-8"))["targets"]
    if args.target not in pins:
        raise SystemExit(f"unknown target {args.target}; choose one of: {', '.join(sorted(pins))}")
    version = re.search(r'VERSION\s*=\s*"([^"]+)"', (ROOT / "gately" / "__init__.py").read_text(encoding="utf-8"))
    if not version:
        raise SystemExit("no VERSION in gately/__init__.py")
    archive = fetch(pins[args.target], CACHE)
    shutil.rmtree(RESOURCES, ignore_errors=True)
    RESOURCES.mkdir(parents=True)
    with tempfile.TemporaryDirectory(dir=RESOURCES) as scratch:  # the archive's top folder is "python"
        extract(archive, scratch)
        shutil.move(str(Path(scratch) / "python"), str(RESOURCES / "python"))
    python_dir, gately_dir = RESOURCES / "python", RESOURCES / "gately"
    prune(python_dir)
    copy_gately(gately_dir, version.group(1))
    compile_all(python_dir / "bin" / "python3", [python_dir / "lib", gately_dir])
    if args.sign:  # last: notarising refuses unsigned Mach-O files, and Tauri does not sign resources
        sign(macho_files(RESOURCES), args.sign)
    print(f"Filled {RESOURCES} for {args.target}.")


if __name__ == "__main__":
    main()
