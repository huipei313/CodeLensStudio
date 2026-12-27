"""Collect the licence texts of everything that ends up in the packaged program."""

from __future__ import annotations

import json
import re
import shutil
import sys
from importlib import metadata
from pathlib import Path

# Installed for tests and packaging only, or left out by codelens.spec.
_NOT_SHIPPED = {
    "altgraph", "codelens-studio", "colorama", "iniconfig", "packaging", "pefile", "pip", "pluggy", "pygments",
    "pyinstaller", "pyinstaller-hooks-contrib", "pytest", "pywin32-ctypes", "ruff", "setuptools",
}
_TEXT = re.compile(r"(^|[\\/])(licen[cs]e|copying|notice|thirdpartynotices|authors)[^\\/]*$", re.IGNORECASE)


def collect(root: Path, target: Path) -> Path:
    shutil.rmtree(target, ignore_errors=True)
    target.mkdir(parents=True)
    rows = []

    def add(name: str, version: str, licence: str, files: list[Path]) -> None:
        base = re.sub(r"[^\w.-]", "_", name)
        folder = target / base
        suffix = 1
        while folder.exists():
            suffix += 1
            folder = target / f"{base}-{suffix}"
        folder.mkdir()
        for index, file in enumerate(files):
            shutil.copyfile(file, folder / (f"{index}-{file.name}" if index else file.name))
        rows.append(f"{name} {version}\t{licence}\t{'' if files else '(no licence file in the package)'}")

    interpreter = Path(sys.base_prefix) / "LICENSE.txt"
    add("Python", sys.version.split()[0], "PSF-2.0", [interpreter] if interpreter.is_file() else [])
    for package in sorted(metadata.distributions(), key=lambda d: d.metadata["Name"].lower()):
        name = package.metadata["Name"]
        if name.lower().replace("_", "-") in _NOT_SHIPPED:
            continue
        info = package.metadata
        named = [c.rpartition(" :: ")[2] for c in info.get_all("Classifier") or [] if c.startswith("License")]
        licence = info.get("License-Expression") or ", ".join(named) or (info.get("License") or "").split("\n")[0]
        files = [Path(package.locate_file(f)) for f in package.files or [] if _TEXT.search(str(f))]
        add(name, package.version, licence, [f for f in files if f.is_file()])
    lock = json.loads((root / "frontend/package-lock.json").read_text(encoding="utf-8"))
    for location, item in lock["packages"].items():
        folder = root / "frontend" / location
        if location and not item.get("dev") and folder.is_dir():
            files = [f for f in folder.iterdir() if f.is_file() and _TEXT.search(f.name)]
            add(location.rpartition("node_modules/")[2], item["version"], item.get("license", ""), files)
    (target / "README.txt").write_text(
        "CodeLens Studio contains the following components.\n\n" + "\n".join(rows) + "\n", encoding="utf-8"
    )
    return target
