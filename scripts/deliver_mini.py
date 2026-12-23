"""Pack named handoff files and send to the owner's Mini, or send an existing ZIP."""

import argparse
import hashlib
from pathlib import Path
import subprocess
from zipfile import ZIP_DEFLATED, ZipFile


def deliver(archive: Path, files: list[Path]) -> None:
    if not archive.match("Aelia-Mini-*.zip"):
        raise ValueError("Expected Aelia-Mini-<name>.zip")
    if files:
        if len({f.name for f in files}) != len(files) or not all(f.is_file() for f in files):
            raise ValueError("Specify files with distinct names")
        with ZipFile(archive, "x", ZIP_DEFLATED) as package:
            for file in files:
                package.write(file, file.name)
    with ZipFile(archive) as package:
        corrupt = package.testzip()
        if corrupt or not package.namelist():
            raise ValueError(f"Invalid Mini package: {corrupt or 'empty archive'}")
        if "SHA256SUMS" in package.namelist():
            for line in package.read("SHA256SUMS").decode().splitlines():
                expected, name = line.split(maxsplit=1)
                if hashlib.sha256(package.read(name)).hexdigest() != expected:
                    raise ValueError(f"Checksum mismatch: {name}")
    subprocess.run(
        ["tailscale", "file", "cp", "--verbose", str(archive.resolve()), "tsxgs-mac-mini:"],
        check=True,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("files", type=Path, nargs="*", help="Omit to send an existing package")
    args = parser.parse_args()
    deliver(args.archive, args.files)
