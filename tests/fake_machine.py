"""A fake Dell GPU node for the tests: a /sys, /dev, /proc and /run tree plus canned tool output.

It includes the awkward cases on purpose: a port that is down, one that is up
without link, a bond slave with a borrowed MAC, an InfiniBand port, an SR-IOV
virtual function, a Docker bridge, an empty virtual CD drive, a USB stick,
an NVMe drive and BMC video that must not count as a GPU.
"""

import copy
import json
import os
import tempfile
import unittest
from unittest import mock

from cc_checks import gather, system

ETHTOOL_10G = """Settings for {dev}:
\tSupported ports: [ FIBRE ]
\tSupported link modes:   1000baseT/Full
\t                        10000baseT/Full
\tSupported pause frame use: Symmetric
\tSupports auto-negotiation: Yes
\tAdvertised link modes:  10000baseT/Full
\tSpeed: 10000Mb/s
\tDuplex: Full
\tLink detected: yes
"""
ETHTOOL_100G = """Settings for {dev}:
\tSupported ports: [ Backplane ]
\tSupported link modes:   1000baseKX/Full
\t                        25000baseCR/Full
\t                        56000baseKR4/Full
\t                        100000baseKR4/Full
\tSupported pause frame use: Symmetric
\tSpeed: Unknown!
"""
DRIVERS = {"eno1": "i40e", "eno2": "i40e", "eno3": "igb", "eno4": "igb",
           "ib0": "mlx5_core[ib_ipoib]", "eno1v0": "iavf"}
LSPCI = """Slot:\t0000:18:00.0
Class:\tEthernet controller
Vendor:\tIntel Corporation
Device:\tEthernet Controller X710 for 10GbE SFP+
SVendor:\tDell
Rev:\t02

Slot:\t0000:18:00.1
Class:\tEthernet controller
Vendor:\tIntel Corporation
Device:\tEthernet Controller X710 for 10GbE SFP+

Slot:\t0000:01:00.1
Class:\tEthernet controller
Vendor:\tIntel Corporation
Device:\tI350 Gigabit Network Connection

Slot:\t0000:af:00.0
Class:\t3D controller
Vendor:\tNVIDIA Corporation
Device:\tTU102GL [Quadro RTX 6000/8000]

Slot:\t0000:03:00.0
Class:\tVGA compatible controller
Vendor:\tMatrox Electronics Systems Ltd.
Device:\tIntegrated Matrox G200eW3 Graphics Controller

Slot:\t0000:3b:00.0
Class:\tNon-Volatile memory controller
Vendor:\tMarvell Technology Group Ltd.
Device:\tDevice 2241
"""
LSBLK = {
    "blockdevices": [
        {"name": "sda", "serial": "S3BSNX0J800427", "wwn": "0x5002538c40778230", "tran": "sas"},
        {"name": "sdc", "serial": "0401abcd", "wwn": None, "tran": "usb"},
        {"name": "nvme0n1", "serial": "CN0WW56VFCP003BU01C4", "wwn": "eui.005043f20e000001", "tran": "nvme"},
    ]
}
LSCPU = """Architecture:                         x86_64
Model name:                           Intel(R) Xeon(R) Gold 6126 CPU @ 2.60GHz
Caches (sum of all):
  L1d:                                768 KiB (24 instances)
  L1i:                                768 KiB (24 instances)
  L2:                                 24 MiB (24 instances)
  L3:                                 38.5 MiB (2 instances)
"""
DMI_PROCESSOR = """# dmidecode 3.5
Getting SMBIOS data from sysfs.

Handle 0x0400, DMI type 4, 48 bytes
Processor Information
\tSocket Designation: CPU1
\tManufacturer: Intel
\tVersion: Intel(R) Xeon(R) Gold 6126 CPU @ 2.60GHz
\tCurrent Speed: 2600 MHz
\tStatus: Populated, Enabled
\tCore Count: 12
\tThread Count: 24

Handle 0x0401, DMI type 4, 48 bytes
Processor Information
\tSocket Designation: CPU2
\tManufacturer: Intel
\tVersion: Intel(R) Xeon(R) Gold 6126 CPU @ 2.60GHz
\tCurrent Speed: 2600 MHz
\tStatus: Populated, Enabled
\tCore Count: 12
\tThread Count: 24
"""
DMI_MEMORY = "# dmidecode 3.5\n" + "".join(
    "\nHandle 0x11%02x, DMI type 17, 84 bytes\nMemory Device\n\tSize: %s\n\tLocator: %s\n\tType: DDR4\n"
    % (i, "16 GB" if i < 12 else "No Module Installed", "A%d" % i) for i in range(24))
PERMANENT = {
    "eno1": "24:6e:96:7e:24:86",
    "eno2": "24:6e:96:7e:24:88",
    "eno4": "24:6e:96:7e:24:a7",
}


def fake_run(command):
    tool, args = os.path.basename(command[0]), command[1:]
    if tool == "lspci":
        return LSPCI
    if tool == "lsblk":
        return json.dumps(LSBLK)
    if tool == "ethtool" and args[0] == "-P":
        return "Permanent address: %s\n" % PERMANENT.get(args[1], "00:00:00:00:00:00")
    if tool == "ethtool" and args[0] == "-i":
        return "driver: %s\nversion: 6.8.0\n" % DRIVERS.get(args[1], "")
    if tool == "ethtool":
        return (ETHTOOL_100G if args[0] == "ib0" else ETHTOOL_10G).format(dev=args[0])
    if tool == "lscpu":
        return LSCPU
    if tool == "dmidecode":
        return DMI_PROCESSOR if args[-1] == "processor" else DMI_MEMORY
    if tool == "smartctl":
        return "Device Model:     MZ7KM240HMHQ0D3\nFirmware Version: GD53\n" if args[-1] == "/dev/sda" else ""
    return ""


ALL_TOOLS = {name: "/fake/" + name for name, _package, _use in gather.TOOLS}

# The record the fake machine should match.
RECORD = {
    "type": "node",
    "uid": "03129bbe-330c-4591-bc17-96d7e15d3e74",
    "node_name": "nc35",
    "node_type": "gpu_rtx_6000",
    "architecture": {"platform_type": "x86_64", "smp_size": 2, "smt_size": 48},
    "bios": {"release_date": "2024-08-09", "vendor": "Dell", "version": "2.22.1"},
    "boot_mode": "uefi",
    "chassis": {"manufacturer": "Dell", "name": "PowerEdge R740", "serial": "9YPX7M2"},
    "gpu": {"gpu": True, "gpu_count": 1, "gpu_model": "TU102GL [Quadro RTX 6000/8000]", "gpu_vendor": "NVIDIA"},
    "infiniband": True,
    "main_memory": {"humanized_ram_size": "192 GiB", "ram_size": 206158430208},
    "monitoring": {"wattmeter": False},
    "placement": {"node": "3", "rack": "4"},
    "processor": {"cache_l1d": 32768, "cache_l1i": 32768, "cache_l2": 1048576, "cache_l3": 20185088,
                  "clock_speed": 2600000000, "instruction_set": "x86_64",
                  "model": "Intel(R) Xeon(R) Gold 6126 CPU @ 2.60GHz", "vendor": "Intel"},
    "network_adapters": [
        {"device": "eno1", "driver": "i40e", "enabled": True, "interface": "Ethernet",
         "mac": "24:6e:96:7e:24:86", "model": "Ethernet Controller X710 for 10GbE SFP+",
         "rate": 10000000000, "vendor": "Intel"},
        {"device": "eno4", "driver": "igb", "enabled": True, "interface": "Ethernet",
         "mac": "24:6e:96:7e:24:a7", "model": "I350 Gigabit Network Connection",
         "rate": 10000000000, "vendor": "Intel"},
        {"device": "ib0", "driver": "mlx5_core[ib_ipoib]", "enabled": True, "interface": "InfiniBand",
         "mac": "b8:59:9f:03:00:1c:8a:b4", "rate": 40000000000},
    ],
    "storage_devices": [
        {"device": "sda", "humanized_size": "240 GB", "interface": "SAS", "media_type": "SSD",
         "model": "MZ7KM240HMHQ0D3", "rev": "GD53", "serial": "S3BSNX0J800427",
         "size": 240000000000, "wwn": "0x5002538c40778230"},
        {"device": "nvme0n1", "humanized_size": "480 GB", "interface": "PCIe", "media_type": "SSD",
         "model": "Dell BOSS-N1", "rev": "11131069", "serial": "CN0WW56VFCP003BU01C4",
         "size": 480000000000, "wwn": "eui.005043f20e000001"},
    ],
    "supported_job_types": {"besteffort": False, "deploy": True, "virtual": "ivt"},
}


def record(**changes):
    """A deep copy of RECORD with some top-level fields replaced."""
    copied = copy.deepcopy(RECORD)
    copied.update(copy.deepcopy(changes))
    return copied


class FakeMachine(unittest.TestCase):
    """Builds the fake tree and points cc_checks.system at it."""

    root_user = True

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = self.tmp.name
        saved = (system.ROOT, system.run, system.find_tools, system.is_root)
        system.ROOT, system.run = self.root, fake_run
        system.find_tools = lambda names: dict(ALL_TOOLS)
        system.is_root = lambda: self.root_user
        self.addCleanup(self._restore, saved)
        machine = mock.patch("platform.machine", return_value="x86_64")  # tests also run on ARM laptops
        machine.start()
        self.addCleanup(machine.stop)
        self.build()

    @staticmethod
    def _restore(saved):
        system.ROOT, system.run, system.find_tools, system.is_root = saved

    def write(self, path, text=""):
        full = self.root + path
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "w") as handle:
            handle.write(text + "\n")

    def link(self, path, target):
        full = self.root + path
        os.makedirs(os.path.dirname(full), exist_ok=True)
        os.symlink(target, full)

    def pci_device(self, slot, vendor, device, driver=None, pci_class="0x020000", revision="0x02"):
        base = "/sys/devices/pci0000:17/" + slot
        self.write(base + "/vendor", vendor)
        self.write(base + "/device", device)
        self.write(base + "/class", pci_class)
        self.write(base + "/revision", revision)
        self.link("/sys/bus/pci/devices/" + slot, "../../../devices/pci0000:17/" + slot)
        self.link(base + "/subsystem", "../../../bus/pci")
        os.makedirs(self.root + "/sys/bus/pci/drivers/" + (driver or "none"), exist_ok=True)
        if driver:
            self.link(base + "/driver", "../../../bus/pci/drivers/" + driver)
        return "../../../devices/pci0000:17/" + slot

    def port(self, name, mac, device, flags="0x1003", carrier="1", speed="10000", link_type="1", assign="0"):
        base = "/sys/class/net/" + name
        self.write(base + "/address", mac)
        self.write(base + "/flags", flags)
        self.write(base + "/type", link_type)
        self.write(base + "/addr_assign_type", assign)
        if carrier is not None:  # the kernel refuses this read while the interface is down
            self.write(base + "/carrier", carrier)
            self.write(base + "/speed", speed)
        if device:
            self.link(base + "/device", device)

    def build(self):
        x710_0 = self.pci_device("0000:18:00.0", "0x8086", "0x1572", "i40e")
        x710_1 = self.pci_device("0000:18:00.1", "0x8086", "0x1572", "i40e")
        i350 = self.pci_device("0000:01:00.0", "0x8086", "0x1521", "igb")
        i350_1 = self.pci_device("0000:01:00.1", "0x8086", "0x1521", "igb")
        cx6 = self.pci_device("0000:5e:00.0", "0x15b3", "0x101b", "mlx5_core", "0x020700")
        vf = self.pci_device("0000:18:02.0", "0x8086", "0x154c", "iavf")
        self.link("/sys/devices/pci0000:17/0000:18:02.0/physfn", "../0000:18:00.0")

        self.port("eno1", "24:6e:96:7e:24:86", x710_0)
        self.port("eno2", "24:6e:96:7e:24:88", x710_1, flags="0x1002", carrier=None)  # down
        self.port("eno3", "24:6e:96:7e:24:a6", i350, carrier="0", speed="-1")  # up, no link
        # A bond slave: its current MAC was taken from the bond.
        self.port("eno4", "24:6e:96:7e:24:86", i350_1, assign="2")
        self.write("/sys/class/net/eno4/bonding_slave/perm_hwaddr", "24:6e:96:7e:24:a7")
        self.port("ib0", "80:00:02:08:fe:80:00:00:00:00:00:00:b8:59:9f:03:00:1c:8a:b4", cx6, link_type="32")
        self.port("eno1v0", "02:00:00:00:00:01", vf)
        self.port("docker0", "02:42:aa:bb:cc:dd", None)  # software bridge: no device link
        self.port("lo", "00:00:00:00:00:00", None, link_type="772")

        self.write("/sys/block/sda/size", str(240057409536 // 512))
        self.write("/sys/block/sda/dev", "8:0")
        self.write("/sys/block/sda/removable", "0")
        self.write("/sys/block/sda/queue/rotational", "0")
        self.write("/sys/block/sda/device/model", "MZ7KM240HMHQ0D3 ")
        self.write("/sys/block/sda/device/vendor", "ATA     ")
        self.write("/sys/block/sda/device/rev", "GD53")
        self.write("/sys/block/sda/device/wwid", "naa.5002538c40778230")
        self.write("/run/udev/data/b8:0", "S:disk/by-id/wwn-0x5002538c40778230\n"
                   "E:ID_WWN=0x5002538c40778230\nE:ID_SERIAL_SHORT=S3BSNX0J800427\n"
                   "E:ID_PATH=pci-0000:86:00.0-scsi-0:0:0:0")
        self.link("/dev/disk/by-path/pci-0000:86:00.0-scsi-0:0:0:0", "../../sda")
        self.link("/dev/disk/by-path/pci-0000:86:00.0-scsi-0:0:0:0-part1", "../../sda1")

        self.write("/sys/block/sdb/size", "0")  # empty virtual media drive
        self.write("/sys/block/sdc/size", str(16 * 10**9 // 512))  # USB stick
        self.write("/sys/block/sdc/dev", "8:32")
        self.write("/sys/block/sdc/removable", "1")
        self.write("/sys/block/sdc/device/model", "Flash Disk")
        self.write("/sys/block/loop0/size", "2048")
        self.write("/sys/block/md0/size", "2048")

        controller = self.pci_device("0000:3b:00.0", "0x1b4b", "0x2241", "nvme", "0x010802")
        self.pci_device("0000:af:00.0", "0x10de", "0x1e30", "nvidia", "0x030200")
        self.pci_device("0000:03:00.0", "0x102b", "0x0536", "mgag200", "0x030000")  # BMC video, not a GPU
        self.write("/sys/class/infiniband/mlx5_0/ports/1/link_layer", "InfiniBand")
        self.write("/sys/class/infiniband/mlx5_0/ports/1/state", "4: ACTIVE")
        self.write("/sys/class/infiniband/mlx5_0/ports/1/rate", "100 Gb/sec (4X EDR)")

        for cpu in range(48):
            self.write("/sys/devices/system/cpu/cpu%d/topology/physical_package_id" % cpu, str(cpu // 24))
        for index, (level, kind, size) in enumerate(
                [("1", "Data", "32K"), ("1", "Instruction", "32K"), ("2", "Unified", "1024K"),
                 ("3", "Unified", "19712K")]):
            base = "/sys/devices/system/cpu/cpu0/cache/index%d/" % index
            self.write(base + "level", level)
            self.write(base + "type", kind)
            self.write(base + "size", size)
        self.write("/sys/devices/system/cpu/present", "0-47")
        self.write("/sys/devices/system/cpu/online", "0-47")
        self.write("/sys/devices/system/cpu/smt/control", "on")
        self.write("/proc/cpuinfo", "processor\t: 0\nvendor_id\t: GenuineIntel\n"
                   "model name\t: Intel(R) Xeon(R) Gold 6126 CPU @ 2.60GHz\n")
        self.write("/proc/cmdline", "BOOT_IMAGE=/vmlinuz root=UUID=x ro")
        self.write("/sys/devices/system/memory/block_size_bytes", "80000000")  # 2 GiB blocks
        for block in range(96):
            self.write("/sys/devices/system/memory/memory%d/online" % block, "1")
        self.write("/proc/meminfo", "MemTotal:       196413840 kB")

        for name, value in (("bios_vendor", "Dell Inc."), ("bios_version", "2.22.1"), ("bios_date", "08/09/2024"),
                            ("sys_vendor", "Dell Inc."), ("product_name", "PowerEdge R740"),
                            ("product_serial", "9YPX7M2")):
            self.write("/sys/class/dmi/id/" + name, value)
        os.makedirs(self.root + "/sys/firmware/efi")
        self.write("/sys/block/nvme0n1/size", str(480103981056 // 512))
        self.write("/sys/block/nvme0n1/dev", "259:0")
        self.write("/sys/block/nvme0n1/queue/rotational", "0")
        self.write("/sys/block/nvme0n1/wwid", "eui.005043f20e000001")
        self.write("/sys/block/nvme0n1/device/model", "Dell BOSS-N1")
        self.write("/sys/block/nvme0n1/device/serial", "CN0WW56VFCP003BU01C4")
        self.write("/sys/block/nvme0n1/device/firmware_rev", "11131069")
        self.link("/sys/block/nvme0n1/device/device", "../../../" + controller[9:])
        self.link("/dev/disk/by-path/pci-0000:3b:00.0-nvme-1", "../../nvme0n1")
