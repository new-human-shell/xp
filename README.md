# χρ

`xp` is a typo based on an ancient legacy system whose name was widespread
across The Empire for quite some time before gradually fading.

χρ installs the full ix `conveniences` system. The live media and a running
Linux host use the same installer, partition checks and boot registration.

## Start here

| Command | Result |
| --- | --- |
| `make iso` | Build `build/ix.iso` with the graphical, text and serial installers |
| `make gui` | Open the graphical installer on this Linux host |
| `make tui` | Open the text installer in this terminal |
| `make installer` | Choose the GUI with a display and Zenity, otherwise the TUI |
| `make prepare` | Stage ix without launching the installer |
| `make clean` | Remove the ISO and Python caches, keeping the ix checkout, stage and Docker image |

Use GNU Make on x86-64 Linux. The Makefile uses `../ix` if available, or
fetches ix `master` into `build/ix`. Set `IX=/path/to/ix` to use a different
checkout. The ix build supplies the packages listed in `logos`, including a
kernel with dm-crypt. xp uses the current checkout for the installer itself.

The ISO build also needs Docker and Python 3. Set `ISO=/path/to/ix.iso` to
change the output. Boot the image as a DVD or write it to a whole USB stick
and boot in **x86-64 UEFI mode with Secure Boot disabled**. The live system
runs Debian. Only the ix payload goes onto the target root.

The host installers need no ISO or Docker. Run Make as your regular user.
xp uses sudo for storage access. Have Python 3.10+, util-linux, GNU tar and
coreutils, the filesystem tools you need, and `efibootmgr` available.
LUKS needs `cryptsetup`, `cpio`, `gzip`, `readelf` and `ldd`. The graphical
chooser uses Zenity. Its partition editor uses Calamares, which the launcher
can obtain from nixpkgs on NixOS. To reuse a staged tree without rebuilding,
run `make gui XP_SOURCE=../ix/mnt` or `bin/xp tui ../ix/mnt`.

## Keep existing partitions and encrypted data

In the GUI choose **Use existing partitions and choose LUKS data mounts**.
The text installer asks the same questions. To repartition an idle disk,
use the separate Calamares option or open `cfdisk` from the TUI.

1. Select an unused GPT partition for the ix root. Keep an empty ext4 or
   Btrfs filesystem, or explicitly confirm a format. For an existing LUKS
   root, unlock it and choose whether to keep or erase the filesystem
   inside. Both choices preserve its LUKS header and keyslots. The TUI can
   also create a new LUKS2 root.
2. Select the existing FAT EFI System Partition (ESP) and **keep its files**.
   Look for `[default EFI loader]` to share the current boot menu.
3. For each populated data volume choose its **underlying LUKS partition**
   and the absolute path where it belongs in ix, for example
   `/home/jason/Desktop`. Choose Continue or leave the next device blank
   when done. Review the plan before confirming. Never select a populated
   data partition as the ix root.
4. Boot ix and enter each passphrase when prompted. Data volumes can hold
   ext4 or single-device Btrfs directly inside LUKS. ix mounts the default
   Btrfs subvolume. If a volume is missing or cannot be opened, ix asks
   before continuing without it.

xp reads data volume headers without changing the files, keyslots or any
open mapping on the running host. It stores UUIDs in `/etc/crypttab` and
mount points in `/etc/fstab`. No passphrases are saved. The initramfs reads
these tables before starting ix's `/init`, including when the root is plain.
To move a data mount later, create the new directory in ix and edit its
`fstab` path. Use separate, non-overlapping directories outside the system
tree.

For a read-only review of a specific layout, substitute your devices below.
Repeat `--mount DEVICE PATH` for additional data partitions.

```sh
sudo bin/xp-tui --source ../ix/mnt --plan \
    --root /dev/vda2 --mode keep --esp /dev/vda1 \
    --mount /dev/vda3 /home/jason/Desktop
```

## Select ix at boot

xp places Limine at `/EFI/ix/ix.efi` on the ESP, alongside its configuration,
the kernel and any required initramfs. With the ESP mounted at `/boot` the
path is `/boot/EFI/ix/ix.efi`. ix lists the ESP at `/boot` with `noauto`.
Only an initially empty ESP gets a firmware fallback under `EFI/BOOT`.

With EFI variables and `efibootmgr`, xp reuses a matching **ix** option or
appends it after the existing boot order. It reads the first active option
in `BootOrder` to identify the default loader, even when the installer
booted from another device.

- **systemd-boot** reads `loader/entries/ix.conf` on the same ESP.
- **GRUB 2** gets a chainloader entry in an existing `custom.cfg` include.
  xp checks the selected ESP, conventional Debian, Ubuntu and Fedora
  configuration stubs, and the running GRUB host's boot directory. A
  separate offline GRUB filesystem must be clean ext4. xp leaves
  `grub.cfg` intact and prints the entry if it cannot verify a safe hook.
- **Other loaders or another ESP** may need manual setup. xp leaves those
  menus untouched and reports the limitation. Use the firmware's ix option
  if available.

To retry registration from Linux, mount the ESP and pass its actual mount
point. For example, run `sudo bin/xp boot /boot`. Repeated runs preserve
existing menu items. The original small ix-native installer remains
available as `xp minimal`.

## Verify changes

```sh
python3 -B -m unittest discover -s tests
sudo tests/storage.sh ../ix/mnt
tests/uefi.py
tests/uefi.py --grub
```

The storage test uses temporary GPT loop devices. Both UEFI tests install
from the ISO in QEMU, check the existing boot files, boot order and encrypted
partition checksum, then boot ix through the menu without the ISO and read a
file from the encrypted Desktop. They need Python with pexpect, QEMU and
OVMF. Set `OVMF_CODE` and `OVMF_VARS` if needed. The default test reads
`systemd-bootx64.efi` (override with `SYSTEMD_BOOT`). The GRUB test builds
its EFI loader with the Docker image from `make iso`. Set `XP_VM_VERBOSE=1`
to see the guest console.
