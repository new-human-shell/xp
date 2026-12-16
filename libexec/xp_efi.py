"""Register ix with UEFI and, when identifiable, the default boot manager."""
import fcntl
import os
import re
import stat
import subprocess
import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path

from xp_storage import (ESP_TYPE, GUID, InstallError, Partition, block, block_mounts,
                        ensure_clean_kernel_mount, mounts, probe, properties,
                        require_inactive, run)

LOADER = "/EFI/ix/ix.efi"
EFIVARS = Path("/sys/firmware/efi/efivars")


def firmware():
    # efibootmgr prints either HD(...)/File(\EFI\...) or HD(...)/\EFI\...
    text = run("efibootmgr", "-v", capture=True)
    order = re.search(r"^BootOrder: *([\da-f]{4}(?:,[\da-f]{4})*)$", text, re.I | re.M)
    current = re.search(r"^BootCurrent: ([\da-f]{4})$", text, re.I | re.M)
    entries = {}
    for number, active, line in re.findall(r"^Boot([\da-f]{4})([ *]) (.*)$", text, re.I | re.M):
        match = re.search(r"HD\(\d+,GPT,([\da-f-]+),[^)]*\)/(?:File\()?([\\/][^\s)]+\.efi)(?=[)\s]|$)",
                          line, re.I)
        uuid, file = match.groups() if match else ("", "")
        entries[number.upper()] = (active == "*", uuid.lower(), file.replace("\\", "/").lower())
    return (order[1].upper().split(",") if order else [],
            current[1].upper() if current else None, entries)


def default_option(order, entries):
    return next((key for key in order if key in entries and entries[key][0]), None)


def default_esp():
    """Identify the shared ESP in the chooser, including when booted from USB."""
    if not EFIVARS.is_dir():
        return None
    try:
        order, _, entries = firmware()
    except (OSError, subprocess.CalledProcessError, UnicodeError):
        return None
    option = default_option(order, entries)
    return entries[option][1] if option and entries[option][1] else None


def register(part, order, entries):
    def find_ix():
        return next((key for key, (_, uuid, file) in entries.items()
                     if uuid == part.partuuid and file == LOADER.lower()), None)

    number = find_ix()
    if not number:
        disk = properties((part.sys.parent / "uevent").read_text())["DEVNAME"]
        index = (part.sys / "partition").read_text().strip()
        run("efibootmgr", "--quiet", "--create-only", "--disk", "/dev/" + disk,
            "--part", index, "--label", "ix", "--loader", LOADER.replace("/", "\\"))
        order, _, entries = firmware()
        number = find_ix()
        if not number:
            raise InstallError("Could not read back the ix firmware entry")
    if not entries[number][0]:
        run("efibootmgr", "--quiet", "--bootnum", number, "--active")
    if number not in order:
        if not order and (EFIVARS / "BootOrder-8be4df61-93ca-11d2-aa0d-00e098032b8c").exists():
            raise InstallError("Could not read the existing UEFI boot order")
        run("efibootmgr", "--quiet", "--bootorder", ",".join([*order, number]))
    print(f"UEFI firmware entry: ix (Boot{number})")


def grub_entry(uuid):
    if not re.fullmatch(r"[\da-f]{4}-[\da-f]{4}", uuid, re.I):
        raise InstallError("Invalid FAT UUID for GRUB")
    return (f"menuentry 'ix' --id xp-ix {{\n"
            f"    search --no-floppy --fs-uuid --set=root {uuid}\n"
            f"    chainloader {LOADER}\n"
            f"}}\n").encode()


def read_config(path):
    if path.resolve() != path or not path.is_file() or path.stat().st_size > 4 * 1024 * 1024:
        raise InstallError(f"Unsafe or missing GRUB configuration at {path}")
    return path.read_bytes()


def hook(config):
    return re.search(rb"""(?m)^\s*source\s+['"]?\$(?:\{config_directory\}|\{prefix\}|prefix)/custom\.cfg['"]?\s*$""",
                     config)


def contains_ix(path, config, entry):
    if b"\n" + entry in b"\n" + config:
        return True
    if b"xp-ix" in config or re.search(rb"""(?im)^\s*menuentry\s+['"]?ix['"]?\s""", config):
        raise InstallError(f"{path} already contains a different ix entry")
    return False


def add_custom(directory, entry):
    path = directory / "custom.cfg"
    config = read_config(directory / "grub.cfg")
    if contains_ix(directory / "grub.cfg", config, entry):
        return
    if not hook(config):
        raise InstallError(f"{directory}/grub.cfg does not source custom.cfg")
    # Preserve the existing inode, permissions, labels and every prior menu item.
    if path.is_symlink() or (path.exists() and not path.is_file()):
        raise InstallError(f"Unsafe GRUB configuration at {path}")
    fd = os.open(path, os.O_RDWR | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW, 0o644)
    with os.fdopen(fd, "a+b") as custom:
        fcntl.flock(fd, fcntl.LOCK_EX)
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > 4 * 1024 * 1024:
            raise InstallError(f"Unsafe GRUB configuration at {path}")
        custom.seek(0)
        old = custom.read()
        if not contains_ix(path, old, entry):
            addition = (b"\n" if old else b"") + entry
            try:
                if os.write(fd, addition) != len(addition):
                    raise InstallError(f"Incomplete write to {path}")
                os.fsync(fd)
            except (InstallError, OSError):
                os.ftruncate(fd, len(old))
                raise
    print(f"GRUB entry: {path}")


def grub_stub(config):
    # Debian/Ubuntu and Fedora stubs locate a separate /boot or Linux root.
    # Parse only a literal UUID and conventional prefix. Never run stub code.
    lines = [line.strip() for line in config.splitlines() if line.strip() and not line.startswith("#")]
    if len(lines) == 4 and lines[2] in ("export prefix", "export $prefix"):
        del lines[2]
    if len(lines) != 3 or lines[-1] != "configfile $prefix/grub.cfg":
        return
    search = re.fullmatch(r"search\.fs_uuid (\S+) (\w+)(?: hd\d+,gpt\d+)?", lines[0])
    if search:
        uuid, var = search.groups()
    else:
        search = re.fullmatch(r"search (?:--no-floppy )?--fs-uuid --set=(\w+) (\S+)", lines[0])
        if not search:
            return
        var, uuid = search.groups()
    prefix = re.fullmatch(r"""set prefix=\(\$(\w+)\)['"]?/((?:boot/)?grub2?)['"]?""", lines[1])
    if GUID.fullmatch(uuid) and prefix and prefix[1] == var:
        return uuid, prefix[2]


@contextmanager
def offline_boot(device, sysfs, rdev, uuid, relative):
    # Only remove an empty mount point, even if unmounting fails.
    root = Path(tempfile.mkdtemp(prefix="xp-grub."))
    try:
        directory = root / relative
        for options in ("ro,noload", "rw"):
            require_inactive(device, sysfs, rdev)
            ensure_clean_kernel_mount(device, "ext4")
            if block(device)[2] != rdev or probe(device).get("UUID") != uuid:
                raise InstallError("The GRUB filesystem changed")
            run("mount", "-t", "ext4", "-o", options + ",nodev,nosuid,noexec", device, root)
            try:
                if options == "rw":
                    yield directory
                elif not hook(read_config(directory / "grub.cfg")):
                    raise InstallError("The offline GRUB configuration has no custom.cfg hook")
            finally:
                run("umount", "--", root)
    finally:
        root.rmdir()


@contextmanager
def grub_directory(esp, vendor, current):
    config = vendor / "grub.cfg"
    if config.exists():
        data = read_config(config)
        if hook(data):
            yield vendor
            return
        stub = grub_stub(data.decode(errors="replace"))
        if not stub:
            raise InstallError(f"Unrecognized GRUB stub at {config}")
        uuid, relative = stub
        paths = run("blkid", "-c", "/dev/null", "-t", f"UUID={uuid}", "-o", "device", capture=True)
        if len(paths.splitlines()) != 1:
            raise InstallError("Could not identify a unique GRUB filesystem")
        device, sysfs, rdev = block(paths.strip())
        tags = probe(device)
        if tags.get("UUID") != uuid:
            raise InstallError("The GRUB filesystem UUID changed")
        mounted = block_mounts(device, rdev)
        if mounted:
            if len(mounted) != 1 or mounted[0].fsroot != "/":
                raise InstallError("Ambiguous GRUB filesystem mount")
            root = mounted[0].path
            directory = root / relative
            if any(m.path != root and m.path.is_relative_to(root)
                   and (directory.is_relative_to(m.path) or m.path.is_relative_to(directory))
                   for m in mounts()):
                raise InstallError("Overlapping mounts at the GRUB configuration")
            yield directory
            return
        # On live media, inspect an offline ext4 hook before mounting it writable.
        if tags.get("TYPE") != "ext4":
            raise InstallError("Mount the GRUB filesystem before registering ix")
        with offline_boot(device, sysfs, rdev, uuid, relative) as directory:
            yield directory
        return
    # An embedded prefix can refer to the ESP, or the current system's /boot.
    roots = {esp}
    if current and esp in (Path("/boot/efi"), Path("/efi")):
        roots.add(Path("/boot"))
    dirs = [root / name for root in roots for name in ("grub", "grub2")
            if (root / name / "grub.cfg").is_file()]
    if len(dirs) != 1:
        raise InstallError("Could not identify the default GRUB configuration")
    yield dirs[0]


def register_menu(esp, part, order, current, entries):
    default = default_option(order, entries)
    _, uuid, file = entries.get(default, (False, "", ""))
    if not file:
        print("xp: No identifiable default EFI file. Choose ix in the firmware boot menu.", file=sys.stderr)
        return
    if uuid != part.partuuid:
        print("xp: Default boot manager uses a different ESP. Choose ix in the firmware boot menu.",
              file=sys.stderr)
        return
    if file == LOADER.lower() or file.endswith("/systemd-bootx64.efi"):
        return  # xp-boot already published the same-ESP loader/entries/ix.conf.
    if not re.fullmatch(r"/efi/[a-z0-9][a-z0-9_.+-]*/(?:grub|shim)(?:x64)?\.efi", file):
        print(f"xp: No automatic menu integration for {file}. Choose ix in the firmware boot menu.",
              file=sys.stderr)
        return
    vendor = esp / "EFI" / Path(file).parent.name
    entry = grub_entry(probe(part.path)["UUID"])
    try:
        with grub_directory(esp, vendor, current == default) as directory:
            add_custom(directory, entry)
    except (OSError, InstallError, subprocess.CalledProcessError):
        print("xp: GRUB registration needs attention. Add this to the default GRUB custom.cfg:",
              entry.decode(), sep="\n", file=sys.stderr)
        raise


def main(esp, device):
    part = Partition.read(device)
    if part.gpt_type != ESP_TYPE:
        raise InstallError(f"{device} is not a GPT EFI System Partition")
    # Serialize firmware updates even when two installs use different ESPs.
    lock = os.open(EFIVARS, os.O_RDONLY)
    fcntl.flock(lock, fcntl.LOCK_EX)
    order, current, entries = firmware()
    try:
        register(part, order, entries)
    finally:
        register_menu(esp, part, order, current, entries)


if __name__ == "__main__":
    try:
        main(Path(sys.argv[1]), sys.argv[2])
    except (InstallError, OSError, subprocess.CalledProcessError, KeyError) as error:
        sys.exit(f"xp: {error}")
