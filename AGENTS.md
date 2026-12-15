# xp

The repository is `new-human-shell/xp` on `master`. The installer is `xp` (χρ).
An ix checkout supplies the installed root tree via `make conveniences`.
`make iso` produces `build/ix.iso` with a Debian live environment. It includes
upstream Calamares for partitioning and the same `xp-tui` command available
on a running Linux host. Use the current xp checkout for the live and installed
copies of xp. Keep live-system packages outside the ix payload.
Install the staged ix `etc/profile` with the system. Update shared defaults
in the Root workspace's `etc/profile` before rebuilding the media.
Keep the dark circular `ιχ` artwork in `gui/branding/xp/ix.svg`. Calamares
uses it for the window and sidebar, and Home Manager links to the same file
for the Cinnamon preview launcher.

Calamares and the TUI call `libexec/xp-deploy` with mounted root and ESP paths.
Keep decisions about partitioning, formatting and unlocking in the caller.
An erase needs explicit confirmation. Reusing a LUKS container keeps its header
and keyslots. The encrypted ix root opens as `/dev/mapper/ix-root` via a small
initramfs before `/init`. Use disposable GPT images for disk and boot tests.

Use `libexec/xp-boot` from both installers and `xp boot ESP_MOUNT` for
repair. Publish the systemd-boot entry on the same ESP as Limine. Reuse a
matching firmware option or append ix after the existing boot order. Only
populate the firmware fallback directory on an initially empty ESP.
