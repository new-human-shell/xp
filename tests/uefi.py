#!/usr/bin/env python3
"""Boot the installer, select ix from an existing menu and read existing LUKS data.

Run tests/uefi.py [--grub] [ISO] with QEMU, pexpect and OVMF.
The VM gets a disposable disk and firmware variables, the ISO and a read-only EFI file.
"""

import argparse
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import pexpect


def firmware(key, *candidates):
    for path in [os.environ.get(key), *candidates]:
        if path and Path(path).is_file():
            return Path(path).resolve()
    sys.exit(f"Set {key} to the firmware file")


def vm(work, code, *extra):
    guest = pexpect.spawn("qemu-system-x86_64", [
        "-machine", "q35,accel=kvm:tcg", "-m", "2048", "-nic", "none",
        "-no-reboot", "-display", "none", "-monitor", "none",
        "-chardev", "stdio,id=console,signal=off", "-serial", "chardev:console",
        "-drive", f"if=pflash,unit=0,format=raw,readonly=on,file={code}",
        "-drive", "if=pflash,unit=1,format=raw,file=vars.fd",
        "-drive", "if=virtio,format=raw,file=disk.raw", *extra,
    ], cwd=str(work), timeout=180, encoding="utf-8", codec_errors="replace")
    if os.environ.get("XP_VM_VERBOSE"):
        guest.logfile_read = sys.stdout
    return guest


def check(guest, command):
    guest.send(command + """; printf 'xp-test-%s\\n' "$?"\r""")
    guest.expect(r"xp-test-(\d+)\r")
    if guest.match[1] != "0":
        raise RuntimeError(guest.before + "\nGuest command failed: " + command)


def systemd_menu(guest):
    check(guest, "mkdir -p /mnt/EFI/systemd /mnt/loader/entries "
                 "&& cp /dev/vdb /mnt/EFI/systemd/systemd-bootx64.efi")
    check(guest, r"printf 'title Other OS\nefi /EFI/other.efi\n' > /mnt/loader/entries/other.conf")
    check(guest, "cp /opt/ix/lib/ix/BOOTX64.EFI /mnt/EFI/other.efi")
    check(guest, r"printf 'default other.conf\ntimeout 15\n' > /mnt/loader/loader.conf")
    check(guest, r"efibootmgr -c -d /dev/vda -p 1 -L 'Linux Boot Manager' "
                 r"-l '\EFI\systemd\systemd-bootx64.efi'")


def grub_menu(guest):
    check(guest, "mkdir -p /mnt/EFI/test && cp /dev/vdb /mnt/EFI/test/grubx64.efi")
    check(guest, r"""printf 'serial --unit=0 --speed=115200\nterminal_input serial\n"""
                 r"""terminal_output serial\nset timeout=15\nmenuentry "Other OS" { reboot; }\n"""
                 r"""source $prefix/custom.cfg\n' > /mnt/EFI/test/grub.cfg""")
    check(guest, r"efibootmgr -c -d /dev/vda -p 1 -L GRUB -l '\EFI\test\grubx64.efi'")


def prepare_disk(guest, grub):
    check(guest, r"printf 'label: gpt\nsize=128M,type=U\nsize=1G,type=L\nsize=256M,type=L\n'"
                 " | sfdisk --quiet /dev/vda")
    check(guest, "udevadm settle && mkfs.fat -F 32 /dev/vda1 && mount /dev/vda1 /mnt")
    if grub:
        grub_menu(guest)
    else:
        systemd_menu(guest)
    check(guest, "cd /mnt && find . -type f -exec sha256sum {} + >/tmp/original "
                 "&& cd / && umount /mnt")
    check(guest, "efibootmgr | sed -n 's/^BootOrder: //p' >/tmp/order")

    check(guest, "printf secret >/tmp/key && cryptsetup luksFormat -q --type luks2 "
                 "--pbkdf pbkdf2 --iter-time 100 --key-file /tmp/key /dev/vda3")
    check(guest, "cryptsetup open --key-file /tmp/key /dev/vda3 existing "
                 "&& mkfs.btrfs -q /dev/mapper/existing")
    check(guest, "mount /dev/mapper/existing /mnt && echo retained > /mnt/sentinel "
                 "&& umount /mnt && cryptsetup close existing")
    check(guest, "sha256sum /dev/vda3 >/tmp/data")


def install(guest, grub):
    def answer(prompt, value):
        guest.expect_exact(prompt)
        guest.send(value + "\r")

    guest.expect_exact("xp (serial text installer)")
    # GRUB can drop input while it is drawing the rest of the menu.
    answer("automatically in", "\x1b[B\x1b[B")
    answer("Root partition device", "")
    answer("or type shell: ", "shell")
    guest.expect_exact("# ")
    print("Preparing a GPT disk with existing LUKS data", flush=True)
    prepare_disk(guest, grub)
    guest.send("exit\r")

    print("Installing ix from the live TUI", flush=True)
    answer("Root partition device", "/dev/vda2")
    answer("EFI System Partition device: ", "/dev/vda1")
    guest.expect(r"(\d+)\. Erase the partition and format it as ext4")
    answer("How should xp prepare the root partition? ", guest.match[1])
    answer("Keep the existing files on the EFI partition? ", "")
    answer("Existing LUKS data partition", "/dev/vda3")
    answer("Mount at ", "/home/jason/Desktop")
    answer("Existing LUKS data partition", "")
    answer("Type ERASE /dev/vda2 to install", "ERASE /dev/vda2")
    guest.expect_exact("ix installed.")
    answer("or type shell: ", "shell")
    guest.expect_exact("# ")

    print("Checking data, existing EFI files, menu entries and BootOrder", flush=True)
    check(guest, "sha256sum -c /tmp/data && mount /dev/vda1 /mnt "
                 "&& cd /mnt && sha256sum -c /tmp/original")
    check(guest, "test -s EFI/ix/ix.efi && test ! -e EFI/BOOT "
                 "&& grep -Fxq 'efi /EFI/ix/ix.efi' loader/entries/ix.conf")
    check(guest, r"""ix=$(efibootmgr | sed -n 's/^Boot\([[:xdigit:]]\{4\}\)\* ix[[:space:]].*/\1/p') """
                 '&& test -n "$ix" && efibootmgr | grep -Fx "BootOrder: $(cat /tmp/order),$ix"')
    check(guest, "cd / && umount /mnt && sync")
    guest.send("reboot -f\r")
    guest.expect(pexpect.EOF)


def boot(guest, grub):
    manager = "GRUB" if grub else "systemd-boot"
    print(f"Selecting ix in {manager} without the ISO", flush=True)
    guest.expect_exact("Other OS")
    guest.expect_exact(" ix ")
    if grub:
        guest.expect_exact("automatically in")
        # A first key can dismiss the countdown without moving the selection.
        for _ in range(3):
            guest.send("\x1b[B")
            if guest.expect_exact(["*ix", pexpect.TIMEOUT], timeout=3) == 0:
                break
        else:
            raise RuntimeError("GRUB did not highlight ix")
    else:
        guest.send("\x1b[B")
    guest.send("\r")
    # Limine positions each character with its own ANSI cursor command.
    guest.expect(r"(?:\x1b\[[0-9;]*[Hm])*".join(map(re.escape, "ix (serial)")))
    guest.send("\x1b[B\r")
    guest.expect_exact("Enter passphrase for ")
    guest.send("secret\r")
    if guest.expect_exact(["ix # ", "Ctrl-C returns to the ix shell"]):
        # Some ix builds start an interactive client before the login shell.
        if guest.expect_exact(["ix # ", pexpect.TIMEOUT], timeout=4):
            guest.sendcontrol("c")
            guest.expect_exact("ix # ")
    check(guest, "grep -q ' / ext4 ' /proc/mounts && grep -q ' /home/jason/Desktop btrfs ' "
                 "/proc/mounts && grep -qx retained /home/jason/Desktop/sentinel")
    guest.send("reboot -f\r")
    guest.expect(pexpect.EOF)


def grub_image(work):
    path = work / "grubx64.efi"
    with path.open("wb") as output:
        subprocess.run([
            os.environ.get("DOCKER", "docker"), "run", "--rm", "--network", "none",
            "--entrypoint", "/bin/sh", os.environ.get("IMAGE", "xp-media-builder"), "-c",
            "grub-mkimage -o /tmp/grub.efi -O x86_64-efi -p /EFI/test part_gpt fat normal "
            "linux chain echo test configfile search search_fs_uuid serial terminal reboot halt "
            "&& cat /tmp/grub.efi",
        ], stdout=output, check=True)
    return path


def main(iso, grub):
    qemu = shutil.which("qemu-system-x86_64") or sys.exit("Install qemu-system-x86_64")
    share = Path(qemu).resolve().parents[1] / "share/qemu"
    code = firmware("OVMF_CODE", share / "edk2-x86_64-code.fd", "/usr/share/OVMF/OVMF_CODE_4M.fd")
    variables = firmware("OVMF_VARS", share / "edk2-i386-vars.fd", "/usr/share/OVMF/OVMF_VARS_4M.fd")
    with tempfile.TemporaryDirectory(prefix="xp-uefi.") as directory:
        work = Path(directory)
        manager = grub_image(work) if grub else firmware(
            "SYSTEMD_BOOT", "/usr/lib/systemd/boot/efi/systemd-bootx64.efi",
            "/run/current-system/systemd/lib/systemd/boot/efi/systemd-bootx64.efi")
        shutil.copyfile(variables, work / "vars.fd")
        with (work / "disk.raw").open("wb") as disk:
            disk.truncate(2 << 30)
        with vm(work, code, "-cdrom", str(iso), "-boot", "order=d",
                "-drive", f"if=virtio,format=raw,readonly=on,file={manager}") as guest:
            install(guest, grub)
        with vm(work, code) as guest:
            boot(guest, grub)
    print("xp UEFI installation test passed")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("iso", nargs="?", type=Path, default=Path("build/ix.iso"))
    parser.add_argument("--grub", action="store_true",
                        help="use GRUB from the media builder in place of systemd-boot")
    args = parser.parse_args()
    main(args.iso.resolve(strict=True), args.grub)
