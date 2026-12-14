"""Deploy the ix tree selected by the xp launcher."""
import os
from pathlib import Path
import subprocess

import libcalamares


def pretty_name():
    return "Install ix"


def probe(device):
    output = subprocess.check_output(
        ["blkid", "-p", "-o", "export", device], text=True
    )
    return dict(line.split("=", 1) for line in output.splitlines() if "=" in line)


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

    try:
        selected = Path(root["device"]).resolve(strict=True)
        mounted = Path(subprocess.check_output(
            ["findmnt", "--noheadings", "--output", "SOURCE", "--nofsroot",
             "--mountpoint", target], text=True
        ).strip()).resolve(strict=True)
        selected_tags = probe(selected)
        mounted_tags = probe(mounted)
        if mounted_tags.get("TYPE") != filesystem or not mounted_tags.get("UUID"):
            return ("ix installation failed", "The mounted filesystem differs from the selected root.")
        encrypted = selected_tags.get("TYPE") == "crypto_LUKS"
        if not encrypted and mounted != selected:
            return ("ix installation failed", "The mounted device differs from the selected root.")
        if encrypted and not selected_tags.get("UUID"):
            return ("ix installation failed", "The selected LUKS container has no UUID.")

        command = [
            os.environ["XP_DEPLOY"],
            target,
            str(Path(target) / esp_mountpoint.lstrip("/")),
            os.environ["XP_SOURCE"],
            filesystem,
            mounted_tags["UUID"],
        ]
        if encrypted:
            command.append(selected_tags["UUID"])
        result = subprocess.run(command, capture_output=True, text=True, check=False)
    except (OSError, subprocess.CalledProcessError, KeyError) as error:
        return ("Could not prepare the ix installation", str(error))
    if result.returncode == 2:
        return ("ix boot registration needs attention", result.stderr.strip())
    if result.returncode:
        return ("ix installation failed", (result.stderr or result.stdout).strip())
    return None
