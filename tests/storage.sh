#!/bin/sh
# Run as root with a completed ix conveniences stage and free loop devices.
set -eu
[ "$#" -eq 1 ] && [ "$(id -u)" -eq 0 ] || {
    echo 'usage: sudo tests/storage.sh IX_SOURCE' >&2
    exit 1
}
source=$(realpath -e "$1")
here=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
scratch=$(mktemp -d)
loop= mapper=
mkdir "$scratch/mount"
cleanup() {
    mountpoint -q "$scratch/mount" && umount "$scratch/mount"
    [ -z "$mapper" ] || cryptsetup close "$mapper"
    [ -z "$loop" ] || losetup -d "$loop"
    rm -rf "$scratch"
}
trap cleanup EXIT
trap 'exit 1' HUP INT TERM

fresh_disk() {
    [ -z "$loop" ] || losetup -d "$loop"
    loop=
    rm -f "$scratch/disk"
    truncate -s 2G "$scratch/disk"
    printf '%s\n' 'label: gpt' 'size=128M,type=U' 'type=L' | sfdisk --quiet "$scratch/disk"
    loop=$(losetup --find --partscan --show "$scratch/disk")
    root=${loop}p2
    esp=${loop}p1
    mkfs.fat -F 32 "$esp"
}

xp() {
    "$here/bin/xp-tui" --source "$source" --root "$root" --esp "$esp" "$@"
}

# Declining the planned reformat leaves a populated Btrfs partition untouched.
fresh_disk
mkfs.btrfs -q -L wnix "$root"
mount "$root" "$scratch/mount"
touch "$scratch/mount/old-wnix"
umount "$scratch/mount"
digest=$(sha256sum "$scratch/disk")
xp --mode ext4 --plan
printf '\n' | xp --mode ext4
test "$digest" = "$(sha256sum "$scratch/disk")"
printf 'ERASE %s\n' "$root" | xp --mode ext4
mount -o ro "$root" "$scratch/mount"
test -x "$scratch/mount/init"
cmp "$source/etc/profile" "$scratch/mount/etc/profile"
test ! -e "$scratch/mount/old-wnix"
grep -q ' / ext4 defaults ' "$scratch/mount/etc/fstab"
umount "$scratch/mount"
mount -o ro "$esp" "$scratch/mount"
test -s "$scratch/mount/EFI/ix/ix.efi"
test -s "$scratch/mount/EFI/BOOT/BOOTX64.EFI"
umount "$scratch/mount"

# Reuse the actual LUKS header and passphrase while formatting its inside.
fresh_disk
mount "$esp" "$scratch/mount"
mkdir -p "$scratch/mount/EFI/other"
touch "$scratch/mount/EFI/other/sentinel"
umount "$scratch/mount"
printf %s 'disposable-test-passphrase' > "$scratch/key"
cryptsetup luksFormat -q --type luks2 --pbkdf pbkdf2 --iter-time 100 --key-file "$scratch/key" "$root"
uuid=$(cryptsetup luksUUID "$root")
cryptsetup open --key-file "$scratch/key" "$root" "xp-test-$$"
mapper=xp-test-$$
mkfs.ext4 -q "/dev/mapper/$mapper"
cryptsetup close "$mapper"
mapper=
printf 'ERASE %s\n' "$root" | xp --mode luks-btrfs --password-fd 9 9<"$scratch/key"
test "$(cryptsetup luksUUID "$root")" = "$uuid"
cryptsetup open --key-file "$scratch/key" "$root" "xp-test-$$"
mapper=xp-test-$$
mount -o ro,rescue=nologreplay,subvolid=5 "/dev/mapper/$mapper" "$scratch/mount"
test -x "$scratch/mount/init"
cmp "$source/etc/profile" "$scratch/mount/etc/profile"
grep -qx "ix-root UUID=$uuid none luks" "$scratch/mount/etc/crypttab"
grep -q ' / btrfs defaults,subvolid=5 ' "$scratch/mount/etc/fstab"
umount "$scratch/mount"
cryptsetup close "$mapper"
mapper=
mount -o ro "$esp" "$scratch/mount"
test -s "$scratch/mount/EFI/ix/initrd"
test -f "$scratch/mount/EFI/other/sentinel"
test ! -e "$scratch/mount/EFI/BOOT"
grep -q "xp.luks=$uuid root=/dev/mapper/ix-root " "$scratch/mount/EFI/ix/limine.conf"
umount "$scratch/mount"

# Keep both the existing encryption and an already-created empty filesystem.
fresh_disk
cryptsetup luksFormat -q --type luks2 --pbkdf pbkdf2 --iter-time 100 --key-file "$scratch/key" "$root"
uuid=$(cryptsetup luksUUID "$root")
cryptsetup open --key-file "$scratch/key" "$root" "xp-test-$$"
mapper=xp-test-$$
mkfs.ext4 -q "/dev/mapper/$mapper"
fsuuid=$(blkid -p -s UUID -o value "/dev/mapper/$mapper")
cryptsetup close "$mapper"
mapper=
printf '%s\n' "$root" | xp --mode luks-keep --password-fd 9 9<"$scratch/key"
test "$(cryptsetup luksUUID "$root")" = "$uuid"
cryptsetup open --key-file "$scratch/key" "$root" "xp-test-$$"
mapper=xp-test-$$
test "$(blkid -p -s UUID -o value "/dev/mapper/$mapper")" = "$fsuuid"
mount -o ro,noload "/dev/mapper/$mapper" "$scratch/mount"
test -x "$scratch/mount/init"
grep -qx "ix-root UUID=$uuid none luks" "$scratch/mount/etc/crypttab"
umount "$scratch/mount"
echo 'xp storage tests passed'
