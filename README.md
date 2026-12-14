# χρ

`xp` is a typo based on an ancient legacy system whose name was widespread
across The Empire for quite some time before gradually fading.

χρ installs all twelve ix packages. It uses Calamares for the graphical
installer, and the same deployment code from a text installer. Calamares is
the installer used by the NixOS graphical media. This one installs ix and
ships on a Debian live environment. The installed packages come from ix's
`logos`.

## Build and boot the media

Build with GNU Make and Docker on x86-64 Linux. The Makefile uses `../ix`
when it exists, or fetches the ix `master` branch into `build/ix`. You can pass
`IX=` to use another checkout with the `sys/xp` port and dm-crypt enabled.

```sh
make iso
```

Boot `build/ix.iso` on an x86-64 machine with UEFI and Secure Boot disabled.
The boot menu offers the graphical installer, the text installer and a text
installer on the serial console. Calamares provides whole-disk and manual
partitioning on idle disks. Choose the guided partition flow to use a shared
ESP on a running system or to unlock an existing LUKS volume. The storage
screen identifies the operations that erase data.

## Use a running Linux system

```sh
make gui IX=../ix
make tui IX=../ix
```

The host needs Python 3, util-linux, the filesystem tools for your choices,
and `cryptsetup`, `cpio`, `readelf` and `ldd` for encrypted installs. Firmware
registration uses `efibootmgr`. The graphical mode uses Calamares and Zenity.
On NixOS the launcher can obtain Calamares through the configured nixpkgs
registry. `make prepare` stages the full ix tree on its own. You can pass a
prepared tree to `bin/xp gui` or `bin/xp tui` to open the installer without
rebuilding or making an ISO.
Set `XP_SOURCE` to a prepared tree for the same behavior in Make targets.

The text installer can open `cfdisk`, install onto a selected partition, or
reformat a selected partition after you type its exact erase confirmation.
For existing LUKS it prompts for the current passphrase and lets you keep or
format the filesystem inside the container. The keep option requires an empty
root filesystem. For a new LUKS2 container it prompts for a new passphrase.
The original small ix-native installer is available as `xp minimal`.

## Boot the installed ix

The installer puts Limine at `/EFI/ix/ix.efi` alongside its config and the ix
kernel on the selected ESP. Choose **ix** in systemd-boot when it uses that
ESP. If EFI variables and `efibootmgr` are available, xp also adds **ix** to
the end of the firmware boot order. An empty ESP gets the standard UEFI
fallback.

To register an earlier installation or retry registration, pass the mounted
ESP to `xp boot`. For an ESP mounted at `/boot`, run

```sh
sudo bin/xp boot /boot
```

The encrypted root asks for the LUKS passphrase during boot. The installer
records the root mount in `/etc/fstab` and the LUKS UUID in `/etc/crypttab`.
