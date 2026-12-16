import contextlib
import io
import runpy
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "libexec"))
from xp_mounts import data_mounts, selected_mounts
from xp_storage import ESP_TYPE, InstallError, Partition, check_boot_directory, live_disks

DESKTOP = "/home/jason/Desktop"
FIRST = "deadbeef-1111-2222-3333-444444444444"
SECOND = "deadbeef-1111-2222-3333-555555555555"


class DataMounts(unittest.TestCase):
    def test_named_by_uuid_independent_of_order_and_location(self):
        first, second = data_mounts([(FIRST.upper(), DESKTOP), (SECOND, "/media/ιχ Archive")])
        self.assertEqual(first.path, DESKTOP)
        self.assertEqual(first.name, f"ix-{FIRST}")
        self.assertEqual(second.fstab_path, r"/media/ιχ\040Archive")
        moved, = data_mounts([(SECOND, "/storage")])
        self.assertEqual(moved.name, second.name)

    def test_invalid_targets(self):
        for path in ("", "/", "home", "/home/../etc", "/home//user", "//home", "/root",
                     "/sys/block", "/boot/EFI", "/dev", "/etc", "/init", "/usr/bin",
                     "/path\tinjection", "/a\nb", r"/foo\040bar", "/#comment"):
            with self.subTest(path=path), self.assertRaises(InstallError):
                data_mounts([(FIRST, path)])

    def test_no_nested_or_duplicate_mounts(self):
        for path in (DESKTOP, "/home", DESKTOP + "/nested"):
            with self.subTest(path=path), self.assertRaises(InstallError):
                data_mounts([(FIRST, DESKTOP), (SECOND, path)])
        with self.assertRaises(InstallError):
            data_mounts([(FIRST, DESKTOP), (FIRST.upper(), "/archive")])
        with self.assertRaises(InstallError):
            data_mounts([(FIRST, DESKTOP)], root_luks=FIRST)
        with self.assertRaises(InstallError):
            data_mounts([("invalid", DESKTOP)])

    @patch("xp_mounts.probe")
    @patch.object(Partition, "read")
    def test_select_only_luks_data_partitions(self, read, probe):
        root = SimpleNamespace(path="/dev/vda2", rdev=2, gpt_type="linux")
        esp = SimpleNamespace(path="/dev/vda1", rdev=1, gpt_type=ESP_TYPE)
        device = "/dev/vda3"
        pairs = [(device, DESKTOP)]
        read.return_value = SimpleNamespace(path=device, rdev=3, gpt_type="linux")
        probe.side_effect = {device: {"TYPE": "crypto_LUKS", "UUID": FIRST},
                             root.path: {"TYPE": "ext4", "UUID": SECOND}}.__getitem__
        self.assertEqual(selected_mounts(pairs, root, esp), data_mounts([(FIRST, DESKTOP)]))
        probe.side_effect = None
        probe.return_value = {"TYPE": "ext4", "UUID": SECOND}
        with self.assertRaises(InstallError):
            selected_mounts(pairs, root, esp)
        for selected in (root, esp):
            read.return_value = selected
            with self.assertRaisesRegex(InstallError, "separate"):
                selected_mounts(pairs, root, esp)


class InstallerWorkspace(unittest.TestCase):
    @patch("xp_storage.mounts")
    def test_exclude_entire_live_usb_even_when_mounted_by_partition(self, mounts):
        with tempfile.TemporaryDirectory() as scratch:
            disk = Path(scratch)
            part = disk / "sda3"
            part.mkdir()
            (part / "partition").write_text("3")
            mounts.return_value = [SimpleNamespace(device=str(part), fstype="hfsplus",
                                                    path=Path("/run/live/medium"))]
            self.assertEqual(live_disks(), {disk})

    def test_conflicting_menu_entry_stops_install_before_format(self):
        with tempfile.TemporaryDirectory() as scratch:
            esp = Path(scratch)
            entry = esp / "loader/entries/ix.conf"
            entry.parent.mkdir(parents=True)
            entry.write_text("title Another operating system\n")
            with self.assertRaises(InstallError):
                check_boot_directory(esp)
            self.assertEqual(entry.read_text(), "title Another operating system\n")

    def test_never_recurses_into_a_busy_mount_point(self):
        workspace = runpy.run_path(str(REPO / "bin/xp-tui"))["workspace"]
        with tempfile.TemporaryDirectory() as scratch, patch.object(tempfile, "tempdir", scratch):
            with workspace() as work:
                (work / "crypt-initrd").touch()
            self.assertFalse(work.exists())
            with contextlib.redirect_stderr(io.StringIO()), workspace() as work:
                other_loader = work / "esp" / "other.efi"
                other_loader.write_text("preserve")
            self.assertEqual(other_loader.read_text(), "preserve")


if __name__ == "__main__":
    unittest.main()
