import copy
import unittest

from cc_checks import compare as cmp
from cc_checks import doni_output_rules as rules
from cc_checks import gather
from tests.fake_machine import RECORD, FakeMachine, record

DIFF, NOTE, OK = cmp.DIFF, cmp.NOTE, cmp.OK


def levels(section, field=None):
    """{item id: level}, or {item id: level of one field} when a field is named."""
    out = {}
    for entry in section["items"]:
        if field is None:
            out[entry["id"]] = entry["level"]
        for found in entry["findings"]:
            if found["field"] == field:
                out[entry["id"]] = found["level"]
    return out


def field_levels(findings, field):
    return [f["level"] for f in findings if f["field"] == field]


class WholeMachineTest(FakeMachine):
    """The fake machine against the record it was built to match."""

    def check(self, facts):
        local = rules.node_from_facts(facts, record=RECORD)
        return cmp.compare(RECORD, local, facts)

    def test_no_diff_as_root(self):
        result = self.check(gather.gather())
        self.assertEqual(result["counts"][DIFF], 0, result)
        for name in ("architecture", "processor", "main_memory", "gpu", "infiniband", "bios", "chassis",
                     "boot_mode"):
            self.assertEqual(result["sections"][name]["items"][0]["level"], OK, name)

    def test_expected_notes(self):
        result = self.check(gather.gather())
        network = levels(result["sections"]["network_adapters"])
        self.assertEqual(network["24:6e:96:7e:24:86"], OK)
        self.assertEqual(network["b8:59:9f:03:00:1c:8a:b4"], NOTE)  # 40 Gb/s is the lshw cap
        self.assertEqual(network["24:6e:96:7e:24:88"], NOTE)  # unrecorded port, interface down
        self.assertEqual(network["24:6e:96:7e:24:a6"], NOTE)  # unrecorded port, no link
        self.assertEqual(result["sections"]["network_adapters"]["notes"], ["1 SR-IOV virtual function(s) ignored"])
        self.assertEqual(levels(result["sections"]["storage_devices"])["0401abcd"], NOTE)  # USB stick

    def test_no_diff_without_root(self):
        facts = gather.gather()
        facts["is_root"] = False
        facts["cpu"] = gather.gather_cpu(facts["tools"], False)
        facts["memory"] = gather.gather_memory(facts["tools"], False)
        facts["firmware"]["product_serial"] = None
        result = self.check(facts)
        self.assertEqual(result["counts"][DIFF], 0, result)

    def test_record_against_itself(self):
        result = cmp.compare(RECORD, copy.deepcopy(RECORD))
        self.assertEqual(result["counts"][DIFF], 0, result)
        self.assertEqual(result["counts"][NOTE], 0, result)


def port(**changes):
    base = {"name": "eno1", "mac": "24:6e:96:7e:24:86", "mac_is_permanent": True, "interface": "Ethernet",
            "driver": "i40e", "bus": "pci", "pci_slot": "0000:18:00.0", "vendor": "Intel Corporation",
            "model": "Ethernet Controller X710 for 10GbE SFP+", "admin_up": True, "link": True,
            "speed_mbps": 10000, "max_supported_mbps": 10000, "virtual_function": False}
    return dict(base, **changes)


def network(recorded, *ports):
    """Compare one record NIC with machine ports, through the local record as cc-checks builds it."""
    facts = {"network_adapters": list(ports)}
    local = {"network_adapters": rules.network_adapters(list(ports))}
    return cmp.compare_network({"network_adapters": [recorded]}, local, facts)


NIC = RECORD["network_adapters"][0]


class NetworkTest(unittest.TestCase):
    def test_match(self):
        self.assertEqual(levels(network(NIC, port())), {NIC["mac"]: OK})

    def test_port_missing(self):
        section = network(NIC, port(mac="aa:aa:aa:aa:aa:aa", link=False))
        self.assertEqual(levels(section, "presence"), {NIC["mac"]: DIFF, "aa:aa:aa:aa:aa:aa": NOTE})

    def test_unrecorded_port_with_link(self):
        section = network(NIC, port(), port(name="eno2", mac="24:6e:96:7e:24:88"))
        self.assertEqual(levels(section)["24:6e:96:7e:24:88"], DIFF)

    def test_link_lost_or_unknown(self):
        self.assertEqual(levels(network(NIC, port(link=False, speed_mbps=None)), "enabled"), {NIC["mac"]: DIFF})
        down = port(admin_up=False, link=None, speed_mbps=None)
        self.assertEqual(levels(network(NIC, down), "enabled"), {NIC["mac"]: NOTE})

    def test_rate(self):
        slower = network(NIC, port(max_supported_mbps=1000, speed_mbps=1000))
        self.assertEqual(levels(slower, "rate"), {NIC["mac"]: DIFF})
        capped = network(dict(NIC, rate=40 * 10**9), port(max_supported_mbps=100000, speed_mbps=100000))
        self.assertEqual(levels(capped, "rate"), {NIC["mac"]: NOTE})
        negotiated_low = network(NIC, port(speed_mbps=1000))
        self.assertEqual(levels(negotiated_low, "rate"), {NIC["mac"]: OK})
        self.assertEqual(levels(negotiated_low, "link speed"), {NIC["mac"]: NOTE})
        no_ethtool = network(NIC, port(max_supported_mbps=None))
        self.assertEqual(levels(no_ethtool, "rate"), {NIC["mac"]: OK})

    def test_names_and_drivers_are_notes(self):
        section = network(NIC, port(name="enp24s0f0", model="Ethernet Controller X710", vendor=None))
        self.assertEqual(levels(section), {NIC["mac"]: NOTE})
        ipoib = dict(NIC, driver="mlx5_core[ib_ipoib]")
        self.assertEqual(levels(network(ipoib, port(driver="mlx5_core")), "driver"), {NIC["mac"]: OK})

    def test_hand_written_record_without_mac(self):
        section = network({"device": "NIC.Slot.3-1", "enabled": False, "mac": "", "rate": 10**11})
        self.assertEqual(levels(section), {"(no MAC)": NOTE})

    def test_without_facts(self):
        local = {"network_adapters": [rules.network_adapter(port())]}
        self.assertEqual(levels(cmp.compare_network({"network_adapters": [NIC]}, local, None)), {NIC["mac"]: OK})
        missing = cmp.compare_network({"network_adapters": [NIC]}, {"network_adapters": []}, None)
        self.assertEqual(levels(missing), {NIC["mac"]: DIFF})


def disk_facts(**changes):
    base = {"name": "sda", "size_bytes": 240057409536, "model": "MZ7KM240HMHQ0D3", "rev": "GD53", "firmware": None,
            "serial": "S3BSNX0J800427", "wwn": "0x5002538c40778230", "ids": ["5002538c40778230", "s3bsnx0j800427"],
            "rotational": False, "removable": False, "transport": "sas",
            "by_path": "/dev/disk/by-path/pci-0000:86:00.0-scsi-0:0:0:0", "vendor_raw": "ATA",
            "controller_vendor": None}
    return dict(base, **changes)


def storage(recorded, *disks):
    facts = {"storage_devices": list(disks)}
    local = {"storage_devices": rules.storage_devices(list(disks))}
    return cmp.compare_storage({"storage_devices": [recorded]}, local, facts)


DISK = RECORD["storage_devices"][0]


class StorageTest(unittest.TestCase):
    def test_match(self):
        self.assertEqual(levels(storage(DISK, disk_facts())), {DISK["serial"]: OK})

    def test_disk_missing(self):
        self.assertEqual(levels(storage(DISK), "presence"), {DISK["serial"]: DIFF})

    def test_disk_replaced_with_same_model(self):
        section = storage(DISK, disk_facts(serial="S3BSNX0J999999", wwn="0x5002538c40779999",
                                           ids=["5002538c40779999", "s3bsnx0j999999"]))
        self.assertEqual(levels(section, "serial"), {DISK["serial"]: DIFF})
        self.assertEqual(len(section["items"]), 1)

    def test_extra_disk(self):
        extra = disk_facts(name="sdb", serial="OTHER", wwn=None, ids=["other"], model="ST2000NX0273",
                           size_bytes=2 * 10**12)
        self.assertEqual(levels(storage(DISK, disk_facts(), extra))["OTHER"], DIFF)
        usb = dict(extra, removable=True, transport="usb")
        self.assertEqual(levels(storage(DISK, disk_facts(), usb))["OTHER"], NOTE)

    def test_size_model_media(self):
        self.assertEqual(levels(storage(DISK, disk_facts(size_bytes=480103981056)), "size"), {DISK["serial"]: DIFF})
        self.assertEqual(levels(storage(DISK, disk_facts(model="OTHER MODEL")), "model"), {DISK["serial"]: DIFF})
        self.assertEqual(levels(storage(DISK, disk_facts(rotational=True)), "media_type"), {DISK["serial"]: DIFF})
        exact_bytes = dict(DISK, size=240057409536)  # older records hold the exact size
        self.assertEqual(levels(storage(exact_bytes, disk_facts()), "size"), {DISK["serial"]: OK})

    def test_firmware(self):
        full = dict(DISK, rev="G201DL29")
        self.assertEqual(levels(storage(full, disk_facts(rev="DL29")), "rev"), {DISK["serial"]: OK})
        self.assertEqual(levels(storage(full, disk_facts(rev="DL29", firmware="G201DL29")), "rev"),
                         {DISK["serial"]: OK})
        self.assertEqual(levels(storage(full, disk_facts(rev="DL23", firmware="G201DL23")), "rev"),
                         {DISK["serial"]: DIFF})
        self.assertEqual(levels(storage(full, disk_facts(rev="DL23")), "rev"), {DISK["serial"]: DIFF})

    def test_interface(self):
        sata = disk_facts(transport="sata", by_path="/dev/disk/by-path/pci-0000:00:1f.2-ata-1")
        self.assertEqual(levels(storage(dict(DISK, interface="SATA"), sata), "interface"), {DISK["serial"]: OK})
        self.assertEqual(levels(storage(DISK, sata), "interface"), {DISK["serial"]: NOTE})
        # A SATA disk behind a SAS controller: doni's guess says SAS, which is expected.
        self.assertEqual(levels(storage(DISK, disk_facts(transport="sata")), "interface"), {DISK["serial"]: OK})

    def test_matched_by_wwn_when_serial_differs(self):
        sas = dict(DISK, serial="5000c50088dc6a97", wwn="0x5000c50088dc6a97")
        found = disk_facts(serial="W461ABCD", wwn="0x5000c50088dc6a97", ids=["5000c50088dc6a97", "w461abcd"])
        self.assertEqual(levels(storage(sas, found)), {"5000c50088dc6a97": OK})

    def test_hand_written_record_without_serial(self):
        legacy = {"device": "sda", "model": "MZ7KM240HMHQ0D3", "rev": "GD53", "size": 240057409536}
        self.assertEqual(levels(storage(legacy, disk_facts()), "serial"), {"(no serial)": NOTE})


def cpu_facts(**changes):
    sockets = [{"manufacturer": "Intel", "version": "Intel(R) Xeon(R) Gold 6126 CPU @ 2.60GHz",
                "current_speed_hz": 2600000000, "core_count": 12, "thread_count": 24, "populated": True}] * 2
    base = {"arch": "x86_64", "model_name": "Intel(R) Xeon(R) Gold 6126 CPU @ 2.60GHz", "vendor_id": "GenuineIntel",
            "packages": 2, "present": 48, "online": 48, "smt_control": "on", "cmdline": "", "base_frequency_hz": None,
            "lscpu": "L1d: 768 KiB (24 instances)\nL1i: 768 KiB (24 instances)\nL2: 24 MiB (24 instances)\n"
                     "L3: 38.5 MiB (2 instances)", "caches_sys": {}, "dmi_sockets": sockets}
    return dict(base, **changes)


def cpu_check(check, facts_cpu, wanted=RECORD):
    facts = {"cpu": facts_cpu}
    local = {"architecture": rules.architecture(facts_cpu), "processor": rules.processor(facts_cpu)}
    return check(wanted, local, facts)


class CpuTest(unittest.TestCase):
    def test_match(self):
        self.assertEqual({f["level"] for f in cpu_check(cmp.compare_architecture, cpu_facts())}, {OK})
        self.assertEqual({f["level"] for f in cpu_check(cmp.compare_processor, cpu_facts())}, {OK})

    def test_sockets_and_threads(self):
        one = cpu_facts(dmi_sockets=cpu_facts()["dmi_sockets"][:1])
        self.assertEqual(field_levels(cpu_check(cmp.compare_architecture, one), "smp_size"), [DIFF])
        smt_off = cpu_facts(dmi_sockets=[], present=24, online=24, smt_control="off")
        self.assertEqual(field_levels(cpu_check(cmp.compare_architecture, smt_off), "smt_size"), [NOTE])
        no_smt_hardware = cpu_facts(dmi_sockets=[], present=24, online=24, smt_control="notsupported")
        self.assertEqual(field_levels(cpu_check(cmp.compare_architecture, no_smt_hardware), "smt_size"), [DIFF])

    def test_model(self):
        other = dict(cpu_facts()["dmi_sockets"][0], version="Intel(R) Xeon(R) Gold 6130 CPU @ 2.10GHz")
        self.assertEqual(field_levels(cpu_check(cmp.compare_processor, cpu_facts(dmi_sockets=[other] * 2)), "model"),
                         [DIFF])
        arm = cpu_facts(dmi_sockets=[], model_name="Neoverse-V2")
        self.assertEqual(field_levels(cpu_check(cmp.compare_processor, arm), "model"), [NOTE])

    def test_cache_rounding(self):
        icelake = {"processor": {"cache_l1d": 49807}}
        exact = cpu_facts(lscpu=None, caches_sys={"cache_l1d": "48K"})
        self.assertEqual(field_levels(cpu_check(cmp.compare_processor, exact, icelake), "cache_l1d"), [OK])
        halved = cpu_facts(lscpu=None, caches_sys={"cache_l1d": "24K"})
        self.assertEqual(field_levels(cpu_check(cmp.compare_processor, halved, icelake), "cache_l1d"), [DIFF])


class MemoryTest(unittest.TestCase):
    def level(self, wanted, node_type="compute_haswell", **memory):
        facts_memory = dict({"dmi_total": None, "online_bytes": None, "memtotal_bytes": None,
                             "nvdimm_bus": False}, **memory)
        local = {"main_memory": rules.main_memory(facts_memory)}
        findings = cmp.compare_memory({"main_memory": {"ram_size": wanted}, "node_type": node_type}, local,
                                      {"memory": facts_memory})
        return findings[0]["level"]

    def test_installed_memory_as_root(self):
        self.assertEqual(self.level(137438953472, dmi_total=137438953472), OK)
        self.assertEqual(self.level(137438953472, dmi_total=120259084288), DIFF)  # c08-13: a missing DIMM

    def test_kernel_view_without_root(self):
        self.assertEqual(self.level(137438953472, online_bytes=137438953472 - 2**30), OK)
        self.assertEqual(self.level(137438953472, online_bytes=120259084288), DIFF)
        self.assertEqual(self.level(137438953472), NOTE)

    def test_old_records(self):
        self.assertEqual(self.level(128000000000, dmi_total=137438953472), OK)  # decimal GB labelled GiB
        self.assertEqual(self.level(67445407744, "storage", dmi_total=68719476736, memtotal_bytes=67445407744),
                         NOTE)  # a record that holds MemTotal


def gpu_record(node_type="gpu_p100"):
    return {"node_type": node_type, "gpu": {"gpu": True, "gpu_count": 4, "gpu_vendor": "NVIDIA",
                                            "gpu_model": "GP100GL [Tesla P100 SXM2 16GB]"}}


def gpu_check(count, node_type="gpu_p100", revision="a1"):
    devices = [{"slot": "0000:%02x:00.0" % i, "class": "030200", "vendor_id": "10de", "device_id": "15f9",
                "revision": revision, "virtual_function": False, "vendor_name": "NVIDIA Corporation",
                "device_name": "GP100GL [Tesla P100 SXM2 16GB]"} for i in range(count)]
    return cmp.compare_gpu(gpu_record(node_type), {"gpu": rules.gpu(devices)}, {"pci_devices": devices})


class GpuFpgaInfinibandTest(unittest.TestCase):
    def test_gpu(self):
        self.assertEqual({f["level"] for f in gpu_check(4)}, {OK})
        self.assertEqual(field_levels(gpu_check(2), "gpu_count"), [DIFF])  # c11-03
        self.assertEqual(field_levels(gpu_check(2, "compute_liqid"), "gpu_count"), [NOTE])
        self.assertEqual(field_levels(gpu_check(4, revision="ff"), "responding"), [DIFF])
        self.assertEqual(field_levels(gpu_check(0), "gpu"), [DIFF])
        self.assertEqual(cmp.compare_gpu({"gpu": {}}, {}, None)[0]["level"], NOTE)

    def test_gh200_name(self):
        wanted = {"gpu": {"gpu": True, "gpu_count": 1, "gpu_model": "GH200 96GB HBM3", "gpu_vendor": "NVIDIA"}}
        device = {"slot": "0009:01:00.0", "class": "030200", "vendor_id": "10de", "device_id": "2342",
                  "revision": "a1", "virtual_function": False, "vendor_name": "NVIDIA Corporation",
                  "device_name": "GH100 [GH200 120GB / 480GB]"}
        findings = cmp.compare_gpu(wanted, {"gpu": rules.gpu([device])}, {"pci_devices": [device]})
        self.assertEqual({f["level"] for f in findings}, {OK})

    def test_fpga(self):
        wanted = {"fpga": {"board_model": "Alveo U280", "board_vendor": "Xilinx"}}
        self.assertEqual({f["level"] for f in cmp.compare_fpga(wanted, dict(wanted), None)}, {OK})
        reflashed = {"fpga": {"board_model": "Device 500d", "board_vendor": "Xilinx"}}
        self.assertEqual(field_levels(cmp.compare_fpga(wanted, reflashed, None), "board_model"), [NOTE])
        self.assertEqual(cmp.compare_fpga(wanted, {}, None)[0]["level"], DIFF)
        self.assertEqual(cmp.compare_fpga({}, wanted, None)[0]["level"], DIFF)

    def test_infiniband(self):
        active = [{"device": "mlx5_0", "port": "1", "link_layer": "InfiniBand", "state": "4: ACTIVE"}]
        down = [dict(active[0], state="1: DOWN")]
        roce = [dict(active[0], link_layer="Ethernet")]

        def level(wanted, has, ports):
            return cmp.compare_infiniband({"infiniband": wanted}, {"infiniband": has},
                                          {"infiniband_ports": ports})[0]["level"]
        self.assertEqual(level(True, True, active), OK)
        self.assertEqual(level(True, False, active), OK)  # no IPoIB interface up in this OS
        self.assertEqual(level(True, False, roce), DIFF)
        self.assertEqual(level(False, False, active), DIFF)
        self.assertEqual(level(False, False, down), NOTE)
        self.assertEqual(cmp.compare_infiniband({}, {}, None)[0]["level"], NOTE)


class FirmwareTest(unittest.TestCase):
    FIRMWARE = {"bios_vendor": "Dell Inc.", "bios_version": "2.22.1", "bios_date": "08/09/2024",
                "sys_vendor": "Dell Inc.", "product_name": "PowerEdge R740", "product_serial": None}

    def local(self, **changes):
        firmware = dict(self.FIRMWARE, **changes)
        return {"bios": rules.bios(firmware), "chassis": rules.chassis(firmware), "boot_mode": "uefi"}

    def test_match(self):
        local = self.local()
        self.assertEqual({f["level"] for f in cmp.compare_bios(RECORD, local, None)}, {OK})
        self.assertEqual(field_levels(cmp.compare_chassis(RECORD, local, None), "serial"), [NOTE])
        self.assertEqual({f["level"] for f in cmp.compare_boot_mode(RECORD, local, None)}, {OK})

    def test_bios_update_is_a_diff(self):
        self.assertEqual(field_levels(cmp.compare_bios(RECORD, self.local(bios_version="2.23.0"), None), "version"),
                         [DIFF])

    def test_fujitsu_and_hand_written_dates(self):
        fx700 = {"chassis": {"manufacturer": "Fujitsu", "name": "PowerEdge FX700"}}
        local = self.local(sys_vendor="FUJITSU", product_name="FX700")
        self.assertEqual(field_levels(cmp.compare_chassis(fx700, local, None), "name"), [OK])
        hand_written = {"bios": {"release_date": "004/21/2021", "vendor": "Dell", "version": "2.11.2"}}
        local = self.local(bios_date="04/21/2021", bios_version="2.11.2")
        self.assertEqual({f["level"] for f in cmp.compare_bios(hand_written, local, None)}, {OK})

    def test_no_dmi(self):
        self.assertEqual(cmp.compare_bios(RECORD, {}, None)[0]["level"], NOTE)


class SiblingTest(unittest.TestCase):
    """Two records compared as they stand: the sibling and history checks."""

    def test_missing_dimm_against_a_sibling(self):
        sibling = record(main_memory={"humanized_ram_size": "128 GiB", "ram_size": 137438953472})
        drifted = record(main_memory={"humanized_ram_size": "112 GiB", "ram_size": 120259084288})
        result = cmp.compare(sibling, drifted)
        self.assertEqual(result["sections"]["main_memory"]["items"][0]["level"], DIFF)


class WrittenDifferentlyTest(unittest.TestCase):
    """Hand-written and generated records spell some values differently."""

    def test_architecture_spelling(self):
        old = {"architecture": {"platform_type": "x86-64"}, "processor": {"instruction_set": "x86-64"}}
        new = {"architecture": {"platform_type": "x86_64"}, "processor": {"instruction_set": "x86_64"}}
        self.assertEqual({f["level"] for f in cmp.compare_architecture(old, new, None)}, {OK})
        self.assertEqual({f["level"] for f in cmp.compare_processor(old, new, None)}, {OK})

    def test_short_gpu_name(self):
        old = {"gpu": {"gpu": True, "gpu_count": 4, "gpu_model": "P100"}}
        new = {"gpu": {"gpu": True, "gpu_count": 4, "gpu_model": "GP100GL [Tesla P100 SXM2 16GB]"}}
        self.assertEqual(field_levels(cmp.compare_gpu(old, new, None), "gpu_model"), [NOTE])
        other = {"gpu": {"gpu": True, "gpu_count": 4, "gpu_model": "GV100GL [Tesla V100 SXM2 16GB]"}}
        self.assertEqual(field_levels(cmp.compare_gpu(old, other, None), "gpu_model"), [DIFF])
        a100 = {"gpu": {"gpu": True, "gpu_count": 1, "gpu_model": "A100"}}
        self.assertEqual(field_levels(cmp.compare_gpu(a100, other, None), "gpu_model"), [DIFF])

    def test_bios_version_spelling(self):
        self.assertEqual(field_levels(cmp.compare_bios({"bios": {"version": "2.8"}}, {"bios": {"version": "2.8.0"}},
                                                       None), "version"), [OK])
        self.assertEqual(field_levels(cmp.compare_bios({"bios": {"version": "2.8"}}, {"bios": {"version": "2.10"}},
                                                       None), "version"), [DIFF])

    def test_record_holds_part_of_the_firmware(self):
        short = dict(DISK, rev="DL2D")
        self.assertEqual(levels(storage(short, disk_facts(rev="DL2D", firmware="G201DL2D")), "rev"),
                         {DISK["serial"]: OK})
        self.assertEqual(levels(storage(short, disk_facts(rev="DL23", firmware="G201DL23")), "rev"),
                         {DISK["serial"]: DIFF})
