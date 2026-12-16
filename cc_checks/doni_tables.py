"""Lookup tables copied from doni-referenceapi, behind small functions.

Source: reference_transmogrifier/models/reference_repo.py in
https://github.com/ChameleonCloud/doni-referenceapi. Copied by hand, not
imported, because doni is an application with pydantic and openstacksdk
dependencies, and this check must run on a bare instance with only the
Python standard library.

Everything else in cc_checks uses these tables only through the public names
below. If doni becomes an importable library, replace this file's contents
with imports and keep the names.
"""

import datetime
import re

# ManufacturerEnum and normalize_manufacturer(): canonical maker names.
_FULL_NAME_MAKERS = {
    "advanced micro devices, inc. [amd/ati]": "AMD",
    "sk hynix": "SK Hynix",
    "kioxia corporation": "Kioxia",
    "american megatrends international, llc.": "AMI",
    "advanced micro devices, inc.": "AMD",
}
_FIRST_WORD_MAKERS = {
    "altera": "Altera", "ami": "AMI", "broadcom": "Broadcom", "cavium": "Cavium",
    "dell": "Dell", "fujitsu": "Fujitsu", "gigabyte": "Gigabyte", "amd": "AMD",
    "intel": "Intel", "genuineintel": "Intel", "kioxia": "Kioxia", "matrox": "Matrox",
    "micron": "Micron", "mellanox": "Mellanox", "nvidia": "NVIDIA", "phison": "Phison",
    "quanta": "Quanta", "samsung": "Samsung", "seagate": "Seagate", "toshiba": "Toshiba",
    "qlogic": "QLogic", "sk": "SK Hynix", "hynix": "SK Hynix", "skhynix": "SK Hynix",
    "xilinx": "Xilinx", "sandisk": "Sandisk",
}

# Chassis._get_model_name(): system product names -> ChassisModelEnum values.
_CHASSIS_MODELS = {
    "PowerEdge C4130": "PowerEdge C4130",
    "PowerEdge C4140": "PowerEdge C4140",
    "PowerEdge FC430": "PowerEdge FC430",
    "FX700": "PowerEdge FX700",
    "PowerEdge FX700": "PowerEdge FX700",
    "PowerEdge R630": "PowerEdge R630",
    "PowerEdge R650": "PowerEdge R650",
    "PowerEdge R730": "PowerEdge R730",
    "PowerEdge R740": "PowerEdge R740",
    "PowerEdge R740xd": "PowerEdge R740xd",
    "PowerEdge R740xa": "PowerEdge R740xa",
    "PowerEdge R750": "PowerEdge R750",
    "PowerEdge R750xa": "PowerEdge R750xa",
    "PowerEdge R6525": "PowerEdge R6525",
    "PowerEdge R7525": "PowerEdge R7525",
    "PowerEdge R840": "PowerEdge R840",
    "PowerEdge XE8545": "PowerEdge XE8545",
    "PowerEdge XE9640": "PowerEdge XE9640",
    "R181-T92-00": "R181-T92-00",
    "AS -3015MR-H10TNR": "AS-3015MR-H10TNR",
    "QuantaGrid S74G-2U 1S7G2000026": "QuantaGrid S74G-2U 1S7G2000026",
}

# Display-class PCI devices that are not GPUs, as (vendor id, device id).
_NON_GPU_DISPLAY_PCI_IDS = {
    ("102b", "0534"),  # Matrox G200eR2 (BMC)
    ("102b", "0536"),  # Matrox G200eW3 (BMC)
    ("1a03", "2000"),  # ASPEED Graphics Family (BMC)
    ("1002", "13c0"),  # AMD Zen 5 integrated graphics
}

# GPU names doni writes instead of the pci.ids name, by (vendor id, device id).
_GPU_MODEL_NAMES = {
    ("10de", "2342"): "GH200 96GB HBM3",
}

# Devices doni records as an FPGA although their class is not 0x12:
# (vendor id, device id, PCI class).
_FPGA_IDS = {
    ("10ee", "903f", "028000"),  # Xilinx Alveo U280
}

# Node types whose GPUs are attached through a PCIe fabric for each lease
# (Liqid, GigaIO), so their GPU count can change. Not from doni.
COMPOSABLE_NODE_TYPES = {"compute_liqid", "compute_gigaio"}

# KnownPciClassEnum: the first byte of the PCI class code.
_DISPLAY_CLASS = "03"
_PROCESSING_ACCELERATOR_CLASS = "12"


def manufacturer(name):
    """A maker's canonical name ("Intel Corporation" -> "Intel"), or None.

    doni raises an error for a name it doesn't know; this returns None instead.
    """
    if not name or not str(name).strip():
        return None
    text = str(name).strip().lower()
    if text in _FULL_NAME_MAKERS:
        return _FULL_NAME_MAKERS[text]
    return _FIRST_WORD_MAKERS.get(text.split(" ")[0])


def chassis_model(product_name):
    """The canonical chassis name for a DMI product name, or None if doni has none."""
    if not product_name:
        return None
    if product_name in _CHASSIS_MODELS.values():
        return product_name
    # lshw can append a SKU: "PowerEdge R630 (SKU=NotProvided;ModelName=PowerEdge R630)"
    return _CHASSIS_MODELS.get(product_name.split("(")[0].strip())


def is_gpu(vendor_id, device_id, pci_class):
    return (str(pci_class).startswith(_DISPLAY_CLASS)
            and (vendor_id, device_id) not in _NON_GPU_DISPLAY_PCI_IDS)


def gpu_model_name(vendor_id, device_id, pci_name):
    """The model name doni writes for a GPU."""
    return _GPU_MODEL_NAMES.get((vendor_id, device_id), pci_name)


def is_fpga(vendor_id, device_id, pci_class):
    return (str(pci_class).startswith(_PROCESSING_ACCELERATOR_CLASS)
            or (vendor_id, device_id, pci_class) in _FPGA_IDS)


def bios_date(text):
    """A BIOS date as YYYY-MM-DD, read the way doni's Bios model reads it, or None."""
    if not text:
        return None
    try:
        return datetime.datetime.strptime(text, "%Y-%m-%d").date().isoformat()
    except ValueError:
        pass
    initial = text.strip().lower().lstrip("0")  # "005/17/2018" occurs
    for pattern in ("%m/%d/%Y", "%b %d %Y"):
        try:
            return datetime.datetime.strptime(initial, pattern).date().isoformat()
        except ValueError:
            pass
    return None


def disk_interface(vendor, by_path):
    """doni's guess at a disk's interface (inspector/inventory.py Disk.interface)."""
    if vendor == "NVMe":
        return "PCIe"
    for marker, interface in (("scsi", "SAS"), ("sas", "SAS"), ("nvme", "PCIe"), ("ata", "SATA")):
        if marker in (by_path or ""):
            return interface
    return None


def disk_vendor(vendor):
    """None for disks that report their protocol ("ATA", "NVMe") as their maker."""
    if not vendor or vendor in ("ATA", "NVMe"):
        return None
    return vendor


def record_mac(mac):
    """A MAC as doni stores it: lower case, an InfiniBand GID cut to its last 8 octets."""
    octets = [octet for octet in str(mac or "").strip().lower().split(":") if octet]
    return ":".join(octets[-8:] if len(octets) > 8 else octets)


def human_bytes(text):
    """Bytes in a size such as "3.8 MiB", parsed the way pydantic's ByteSize does."""
    units = {"b": 1, "k": 10**3, "kb": 10**3, "kib": 2**10, "m": 10**6, "mb": 10**6, "mib": 2**20,
             "g": 10**9, "gb": 10**9, "gib": 2**30, "t": 10**12, "tb": 10**12, "tib": 2**40}
    found = re.match(r"^\s*([\d.]+)\s*([A-Za-z]*)\s*$", text or "")
    if not found or found.group(2).lower() not in units:
        return None
    return int(float(found.group(1)) * units[found.group(2).lower()])
