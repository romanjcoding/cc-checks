import json
import os
import unittest

from cc_checks import doni_output_rules as rules
from cc_checks import doni_tables, gather
from tests.fake_machine import RECORD, FakeMachine, record


class LocalRecordTest(FakeMachine):
    def local(self):
        return rules.node_from_facts(gather.gather(), record=RECORD)

    def test_matches_the_record_exactly_as_root(self):
        # The fake machine is built to match RECORD, except what doni leaves
        # out: ports without link, and the USB stick is listed (doni lists any sdX).
        local = self.local()
        expected = record()
        expected["storage_devices"].append(
            {"device": "sdc", "humanized_size": "16 GB", "media_type": "SSD", "model": "Flash Disk",
             "serial": "0401abcd", "size": 16000000000})
        expected["storage_devices"].sort(key=lambda d: d.get("wwn") or d.get("serial"))
        expected["storage_devices"][-1]["vendor"] = "Marvell Technology Group Ltd."  # nvme, unknown to doni
        expected["network_adapters"][2]["rate"] = 100000000000  # the port's real top speed
        self.assertEqual(rules.dumps(local), rules.dumps(expected))

    def test_format_is_the_reference_repository_format(self):
        text = rules.dumps(self.local())
        self.assertTrue(text.startswith('{\n  "architecture": {\n    "platform_type"'))
        self.assertFalse(text.endswith("\n"))  # the repository files have no final newline
        self.assertEqual(json.loads(text)["type"], "node")

    def test_scheduling_fields_come_from_the_record(self):
        local = self.local()
        self.assertEqual((local["node_name"], local["node_type"], local["placement"]),
                         ("nc35", "gpu_rtx_6000", {"node": "3", "rack": "4"}))
        alone = rules.node_from_facts(gather.gather(), uid="abc")
        self.assertEqual(alone["uid"], "abc")
        self.assertNotIn("node_name", alone)


class WithoutRootTest(FakeMachine):
    root_user = False

    def setUp(self):
        super().setUp()
        os.remove(self.root + "/sys/class/dmi/id/product_serial")  # unreadable without root

    def test_approximate_sources(self):
        local = rules.node_from_facts(gather.gather())
        self.assertEqual(local["architecture"], {"platform_type": "x86_64", "smp_size": 2, "smt_size": 48})
        self.assertEqual(local["main_memory"]["ram_size"], 192 * 2**30)  # online memory blocks
        self.assertEqual(local["processor"]["clock_speed"], 2600000000)  # from "@ 2.60GHz"
        self.assertNotIn("serial", local["chassis"])
        self.assertEqual(local["storage_devices"][1]["rev"], "GD53")  # sda: the kernel's 4 characters


class RulesTest(unittest.TestCase):
    def test_cache_rounding_matches_doni(self):
        # Ice Lake: 48 KiB per core, but lscpu prints the total as "3.8 MiB (80 instances)".
        self.assertEqual(rules.lscpu_caches("L1d:  3.8 MiB (80 instances)"), {"cache_l1d": 49807})
        self.assertEqual(rules.lscpu_caches("L1d cache:  96 KiB (2 instances)\nL3 cache: 504 MiB (1 instance)"),
                         {"cache_l1d": 49152, "cache_l3": 504 * 2**20})
        self.assertEqual(rules.exact_caches({"cache_l1d": "48K", "cache_l3": "60M"}),
                         {"cache_l1d": 49152, "cache_l3": 60 * 2**20})

    def test_network_adapter(self):
        port = {"name": "ib0", "mac": "80:00:02:08:fe:80:00:00:00:00:00:00:b8:59:9f:03:00:1c:8a:b4",
                "interface": "InfiniBand", "driver": "mlx5_core[ib_ipoib]", "vendor": "Mellanox Technologies",
                "model": "MT28908 Family [ConnectX-6]", "link": True, "max_supported_mbps": None,
                "speed_mbps": None}
        self.assertEqual(rules.network_adapter(port), {
            "device": "ib0", "driver": "mlx5_core[ib_ipoib]", "enabled": True, "interface": "InfiniBand",
            "mac": "b8:59:9f:03:00:1c:8a:b4", "model": "MT28908 Family [ConnectX-6]", "vendor": "Mellanox"})
        down = dict(port, link=None)
        self.assertEqual(rules.network_adapters([down, dict(port, virtual_function=True)]), [])

    def test_storage_device(self):
        disk = {"name": "nvme0n1", "size_bytes": 960197124096, "model": "Dell Ent NVMe P5600 MU U.2 1.6TB",
                "rev": "1.2.0", "firmware": None, "serial": "PHAB1234", "wwn": "eui.01000000000000005cd2e4f1",
                "rotational": False, "by_path": "/dev/disk/by-path/pci-0000:c3:00.0-nvme-1", "vendor_raw": None,
                "controller_vendor": "Intel Corporation"}
        self.assertEqual(rules.storage_device(disk), {
            "device": "nvme0n1", "humanized_size": "960 GB", "interface": "PCIe", "media_type": "SSD",
            "model": "Dell Ent NVMe P5600 MU U.2 1.6TB", "rev": "1.2.0", "serial": "PHAB1234",
            "size": 960000000000, "vendor": "Intel", "wwn": "eui.01000000000000005cd2e4f1"})

    def test_gpu_and_fpga(self):
        gh200 = {"slot": "0009:01:00.0", "class": "030200", "vendor_id": "10de", "device_id": "2342",
                 "vendor_name": "NVIDIA Corporation", "device_name": "GH100 [GH200 120GB / 480GB]"}
        bmc = {"slot": "0002:01:00.0", "class": "030000", "vendor_id": "1a03", "device_id": "2000",
               "vendor_name": "ASPEED Technology, Inc.", "device_name": "ASPEED Graphics Family"}
        self.assertEqual(rules.gpu([bmc, gh200]), {"gpu": True, "gpu_count": 1, "gpu_model": "GH200 96GB HBM3",
                                                   "gpu_vendor": "NVIDIA"})
        self.assertEqual(rules.gpu([bmc]), {"gpu": False})
        u280 = {"slot": "0000:3b:00.0", "class": "120000", "vendor_id": "10ee", "device_id": "500c",
                "vendor_name": "Xilinx Corporation", "device_name": "Alveo U280"}
        self.assertEqual(rules.fpga([u280]), {"board_model": "Alveo U280", "board_vendor": "Xilinx"})
        self.assertIsNone(rules.fpga([bmc]))

    def test_chassis_and_bios(self):
        firmware = {"bios_vendor": "American Megatrends International, LLC.", "bios_version": "1.3",
                    "bios_date": "005/17/2018", "sys_vendor": "Supermicro", "product_name": "AS -3015MR-H10TNR",
                    "product_serial": None}
        self.assertEqual(rules.bios(firmware), {"release_date": "2018-05-17", "vendor": "AMI", "version": "1.3"})
        self.assertEqual(rules.chassis(firmware), {"name": "AS-3015MR-H10TNR"})  # doni drops unknown makers


class TablesTest(unittest.TestCase):
    def test_manufacturer(self):
        for raw, canonical in (("Intel Corporation", "Intel"), ("SEAGATE", "Seagate"), ("Dell Inc.", "Dell"),
                               ("Advanced Micro Devices, Inc. [AMD/ATI]", "AMD"), ("SK hynix", "SK Hynix"),
                               ("KIOXIA Corporation", "Kioxia"), ("GenuineIntel", "Intel")):
            self.assertEqual(doni_tables.manufacturer(raw), canonical, raw)
        self.assertIsNone(doni_tables.manufacturer("Supermicro"))
        self.assertIsNone(doni_tables.manufacturer(""))

    def test_chassis_model(self):
        self.assertEqual(doni_tables.chassis_model("FX700"), "PowerEdge FX700")
        self.assertEqual(doni_tables.chassis_model("PowerEdge R630 (SKU=NotProvided;ModelName=PowerEdge R630)"),
                         "PowerEdge R630")
        self.assertIsNone(doni_tables.chassis_model("Unknown Box"))

    def test_bios_date(self):
        self.assertEqual(doni_tables.bios_date("004/21/2021"), "2021-04-21")
        self.assertEqual(doni_tables.bios_date("Jan 13 2022"), "2022-01-13")
        self.assertIsNone(doni_tables.bios_date("soon"))

    def test_record_mac(self):
        self.assertEqual(doni_tables.record_mac("24:6E:96:7E:24:86"), "24:6e:96:7e:24:86")
        self.assertEqual(doni_tables.record_mac("80:00:02:08:fe:80:00:00:00:00:00:00:b8:59:9f:03:00:1c:8a:b4"),
                         "b8:59:9f:03:00:1c:8a:b4")
