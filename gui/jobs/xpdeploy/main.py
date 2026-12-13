"""Deploy the ix tree selected by the xp launcher."""
import os
from pathlib import Path
import subprocess

import libcalamares


def pretty_name():
    return "Install ix"


def run():
    storage = libcalamares.globalstorage
    target = storage.value("rootMountPoint")
    partitions = storage.value("partitions") or []
    if not target:
        return ("ix installation failed", "Calamares could not find the target root.")

    esp_mountpoint = storage.value("efiSystemPartition") or "/boot/efi"
    supported_mounts = {"/", esp_mountpoint}
    roots = [entry for entry in partitions if entry.get("mountPoint") == "/"]
    esps = [entry for entry in partitions if entry.get("mountPoint") == esp_mountpoint]
    other_mounts = [
        entry["mountPoint"] for entry in partitions
        if entry.get("mountPoint") and entry["mountPoint"] not in supported_mounts
    ]
    if len(roots) != 1 or len(esps) != 1 or other_mounts:
        return (
            "ix partition layout is unsupported",
            "Choose one root filesystem at / and one EFI System Partition at /boot/efi.",
        )

    root = roots[0]
    filesystem = root.get("fs", "").lower()
    if filesystem not in {"ext4", "btrfs"}:
        return ("ix root filesystem is unsupported", "Choose ext4 or Btrfs for /.")

    command = [
        os.environ["XP_DEPLOY"],
        target,
        str(Path(target) / esp_mountpoint.lstrip("/")),
        os.environ["XP_SOURCE"],
        filesystem,
        root.get("uuid") or "",
    ]
    if root.get("luksUuid"):
        command.append(root["luksUuid"])
    try:
        result = subprocess.run(command, capture_output=True, text=True, check=False)
    except OSError as error:
        return ("Could not start the ix installer", str(error))
    if result.returncode:
        return ("ix installation failed", (result.stderr or result.stdout).strip())
    return None
