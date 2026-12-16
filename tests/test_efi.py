"""Exercise firmware and GRUB updates without accessing host EFI variables."""
import io
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import call, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "libexec"))
import xp_efi as efi  # noqa: E402

GPT = "3a3450c3-51c9-4126-ba09-80465973f71a"
OTHER = "1019999b-6e83-44f0-9d64-1cd69ed913d4"
BOOT = rf"""BootCurrent: 00AF
BootOrder: 0002,000B,00AF
Boot0002  Inactive HD(1,GPT,{GPT},0x800,0x8000)/\EFI\systemd\systemd-bootx64.efi
Boot00AF* Live CD PciRoot(0x0)/Pci(0x1,0x0)/CDROM(1,0x0,0x0)
Boot000B* Ubuntu HD(1,GPT,{GPT},0x800,0x8000)/File(\EFI\ubuntu\shimx64.efi)
Boot0009* ix HD(1,GPT,{OTHER},0x800,0x8000)/\EFI\ix\ix.efi
"""
IX = rf"Boot00A2* ix HD(1,GPT,{GPT.upper()},0x800,0x8000)/\EFI\IX\IX.EFI"
HOOK = b"if [ -f ${config_directory}/custom.cfg ]; then\n  source ${config_directory}/custom.cfg\nfi\n"


class FirmwareTest(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.esp = Path(work.name)
        self.part = SimpleNamespace(partuuid=GPT, sys=self.esp / "sda1", path="/dev/sda1")
        self.part.sys.mkdir()
        (self.part.sys / "partition").write_text("1\n")
        (self.esp / "uevent").write_text("DEVNAME=sda\n")
        self.vendor = self.esp / "EFI/ubuntu"
        self.vendor.mkdir(parents=True)
        for change in (patch.object(efi, "EFIVARS", self.esp), patch.object(efi, "run"),
                       patch.object(efi, "probe", return_value={"UUID": "EB70-AB12"})):
            change.start()
            self.addCleanup(change.stop)
        efi.run.return_value = BOOT
        self.order, self.current, self.entries = efi.firmware()
        efi.run.reset_mock()
        for stream in (redirect_stderr(io.StringIO()), redirect_stdout(io.StringIO())):
            stream.__enter__()
            self.addCleanup(stream.__exit__, None, None, None)

    def test_create_only_appends_and_reuses_matching_partition(self):
        efi.run.side_effect = [None, BOOT + IX, None]
        efi.register(self.part, self.order, self.entries)
        self.assertEqual(efi.run.call_args_list, [
            call("efibootmgr", "--quiet", "--create-only", "--disk", "/dev/sda",
                 "--part", "1", "--label", "ix", "--loader", r"\EFI\ix\ix.efi"),
            call("efibootmgr", "-v", capture=True),
            call("efibootmgr", "--quiet", "--bootorder", "0002,000B,00AF,00A2"),
        ])
        efi.run.side_effect = None
        efi.run.return_value = BOOT.replace("000B,00AF", "000B,00A2,00AF") + IX
        order, _, entries = efi.firmware()
        efi.run.reset_mock()
        efi.register(self.part, order, entries)
        efi.run.assert_not_called()

    def test_reactivates_inactive_entry_without_reordering(self):
        efi.run.return_value = BOOT.replace("000B,00AF", "000B,00A2,00AF") + IX.replace("*", " ")
        order, _, entries = efi.firmware()
        efi.run.reset_mock()
        efi.register(self.part, order, entries)
        efi.run.assert_called_once_with("efibootmgr", "--quiet", "--bootnum", "00A2", "--active")

    def test_default_is_first_active_not_current_or_first_listed(self):
        self.assertEqual(efi.default_esp(), GPT)
        config = self.vendor / "grub.cfg"
        config.write_bytes(HOOK)
        custom = self.vendor / "custom.cfg"
        old = b"menuentry 'other' { echo other; }"
        custom.write_bytes(old)
        for _ in range(2):
            efi.register_menu(self.esp, self.part, self.order, self.current, self.entries)
        self.assertEqual(config.read_bytes(), HOOK)
        self.assertEqual(custom.read_bytes(), old + b"\n" + efi.grub_entry("EB70-AB12"))
        self.assertIn(b"search --no-floppy --fs-uuid --set=root EB70-AB12", custom.read_bytes())
        self.assertIn(b"chainloader /EFI/ix/ix.efi", custom.read_bytes())

    def test_unknown_manager_other_esp_and_systemd_boot_leave_grub_alone(self):
        (self.vendor / "grub.cfg").write_bytes(HOOK)
        for uuid, path in ((OTHER, "/efi/ubuntu/grubx64.efi"), (GPT, "/efi/other/start.efi"),
                           (GPT, "/efi/systemd/systemd-bootx64.efi"), ("", "")):
            self.entries["000B"] = (True, uuid, path)
            efi.register_menu(self.esp, self.part, self.order, self.current, self.entries)
        self.assertFalse((self.vendor / "custom.cfg").exists())

    def test_missing_hook_conflict_or_symlink_is_never_overwritten(self):
        config = self.vendor / "grub.cfg"
        custom = self.vendor / "custom.cfg"
        existing = b"menuentry 'ix' { echo existing; }\n"
        custom.write_bytes(existing)
        entry = efi.grub_entry("EB70-AB12")
        for data in (b"# source $prefix/custom.cfg\n", HOOK, HOOK + existing):
            config.write_bytes(data)
            with self.assertRaises(efi.InstallError):
                efi.add_custom(self.vendor, entry)
            self.assertEqual(custom.read_bytes(), existing)
        custom.unlink()
        config.write_bytes(HOOK)
        custom.symlink_to(config)
        with self.assertRaises(efi.InstallError):
            efi.add_custom(self.vendor, entry)
        self.assertEqual(config.read_bytes(), HOOK)

    def test_failed_append_preserves_other_menu_entries(self):
        (self.vendor / "grub.cfg").write_bytes(HOOK)
        path = self.vendor / "custom.cfg"
        old = b"menuentry 'other' { echo other; }\n"
        path.write_bytes(old)
        with patch.object(efi.os, "fsync", side_effect=OSError("disk full")), self.assertRaises(OSError):
            efi.add_custom(self.vendor, efi.grub_entry("EB70-AB12"))
        self.assertEqual(path.read_bytes(), old)

    def test_only_follow_standard_grub_stub_paths(self):
        debian = (f"search.fs_uuid {OTHER} root hd0,gpt2\n"
                  "set prefix=($root)'/boot/grub'\nconfigfile $prefix/grub.cfg\n")
        fedora = (f"search --no-floppy --fs-uuid --set=dev {OTHER}\n"
                  "set prefix=($dev)/grub2\nexport $prefix\nconfigfile $prefix/grub.cfg\n")
        self.assertEqual(efi.grub_stub(debian), (OTHER, "boot/grub"))
        self.assertEqual(efi.grub_stub(fedora), (OTHER, "grub2"))
        for malformed in (debian.replace("/boot/", "/../"), fedora.replace("$dev", "$wrong"),
                          debian.replace("configfile", "malicious\nconfigfile")):
            self.assertIsNone(efi.grub_stub(malformed))


if __name__ == "__main__":
    unittest.main()
