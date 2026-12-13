"""Recheck available disks before Calamares begins partitioning."""
import os
import subprocess


def pretty_name():
    return "Check that the disks are still inactive"


def run():
    result = subprocess.run([os.environ["XP_CALAMARES_SCOPE"], "--verify"],
                            capture_output=True, text=True, check=False)
    if result.returncode:
        return ("Disk state changed", (result.stderr or result.stdout).strip())
    return None
