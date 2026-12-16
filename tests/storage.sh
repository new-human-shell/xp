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
loop= mapper= data_mapper=
mkdir "$scratch/mount" "$scratch/data"
cleanup() {
    mountpoint -q "$scratch/mount" && umount "$scratch/mount"
    mountpoint -q "$scratch/data" && umount "$scratch/data"
    [ -z "$data_mapper" ] || cryptsetup close "$data_mapper"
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
    printf '%s\n' 'label: gpt' 'size=128M,type=U' 'size=1536M,type=L' 'type=L' |
        sfdisk --quiet "$scratch/disk"
    loop=$(losetup --find --partscan --show "$scratch/disk")
    root=${loop}p2
    esp=${loop}p1
    data=${loop}p3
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
cmp "$here/bin/xp" "$scratch/mount/bin/xp"
cmp "$here/libexec/xp-crypt-init" "$scratch/mount/lib/xp/libexec/xp-crypt-init"
test ! -e "$scratch/mount/old-wnix"
grep -q ' / ext4 defaults ' "$scratch/mount/etc/fstab"
umount "$scratch/mount"
mount -o ro "$esp" "$scratch/mount"
test -s "$scratch/mount/EFI/ix/ix.efi"
test -s "$scratch/mount/EFI/BOOT/BOOTX64.EFI"
printf 'title ix\nefi /EFI/ix/ix.efi\n' | cmp - "$scratch/mount/loader/entries/ix.conf"
umount "$scratch/mount"

# Reuse the actual LUKS header and passphrase while formatting its inside.
fresh_disk
mount "$esp" "$scratch/mount"
mkdir -p "$scratch/mount/EFI/BOOT" "$scratch/mount/loader/entries"
printf 'other loader\n' > "$scratch/mount/EFI/BOOT/BOOTX64.EFI"
printf 'default other.conf\n' > "$scratch/mount/loader/loader.conf"
printf 'title other\n' > "$scratch/mount/loader/entries/other.conf"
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
mount "$esp" "$scratch/mount"
test -s "$scratch/mount/EFI/ix/initrd"
"$here/bin/xp" boot "$scratch/mount"
printf 'title ix\nefi /EFI/ix/ix.efi\n' | cmp - "$scratch/mount/loader/entries/ix.conf"
grep -qx 'other loader' "$scratch/mount/EFI/BOOT/BOOTX64.EFI"
grep -qx 'default other.conf' "$scratch/mount/loader/loader.conf"
grep -qx 'title other' "$scratch/mount/loader/entries/other.conf"
grep -q "xp.luks=$uuid root=/dev/mapper/ix-root " "$scratch/mount/EFI/ix/limine.conf"
umount "$scratch/mount"

# Keep an empty encrypted root and a populated, already-open data filesystem.
fresh_disk
cryptsetup luksFormat -q --type luks2 --pbkdf pbkdf2 --iter-time 100 --key-file "$scratch/key" "$data"
data_uuid=$(cryptsetup luksUUID "$data")
cryptsetup open --key-file "$scratch/key" "$data" "xp-data-$$"
data_mapper=xp-data-$$
mkfs.btrfs -q "/dev/mapper/$data_mapper"
mount "/dev/mapper/$data_mapper" "$scratch/data"
echo retained > "$scratch/data/sentinel"
mount -o remount,ro "$scratch/data"
digest=$(sha256sum "$data")
cryptsetup luksFormat -q --type luks2 --pbkdf pbkdf2 --iter-time 100 --key-file "$scratch/key" "$root"
uuid=$(cryptsetup luksUUID "$root")
cryptsetup open --key-file "$scratch/key" "$root" "xp-test-$$"
mapper=xp-test-$$
mkfs.ext4 -q "/dev/mapper/$mapper"
fsuuid=$(blkid -p -s UUID -o value "/dev/mapper/$mapper")
cryptsetup close "$mapper"
mapper=
printf '%s\n' "$root" | xp --mode luks-keep --password-fd 9 9<"$scratch/key" \
    --mount "$data" /home/jason/Desktop
test "$digest" = "$(sha256sum "$data")"
grep -qx retained "$scratch/data/sentinel"
test "$(cryptsetup luksUUID "$root")" = "$uuid"
cryptsetup open --key-file "$scratch/key" "$root" "xp-test-$$"
mapper=xp-test-$$
test "$(blkid -p -s UUID -o value "/dev/mapper/$mapper")" = "$fsuuid"
mount -o ro,noload "/dev/mapper/$mapper" "$scratch/mount"
test -x "$scratch/mount/init"
grep -qx "ix-root UUID=$uuid none luks" "$scratch/mount/etc/crypttab"
grep -qx "ix-$data_uuid UUID=$data_uuid none luks" "$scratch/mount/etc/crypttab"
grep -qx "/dev/mapper/ix-$data_uuid /home/jason/Desktop auto nodev,nosuid 0 0" "$scratch/mount/etc/fstab"
test -d "$scratch/mount/home/jason/Desktop"
test ! -e "$scratch/mount/home/jason/Desktop/sentinel"
umount "$scratch/mount"
echo 'xp storage tests passed'
