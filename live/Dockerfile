FROM debian:trixie-slim AS live
RUN apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
    linux-image-amd64 live-boot systemd-sysv udev kmod \
    calamares partitionmanager xserver-xorg-core xserver-xorg-input-libinput \
    xserver-xorg-video-fbdev xinit openbox xterm dbus-x11 fonts-dejavu-core zenity \
    cryptsetup e2fsprogs btrfs-progs dosfstools fdisk gdisk parted \
    efibootmgr sudo kbd iproute2 ca-certificates tar && \
    apt-get clean && rm -rf /var/lib/apt/lists/* /var/cache/apt/archives/*.deb
RUN apt-get update && apt-get install -y --no-install-recommends python3 cpio binutils polkitd pkexec && \
    apt-get clean && rm -rf /var/lib/apt/lists/*

FROM debian:trixie-slim AS media
RUN apt-get update && apt-get install -y --no-install-recommends \
    grub-pc-bin grub-efi-amd64-bin xorriso mtools squashfs-tools && \
    apt-get clean && rm -rf /var/lib/apt/lists/*
COPY --from=live / /live-root/
WORKDIR /
ENTRYPOINT ["/bin/sh", "/input/xp/live/compose"]
