"""Reading files and running commands on the machine being checked.

Every read of /sys, /proc, /dev and /run goes through this module, prefixed
with ROOT. The tests point ROOT at a folder holding a fake tree and replace
run(), so the gathering code runs unchanged against canned hardware.
"""

import os
import shutil
import subprocess

ROOT = ""


def read(path):
    """Contents of a file, stripped, or None if it cannot be read."""
    try:
        with open(ROOT + path, errors="replace") as handle:
            return handle.read().strip()
    except OSError:
        return None


def read_bytes(path, size):
    """The first size bytes of a file, or None if it cannot be read."""
    try:
        with open(ROOT + path, "rb") as handle:
            return handle.read(size)
    except OSError:
        return None


def listdir(path):
    """Sorted entries of a folder, or [] if it cannot be listed."""
    try:
        return sorted(os.listdir(ROOT + path))
    except OSError:
        return []


def exists(path):
    return os.path.exists(ROOT + path)


def isdir(path):
    return os.path.isdir(ROOT + path)


def link_name(path):
    """Last part of where a symlink points, such as a driver or PCI slot name."""
    return os.path.basename(os.path.realpath(ROOT + path))


def run(command):
    """Standard output of a command, or "" if it is missing, fails to start or hangs."""
    try:
        done = subprocess.run(
            command,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=30,
            env=dict(os.environ, LC_ALL="C"),  # fixed English output and number format
            universal_newlines=True,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    return done.stdout


def find_tools(names):
    """Command name -> full path, or None when it is not installed."""
    # sbin folders are often missing from a normal user's PATH.
    search = os.pathsep.join([os.environ.get("PATH", ""), "/usr/local/sbin", "/usr/sbin", "/sbin"])
    return {name: shutil.which(name, path=search) for name in names}


def is_root():
    return os.geteuid() == 0


def to_int(text):
    try:
        return int(text)
    except (TypeError, ValueError):
        return None
