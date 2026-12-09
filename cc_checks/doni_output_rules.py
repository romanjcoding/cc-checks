"""Write this machine as a reference-repository node record, the way doni would.

This mirrors Node.from_inspector_result() in doni-referenceapi
(reference_transmogrifier/models/reference_repo.py) field by field, using
facts from gather.py instead of an inspection report. The result is a node in
the same format and with the same JSON formatting as a file in the
reference-repository, so the two can be compared with plain `diff`.

Where the running OS cannot see what the inspection ramdisk saw, the nearest
measurement is used: without root there is no DMI table, so sockets come from
CPU topology and memory from the kernel's memory blocks. The facts say which
source was used, and compare.py takes that into account.

Fields that describe scheduling rather than hardware (node_name, node_type,
placement, lease_mode) come from Blazar, not from the machine. They are copied
from the record when one is given, as doni copies admin_note, so a diff shows
only hardware.
"""

import json
import re

from . import doni_tables

# Fields doni takes from Blazar or keeps from the previous record.
COPIED_FIELDS = ("admin_note", "lease_mode", "node_name", "node_type", "placement")


def _without_none(value):
    """Drop None values, as doni's model_dump(exclude_none=True) does."""
    if isinstance(value, dict):
        return {key: _without_none(item) for key, item in value.items() if item is not None}
    if isinstance(value, list):
        return [_without_none(item) for item in value]
    return value


# --------------------------------------------------------------------------
# CPU and memory
# --------------------------------------------------------------------------


def lscpu_caches(output):
    """Cache size per instance from `lscpu` output, rounded the way doni rounds it.

    lscpu prints totals such as "L1d: 3.8 MiB (80 instances)". doni divides
    the already-rounded total by the instance count, so 48 KiB per core is
    recorded as 49807 bytes.
    """
    caches = {}
    for line in (output or "").splitlines():
        found = re.match(r"^\s*(L1d|L1i|L2|L3)(?: cache)?:\s*(.+?)\s*\((\d+) instances?\)", line)
        if found:
            total = doni_tables.human_bytes(found.group(2))
            if total is not None:
                caches["cache_" + found.group(1).lower()] = total // int(found.group(3))
    return caches


def exact_caches(caches_sys):
    """Exact cache sizes from /sys text such as "48K", for when lscpu is missing."""
    caches = {}
    for key, text in (caches_sys or {}).items():
        size = doni_tables.human_bytes((text or "").replace("K", " KiB").replace("M", " MiB"))
        if size is not None:
            caches[key] = size
    return caches


def model_speed_hz(model_name):
    """The rated speed in a model name such as "... CPU @ 2.60GHz", in Hz."""
    found = re.search(r"@\s*([\d.]+)\s*GHz", model_name or "")
    return int(float(found.group(1)) * 10**9) if found else None


def architecture(cpu):
    sockets = cpu.get("dmi_sockets") or []
    return {
        "platform_type": cpu.get("arch"),
        # doni counts DMI processor entries and adds up their thread counts.
        "smp_size": len(sockets) if sockets else cpu.get("packages"),
        "smt_size": sum(s.get("thread_count") or 0 for s in sockets) if sockets else cpu.get("present"),
    }


def processor(cpu):
    sockets = cpu.get("dmi_sockets") or []
    first = sockets[0] if sockets else {}
    caches = lscpu_caches(cpu.get("lscpu")) or exact_caches(cpu.get("caches_sys"))
    model = first.get("version") or cpu.get("model_name")
    vendor = first.get("manufacturer") or cpu.get("vendor_id")
    return {
        "cache_l1d": caches.get("cache_l1d"),
        "cache_l1i": caches.get("cache_l1i"),
        "cache_l2": caches.get("cache_l2"),
        "cache_l3": caches.get("cache_l3"),
        "clock_speed": (first.get("current_speed_hz") or cpu.get("base_frequency_hz")
                        or model_speed_hz(cpu.get("model_name"))),
        "instruction_set": cpu.get("arch"),
        "model": model,
        "vendor": doni_tables.manufacturer(vendor) or vendor,
    }


def ram_size(memory):
    """Installed memory: the DIMM total from DMI as root, else what the kernel has online."""
    return memory.get("dmi_total") or memory.get("online_bytes") or memory.get("memtotal_bytes")


def main_memory(memory):
    size = ram_size(memory)
    if not size:
        return None
    return {"humanized_ram_size": "%d GiB" % (size // 2**30), "ram_size": size}


# --------------------------------------------------------------------------
# Network and disks
# --------------------------------------------------------------------------


def network_adapter(port):
    """One port as a record entry. doni records only ports with link (see below)."""
    if port.get("max_supported_mbps"):
        rate = port["max_supported_mbps"] * 10**6  # lshw's capacity: the fastest supported mode
    elif port.get("speed_mbps"):
        rate = port["speed_mbps"] * 10**6  # without ethtool, the current link speed
    else:
        rate = None
    return _without_none({
        "device": port.get("name"),
        "driver": port.get("driver"),
        "enabled": port.get("link"),
        "interface": port.get("interface"),
        "mac": doni_tables.record_mac(port.get("mac")),
        "model": port.get("model"),
        "rate": rate,
        "vendor": doni_tables.manufacturer(port.get("vendor")) or port.get("vendor"),
    })


def network_adapters(ports):
    """Ports with a MAC and link, sorted by MAC, as find_network_adapters() does."""
    recorded = [network_adapter(port) for port in ports
                if port.get("mac") and port.get("link") is True and not port.get("virtual_function")]
    return sorted(recorded, key=lambda nic: nic["mac"])


def storage_device(disk):
    # doni stores the size rounded down to whole decimal gigabytes.
    size = (disk.get("size_bytes") or 0) // 10**9 * 10**9
    maker = doni_tables.disk_vendor(disk.get("controller_vendor") or disk.get("vendor_raw"))
    return _without_none({
        "device": disk.get("name"),
        "humanized_size": "%d GB" % (size // 10**9),
        "interface": doni_tables.disk_interface(disk.get("vendor_raw"), disk.get("by_path")),
        "media_type": "Rotational" if disk.get("rotational") else "SSD",
        "model": disk.get("model"),
        "rev": disk.get("firmware") or disk.get("rev"),  # smartctl's full version, else the kernel's
        "serial": disk.get("serial"),
        "size": size,
        "vendor": doni_tables.manufacturer(maker) or maker,
        "wwn": disk.get("wwn"),
    })


def storage_devices(disks):
    """Disks sorted by WWN, else serial, as find_storage_devices() does."""
    recorded = [storage_device(disk) for disk in disks]
    return sorted(recorded, key=lambda d: d.get("wwn") or d.get("serial") or "")


# --------------------------------------------------------------------------
# PCI devices, firmware
# --------------------------------------------------------------------------


def gpu_devices(pci_devices):
    """Display-class PCI devices that are GPUs, as find_gpu_from_pci() counts them."""
    return [d for d in pci_devices
            if not d.get("virtual_function")
            and doni_tables.is_gpu(d.get("vendor_id"), d.get("device_id"), d.get("class"))]


def gpu(pci_devices):
    found = gpu_devices(pci_devices)
    if not found:
        return {"gpu": False}
    first = found[0]
    return _without_none({
        "gpu": True,
        "gpu_count": len(found),
        "gpu_model": doni_tables.gpu_model_name(first["vendor_id"], first["device_id"], first.get("device_name")),
        "gpu_vendor": doni_tables.manufacturer(first.get("vendor_name")) or first.get("vendor_name"),
    })


def fpga_devices(pci_devices):
    return [d for d in pci_devices
            if not d.get("virtual_function")
            and doni_tables.is_fpga(d.get("vendor_id"), d.get("device_id"), d.get("class"))]


def fpga(pci_devices):
    found = fpga_devices(pci_devices)
    if not found:
        return None
    first = found[0]
    return _without_none({
        "board_model": first.get("device_name"),
        "board_vendor": doni_tables.manufacturer(first.get("vendor_name")) or first.get("vendor_name"),
    })


def bios(firmware):
    return _without_none({
        "release_date": doni_tables.bios_date(firmware.get("bios_date")),
        "vendor": doni_tables.manufacturer(firmware.get("bios_vendor")) or firmware.get("bios_vendor"),
        "version": firmware.get("bios_version"),
    })


def chassis(firmware):
    product = firmware.get("product_name")
    return _without_none({
        # doni records no manufacturer it doesn't know, such as Supermicro.
        "manufacturer": doni_tables.manufacturer(firmware.get("sys_vendor")),
        "name": doni_tables.chassis_model(product) or product,
        "serial": firmware.get("product_serial"),  # readable only by root
    })


# --------------------------------------------------------------------------
# The whole node
# --------------------------------------------------------------------------


def node_from_facts(facts, uid=None, record=None):
    """This machine as a reference-repository node record."""
    network = network_adapters(facts.get("network_adapters") or [])
    node = {
        "architecture": architecture(facts.get("cpu") or {}),
        "bios": bios(facts.get("firmware") or {}),
        "boot_mode": (facts.get("firmware") or {}).get("boot_mode"),
        "chassis": chassis(facts.get("firmware") or {}),
        "fpga": fpga(facts.get("pci_devices") or []),
        "gpu": gpu(facts.get("pci_devices") or []),
        "infiniband": any(nic.get("interface") == "InfiniBand" for nic in network),
        "main_memory": main_memory(facts.get("memory") or {}),
        # doni writes these two the same for every node.
        "monitoring": {"wattmeter": False},
        "network_adapters": network,
        "processor": processor(facts.get("cpu") or {}),
        "storage_devices": storage_devices(facts.get("storage_devices") or []),
        "supported_job_types": {"besteffort": False, "deploy": True, "virtual": "ivt"},
        "type": "node",
        "uid": (record or {}).get("uid") or uid,
    }
    for field in ("bios", "chassis"):
        if not node[field]:
            node[field] = None  # no DMI data at all, as in some VMs
    for field in COPIED_FIELDS:
        if record and field in record:
            node[field] = record[field]
    return _without_none(node)


def dumps(node):
    """JSON text formatted like a reference-repository file."""
    return json.dumps(node, indent=2, sort_keys=True)
