import os
import re
import stat
import subprocess
from dataclasses import dataclass
from pathlib import Path

ESP_TYPE = "c12a7328-f81f-11d2-ba4b-00a0c93ec93b"
GUID = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", re.I)
FILESYSTEMS = {"ext4", "btrfs"}


class InstallError(Exception):
    pass


def run(*args, capture=False):
    return subprocess.run(args, check=True, text=True,
                          stdout=subprocess.PIPE if capture else None).stdout


def printable(value):
    return "".join(char for char in value if char.isprintable())


def properties(text):
    return dict(line.split("=", 1) for line in text.splitlines() if "=" in line)


def probe(device):
    result = subprocess.run(
        ["blkid", "-p", "-o", "export", str(device)],
        stdout=subprocess.PIPE, text=True,
    )
    if result.returncode == 2:
        return {}
    result.check_returncode()
    return properties(result.stdout)


def require_guid(value, description):
    if not GUID.fullmatch(value):
        raise InstallError(f"Missing or invalid {description}")
    return value.lower()


def block(path):
    path = Path(path).resolve(strict=True)
    info = path.stat()
    if not stat.S_ISBLK(info.st_mode):
        raise InstallError(f"{path} is not a block device")
    sys = Path(f"/sys/dev/block/{os.major(info.st_rdev)}:{os.minor(info.st_rdev)}")
    return path, sys.resolve(strict=True), info.st_rdev


@dataclass(frozen=True)
class Partition:
    path: Path
    sys: Path
    rdev: int
    partuuid: str
    diskseq: str
    start: str
    size: str
    gpt_type: str

    @classmethod
    def read(cls, path):
        path, sys, rdev = block(path)
        if not (sys / "partition").is_file():
            raise InstallError(f"{path} is not a partition")
        if sys.parent in live_disks():
            raise InstallError(f"{path} belongs to the mounted installation media")
        tags = properties((sys / "uevent").read_text())
        fs = probe(path)
        if fs.get("PART_ENTRY_SCHEME", "").lower() != "gpt":
            raise InstallError(f"{path} must be on a GPT disk")
        partuuid = require_guid(fs.get("PART_ENTRY_UUID", ""), f"PARTUUID for {path}")
        if tags.get("PARTUUID", partuuid).lower() != partuuid:
            raise InstallError(f"Linux and blkid disagree about {path}'s partition UUID")
        diskseq = (sys.parent / "diskseq").read_text().strip()
        return cls(path, sys, rdev, partuuid, diskseq,
                   (sys / "start").read_text().strip(), (sys / "size").read_text().strip(),
                   require_guid(fs.get("PART_ENTRY_TYPE", ""), f"GPT partition type for {path}"))

    def confirm_identity(self):
        if self != self.read(self.path):
            raise InstallError(f"The identity of {self.path} changed")

    def require_writable(self):
        if (self.sys / "ro").read_text().strip() != "0":
            raise InstallError(f"{self.path} is read-only")


def require_unique_partuuid(partition):
    for entry in Path("/sys/class/block").iterdir():
        if not (entry / "partition").is_file() or entry.samefile(partition.sys):
            continue
        tags = properties((entry / "uevent").read_text())
        partuuid = tags.get("PARTUUID", "")
        if not partuuid:
            # Older Linux kernels leave GPT UUID discovery to userspace.
            device = Path("/dev") / entry.name
            if device.is_block_device():
                partuuid = probe(device).get("PART_ENTRY_UUID", "")
        if partuuid.lower() == partition.partuuid:
            raise InstallError(f"{partition.path}'s PARTUUID appears on multiple partitions")


@dataclass(frozen=True)
class Mount:
    device: str
    fsroot: str
    path: Path
    options: str
    fstype: str
    source: str


def decode_mount(value):
    return re.sub(r"\\([0-7]{3})", lambda match: chr(int(match[1], 8)), value)


def mounts():
    for line in Path("/proc/self/mountinfo").read_text().splitlines():
        fields, filesystem = (part.split() for part in line.split(" - ", 1))
        yield Mount(fields[2], decode_mount(fields[3]), Path(decode_mount(fields[4])),
                    fields[5], filesystem[0], decode_mount(filesystem[1]))


def live_disks():
    # A hybrid USB image exposes its own small ESP and GPT gap partitions.
    # The live system may mount the whole disk or a partition on it.
    disks = set()
    for mount in mounts():
        if mount.fstype == "iso9660" or mount.path == Path("/run/live/medium"):
            device = (Path("/sys/dev/block") / mount.device).resolve()
            disks.add(device.parent if (device / "partition").exists() else device)
    return disks


def block_mounts(device, rdev):
    number = f"{os.major(rdev)}:{os.minor(rdev)}"
    return [mount for mount in mounts()
            if mount.device == number or
            (mount.source.startswith("/dev/") and Path(mount.source).resolve() == device)]


def whole_mount(path):
    path = Path(path).resolve(strict=True)
    found = [mount for mount in mounts() if mount.path == path]
    if len(found) != 1:
        raise InstallError(f"{path} must be a single filesystem mount point")
    mount = found[0]
    if "rw" not in mount.options.split(","):
        raise InstallError(f"{path} is read-only")
    return mount


def require_inactive(path, sys, rdev):
    if any((sys / "holders").iterdir()) or block_mounts(path, rdev):
        raise InstallError(f"{path} is in use")
    swaps = Path("/proc/swaps")
    if swaps.exists():
        for line in swaps.read_text().splitlines()[1:]:
            entry = Path(decode_mount(line.split()[0]))
            try:
                if entry.stat().st_rdev == rdev:
                    raise InstallError(f"{path} is active swap")
            except FileNotFoundError:
                continue
    if (Path("/sys/fs/ext4") / sys.name).is_dir():
        raise InstallError(f"{path} has an active ext4 filesystem")
    fs = probe(path)
    fsid = fs.get("UUID", "")
    if fs.get("TYPE") == "btrfs" and GUID.fullmatch(fsid):
        if (Path("/sys/fs/btrfs") / fsid).is_dir():
            raise InstallError(f"{path} has an active Btrfs filesystem")


def ensure_clean_kernel_mount(device, filesystem):
    if filesystem == "ext4":
        with device.open("rb") as disk:
            disk.seek(1120)
            flags = int.from_bytes(disk.read(4), "little")
        if flags & 4:
            raise InstallError(f"{device} needs ext4 journal recovery")
    if filesystem == "btrfs":
        with device.open("rb") as disk:
            disk.seek(65536 + 96)
            log_root = int.from_bytes(disk.read(8), "little")
            disk.seek(65536 + 136)
            count = int.from_bytes(disk.read(8), "little")
        if count != 1 or log_root:
            raise InstallError("Choose single-device Btrfs with a clean transaction log")


def check_btrfs_device(device, uuid):
    _, _, rdev = block(device)
    devices = Path("/sys/fs/btrfs") / uuid / "devices"
    backing = [(path / "dev").read_text().strip() for path in devices.iterdir()]
    if backing != [f"{os.major(rdev)}:{os.minor(rdev)}"]:
        raise InstallError("Btrfs assembled devices other than the selected root partition")


def check_source(source, encrypted=False):
    source = Path(source).resolve(strict=True)
    paths = ("bin", "etc", "include", "lib", "nix", "src", "usr", "boot")
    for name in paths:
        path = source / name
        if not path.is_dir() or path.is_symlink():
            raise InstallError(f"Missing source directory {path}")
    ports = (source / "etc/ix-ports").read_text().splitlines()
    if (len(ports) != len("conveniences") or len(set(ports)) != len(ports)
            or not all(re.fullmatch(r"sys/[a-z0-9_-]+", port) for port in ports)
            or ports[-1] != "sys/xp"):
        raise InstallError(f"{source} is not a full conveniences build")
    files = ["init", "bin/box", "etc/profile", "boot/linux", "boot/cmdline", "lib/ix/BOOTX64.EFI"]
    if encrypted:
        files.append("lib/ix/crypt-initrd")
    for name in files:
        path = source / name
        if not path.is_file() or path.is_symlink() or path.stat().st_size == 0:
            raise InstallError(f"Missing install source {path}")
    shell = (source / "bin/sh").resolve(strict=True)
    if not shell.is_relative_to(source) or not shell.is_file() or not os.access(shell, os.X_OK):
        raise InstallError("The ix tree needs its own executable /bin/sh")
    if source == Path("/"):
        root = next(mount for mount in mounts() if mount.path == source)
        if root.fstype not in {"rootfs", "ramfs", "tmpfs"}:
            raise InstallError("Use a freshly staged conveniences build as the source")
    for mount in mounts():
        if mount.path != source and mount.path.is_relative_to(source):
            if mount.path.relative_to(source).parts[0] in paths:
                raise InstallError(f"Install source contains a nested mount: {mount.path}")
    return source


def crypt_image(source, directory):
    supplied = os.environ.get("XP_CRYPT_INITRD")
    # Only the live service and a caller that just built the archive can vouch
    # for its /init. A prepared tree may have an older, root-only initramfs.
    image = Path(supplied) if supplied else directory / "crypt-initrd"
    if not supplied:
        run(str(Path(__file__).with_name("xp-mkcrypt-initrd")), str(source), str(image))
    if not image.is_file() or image.stat().st_size == 0:
        raise InstallError(f"No LUKS initramfs at {image}")
    return image.resolve()


def check_empty(root, esp=None):
    allowed = set()
    lost = root / "lost+found"
    if lost.exists() and not lost.is_symlink() and lost.is_dir() and not any(lost.iterdir()):
        allowed.add(lost)
    boot = root / "boot"
    if esp == boot / "efi" and boot.is_dir() and not boot.is_symlink():
        if set(boot.iterdir()) == {esp}:
            allowed.add(boot)
    if any(path not in allowed for path in root.iterdir()):
        raise InstallError(f"{root} contains existing files. Choose an empty or explicitly formatted root")


def check_boot_directory(esp):
    directory = esp / "EFI"
    if directory.is_symlink() or (directory.exists() and not directory.is_dir()):
        raise InstallError("The ESP contains an unexpected EFI entry")
    if directory.exists() and any(child.name.casefold() == "ix" for child in directory.iterdir()):
        raise InstallError("EFI/ix already exists on the ESP")
    entry = esp / "loader/entries/ix.conf"
    if entry.exists() and (not entry.is_file() or entry.stat().st_size > 1024
                           or entry.read_bytes() != b"title ix\nefi /EFI/ix/ix.efi\n"):
        raise InstallError(f"{entry} already contains a different entry")


def mount_flags(filesystem, read_only):
    options = ["nosuid", "nodev", "noexec"]
    if read_only:
        options += ["ro", {"btrfs": "rescue=nologreplay", "ext4": "noload"}[filesystem]]
    if filesystem == "btrfs":
        options += ["nodiscard", "subvolid=5"]
    return ",".join(options)
