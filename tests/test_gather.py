import unittest

from cc_checks import gather
from tests.fake_machine import ALL_TOOLS, ETHTOOL_10G, ETHTOOL_100G, FakeMachine


class NetworkTest(FakeMachine):
    def ports(self, tools=ALL_TOOLS):
        return {p["name"]: p for p in gather.gather_network(tools, gather.lspci_names(tools))}

    def test_software_interfaces_are_skipped(self):
        self.assertEqual(sorted(self.ports()), ["eno1", "eno1v0", "eno2", "eno3", "eno4", "ib0"])

    def test_port_fields(self):
        eno1 = self.ports()["eno1"]
        self.assertEqual(eno1["mac"], "24:6e:96:7e:24:86")
        self.assertEqual((eno1["driver"], eno1["bus"], eno1["pci_slot"]), ("i40e", "pci", "0000:18:00.0"))
        self.assertEqual((eno1["vendor"], eno1["model"]),
                         ("Intel Corporation", "Ethernet Controller X710 for 10GbE SFP+"))
        self.assertEqual((eno1["link"], eno1["speed_mbps"], eno1["max_supported_mbps"]), (True, 10000, 10000))

    def test_link_is_unknown_when_interface_is_down(self):
        ports = self.ports()
        self.assertIsNone(ports["eno2"]["link"])
        self.assertIs(ports["eno3"]["link"], False)
        self.assertIsNone(ports["eno3"]["speed_mbps"])

    def test_permanent_mac_of_a_bond_slave(self):
        self.assertEqual(self.ports()["eno4"]["mac"], "24:6e:96:7e:24:a7")
        eno4 = self.ports(dict(ALL_TOOLS, ethtool=None))["eno4"]
        self.assertEqual(eno4["mac"], "24:6e:96:7e:24:a7")  # from bonding_slave/perm_hwaddr
        self.assertIsNone(eno4["max_supported_mbps"])
        self.assertEqual(eno4["driver"], "igb")  # from /sys when ethtool is missing

    def test_infiniband_port(self):
        ib0 = self.ports()["ib0"]
        self.assertEqual((ib0["interface"], ib0["driver"]), ("InfiniBand", "mlx5_core[ib_ipoib]"))
        self.assertEqual(ib0["max_supported_mbps"], 100000)
        self.assertEqual(gather.gather_infiniband()[0]["link_layer"], "InfiniBand")

    def test_virtual_function(self):
        self.assertTrue(self.ports()["eno1v0"]["virtual_function"])


class DiskTest(FakeMachine):
    def disks(self, is_root=True):
        return {d["name"]: d for d in gather.gather_disks(ALL_TOOLS, gather.lspci_names(ALL_TOOLS), is_root)}

    def test_which_disks(self):
        self.assertEqual(sorted(self.disks()), ["nvme0n1", "sda", "sdc"])  # sdb empty; loop0, md0 not disks

    def test_sata_disk(self):
        sda = self.disks()["sda"]
        self.assertEqual((sda["size_bytes"], sda["model"], sda["rev"], sda["firmware"]),
                         (240057409536, "MZ7KM240HMHQ0D3", "GD53", "GD53"))
        self.assertEqual((sda["serial"], sda["wwn"]), ("S3BSNX0J800427", "0x5002538c40778230"))
        self.assertEqual(sda["ids"], ["5002538c40778230", "s3bsnx0j800427"])
        self.assertEqual(sda["by_path"], "/dev/disk/by-path/pci-0000:86:00.0-scsi-0:0:0:0")
        self.assertEqual((sda["vendor_raw"], sda["transport"]), ("ATA", "sas"))

    def test_nvme_disk(self):
        nvme = self.disks()["nvme0n1"]
        self.assertEqual((nvme["rev"], nvme["controller_vendor"]), ("11131069", "Marvell Technology Group Ltd."))
        self.assertIn("005043f20e000001", nvme["ids"])

    def test_usb_stick_is_removable(self):
        self.assertTrue(self.disks()["sdc"]["removable"])

    def test_smartctl_needs_root(self):
        self.assertIsNone(self.disks(is_root=False)["sda"]["firmware"])


class CpuMemoryTest(FakeMachine):
    def test_cpu_as_root(self):
        cpu = gather.gather_cpu(ALL_TOOLS, True)
        self.assertEqual((cpu["packages"], cpu["present"], cpu["online"]), (2, 48, 48))
        self.assertEqual(len(cpu["dmi_sockets"]), 2)
        self.assertEqual(cpu["dmi_sockets"][0]["current_speed_hz"], 2600000000)
        self.assertEqual(cpu["caches_sys"]["cache_l3"], "19712K")
        self.assertIn("38.5 MiB (2 instances)", cpu["lscpu"])
        self.assertEqual(cpu["vendor_id"], "GenuineIntel")

    def test_cpu_without_root(self):
        self.assertEqual(gather.gather_cpu(ALL_TOOLS, False)["dmi_sockets"], [])

    def test_memory(self):
        memory = gather.gather_memory(ALL_TOOLS, True)
        self.assertEqual(memory["dmi_total"], 192 * 2**30)
        self.assertEqual(len(memory["dimms"]), 12)  # empty slots are skipped
        self.assertEqual(memory["online_bytes"], 192 * 2**30)
        self.assertIsNone(gather.gather_memory(ALL_TOOLS, False)["dmi_total"])


class PciFirmwareTest(FakeMachine):
    def test_pci(self):
        pci = {d["slot"]: d for d in gather.gather_pci(gather.lspci_names(ALL_TOOLS))}
        gpu = pci["0000:af:00.0"]
        self.assertEqual((gpu["class"], gpu["vendor_id"], gpu["device_id"]), ("030200", "10de", "1e30"))
        self.assertEqual(gpu["device_name"], "TU102GL [Quadro RTX 6000/8000]")
        self.assertTrue(pci["0000:18:02.0"]["virtual_function"])

    def test_firmware(self):
        firmware = gather.gather_firmware()
        self.assertEqual((firmware["boot_mode"], firmware["bios_date"]), ("uefi", "08/09/2024"))

    def test_whole_gather_is_marked_as_facts(self):
        facts = gather.gather()
        self.assertTrue(gather.is_facts(facts))
        self.assertTrue(facts["is_root"])


class ParseTest(unittest.TestCase):
    def test_max_supported_mbps(self):
        self.assertEqual(gather.max_supported_mbps(ETHTOOL_10G), 10000)
        self.assertEqual(gather.max_supported_mbps(ETHTOOL_100G), 100000)
        self.assertIsNone(gather.max_supported_mbps("Settings for x:\n\tSupported link modes:   Not reported\n"))
        self.assertIsNone(gather.max_supported_mbps(""))

    def test_norm_id(self):
        for text in ("0x5002538C40778230", "wwn-0x5002538c40778230", "naa.5002538c40778230"):
            self.assertEqual(gather.norm_id(text), "5002538c40778230")
        self.assertEqual(gather.norm_id(None), "")

    def test_small_parsers(self):
        self.assertEqual(gather.parse_cpu_list("0-63,128-191"), 128)
        self.assertEqual(gather.parse_cpu_list("0"), 1)
        self.assertEqual(gather.dmi_size_bytes("16 GB"), 16 * 2**30)
        self.assertEqual(gather.dmi_size_bytes("16384 MB"), 16 * 2**30)
        self.assertIsNone(gather.dmi_size_bytes("No Module Installed"))
        self.assertEqual(gather.dmi_speed_hz("2600 MHz"), 2600000000)
