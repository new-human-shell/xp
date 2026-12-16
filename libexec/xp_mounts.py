"""Existing LUKS data volumes are identified by their headers, never reformatted."""
from dataclasses import dataclass
import os
from pathlib import Path

from xp_storage import ESP_TYPE, InstallError, Partition, probe, require_guid


@dataclass(frozen=True)
class DataMount:
    uuid: str
    path: str

    @property
    def name(self):
        return f"ix-{self.uuid}"

    @property
    def fstab_path(self):
        return self.path.replace(" ", r"\040")


def data_mounts(pairs, root_luks=""):
    """Validate the same UUID/path pairs at selection and at deployment."""
    result = []
    used = {root_luks.lower()}
    targets = set()
    # Keep the payload, boot files and early system mounts visible.
    reserved = {"bin", "boot", "dev", "etc", "include", "init", "lib", "lost+found",
                "nix", "proc", "run", "src", "sys", "tmp", "usr"}
    for uuid, path in pairs:
        uuid = require_guid(uuid, "data LUKS UUID")
        if uuid in used:
            raise InstallError(f"LUKS UUID {uuid} is already selected")
        target = Path(path)
        if (target.anchor != "/" or str(target) != path or ".." in target.parts
                or not path.isprintable() or "\\" in path or "#" in path
                or any(len(os.fsencode(part)) > 255 for part in target.parts)):
            raise InstallError(f"Choose an absolute data path without escapes or traversal: {path!r}")
        if len(target.parts) == 1 or target.parts[1] in reserved or path == "/root":
            raise InstallError(f"{path} would hide part of the installed system")
        if any(target.is_relative_to(other) or other.is_relative_to(target) for other in targets):
            raise InstallError(f"{path} overlaps another data mount")
        targets.add(target)
        used.add(uuid)
        result.append(DataMount(uuid, path))
    return result


def selected_mounts(pairs, root, esp):
    """Read only the raw LUKS headers, including those already in use on this host."""
    headers = []
    for device, path in pairs:
        part = Partition.read(device)
        if part.rdev in (root.rdev, esp.rdev) or part.gpt_type == ESP_TYPE:
            raise InstallError(f"Choose a data partition separate from root and EFI: {part.path}")
        tags = probe(part.path)
        if tags.get("TYPE") != "crypto_LUKS":
            raise InstallError(f"{part.path} is not an existing LUKS container")
        headers.append((tags.get("UUID", ""), path))
    return data_mounts(headers, probe(root.path).get("UUID", "") if headers else "")
