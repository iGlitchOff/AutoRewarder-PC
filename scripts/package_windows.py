"""Bundle both Windows editions, including the first upgrade from v4.5.1."""

import argparse
import hashlib
import re
import runpy
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

ROOT = Path(__file__).resolve().parents[1]


def validate_version(version):
    """Require the fork patch to match both its upstream base and installer."""
    config = runpy.run_path(str(ROOT / "src/config.py"))
    base = config["GITHUB_VERSION"]
    if version != config["CURRENT_VERSION"] or not re.fullmatch(
        re.escape(base) + r"\.[1-9]\d*", version
    ):
        raise ValueError(f"Expected {config['CURRENT_VERSION']} on upstream {base}.")
    installer = (ROOT / "AutoRewarder.iss").read_text(encoding="utf-8")
    if f"AppVersion={version}" not in installer.splitlines():
        raise ValueError(f"Set AppVersion={version} in AutoRewarder.iss.")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("version")
    parser.add_argument("--dist", type=Path, default=Path("dist"))
    parser.add_argument("--output", type=Path, default=Path("release-assets"))
    args = parser.parse_args()
    try:
        validate_version(args.version)
    except ValueError as exc:
        parser.error(str(exc))

    normal = args.dist / "AutoRewarder"
    helper = args.dist / "AutoRewarder-Updater.exe"
    portable = args.dist / "AutoRewarder-Portable.exe"
    if not all(
        file.is_file() for file in (normal / "AutoRewarder.exe", helper, portable)
    ):
        parser.error("Build the normal, portable, and updater specs first.")
    if not (normal / "_internal").is_dir():
        parser.error("The normal build is missing its runtime.")

    checksum = normal / "_internal" / "assets" / "AutoRewarder-Updater.sha256"
    with helper.open("rb") as stream:
        expected = hashlib.file_digest(stream, "sha256").hexdigest()
    if (
        not checksum.is_file()
        or checksum.read_text(encoding="ascii").strip() != expected
    ):
        parser.error("Build the updater spec first, then rebuild both app specs.")

    suffix = f"v{args.version}.zip"
    args.output.mkdir(exist_ok=True, parents=True)
    with ZipFile(
        args.output / f"AutoRewarder.Windows.Portable.{suffix}", "w", ZIP_DEFLATED
    ) as archive:
        archive.write(portable, portable.name)
        archive.write(helper, helper.name)

    with ZipFile(
        args.output / f"AutoRewarder.Windows.{suffix}", "w", ZIP_DEFLATED
    ) as archive:
        for file in sorted(normal.rglob("*")):
            if file.is_file() and file != normal / helper.name:
                archive.write(file, Path(normal.name) / file.relative_to(normal))
        archive.write(helper, Path(normal.name) / helper.name)
        # The original portable could request this ZIP and copy the containing
        # directory of the executable it finds. Keep each edition isolated.
        archive.write(portable, Path(portable.stem) / portable.name)
        archive.write(helper, Path(portable.stem) / helper.name)


if __name__ == "__main__":
    main()
