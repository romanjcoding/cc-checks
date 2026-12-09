"""Gathering: what the running OS says about the hardware.

gather() returns plain, JSON-ready "facts": raw measurements plus how each
was obtained (root or not, which tool). Nothing here decides what a record
should say; doni_output_rules turns facts into a record, and compare uses the
facts to explain differences.
"""

import json
import platform
import re

from . import system

FACTS_KIND = "cc-checks facts"
FACTS_VERSION = 1

# Command, Ubuntu package, what the check uses it for.
TOOLS = [
    ("lsblk", "util-linux", "disk serial number, WWN and transport"),
    ("lscpu", "util-linux", "CPU cache sizes, rounded the way the record rounds them"),
    ("ethtool", "ethtool", "permanent MAC address, driver name and supported link speeds"),
    ("lspci", "pciutils", "names of NICs, GPUs, FPGAs and NVMe drives"),
    ("smartctl", "smartmontools", "full disk firmware revision (needs root)"),
    ("dmidecode", "dmidecode", "CPU model, clock speed, socket and thread counts, installed memory (needs root)"),
]

# Disk names doni keeps (inspector/utils.py): no partitions, RAID or loop devices.
DISK_NAME = re.compile(r"^(nvme\d+n\d+|sd[a-z]+)$")

# ARM "CPU implementer" codes in /proc/cpuinfo.
ARM_IMPLEMENTERS = {"0x41": "ARM", "0x42": "Broadcom", "0x43": "Cavium", "0x46": "Fujitsu",
                    "0x4e": "NVIDIA", "0x50": "Ampere", "0x51": "Qualcomm", "0xc0": "Ampere"}


def os_name():
    for line in (system.read("/etc/os-release") or "").splitlines():
        if line.startswith("PRETTY_NAME="):
            return line.split("=", 1)[1].strip('"')
    return platform.system()


# --------------------------------------------------------------------------
# PCI
# --------------------------------------------------------------------------


def lspci_names(tools):
    """PCI address -> (vendor name, device name), from one `lspci -vmm -D` call."""
    names = {}
    if not tools.get("lspci"):
        return names
    for block in system.run([tools["lspci"], "-vmm", "-D"]).split("\n\n"):
        fields = dict(line.split(":\t", 1) for line in block.splitlines() if ":\t" in line)
        if "Slot" in fields:
            names[fields["Slot"]] = (fields.get("Vendor"), fields.get("Device"))
    return names


def gather_pci(pci_names):
    """Every PCI function: class, vendor and device ids, revision and lspci names."""
    devices = []
    for slot in system.listdir("/sys/bus/pci/devices"):
        base = "/sys/bus/pci/devices/" + slot
        vendor_name, device_name = pci_names.get(slot, (None, None))
        devices.append({
            "slot": slot,
            "class": (system.read(base + "/class") or "").replace("0x", ""),
            "vendor_id": (system.read(base + "/vendor") or "").replace("0x", ""),
            "device_id": (system.read(base + "/device") or "").replace("0x", ""),
            "revision": (system.read(base + "/revision") or "").replace("0x", ""),
            "virtual_function": system.exists(base + "/physfn"),
            "vendor_name": vendor_name,
            "device_name": device_name,
        })
    return devices


# --------------------------------------------------------------------------
# Network
# --------------------------------------------------------------------------


def max_supported_mbps(ethtool_output):
    """Fastest speed under "Supported link modes" in `ethtool <dev>` output, in Mb/s."""
    speeds = []
    in_block = False
    for line in ethtool_output.splitlines():
        if "Supported link modes:" in line:
            in_block = True
            line = line.split(":", 1)[1]
        elif in_block and ":" in line:
            break  # the next setting starts here
        if in_block:
            speeds += [int(speed) for speed in re.findall(r"\b(\d+)base", line)]
    return max(speeds) if speeds else None


def gather_network(tools, pci_names):
    """One dict per hardware network port, read from /sys/class/net."""
    ethtool = tools.get("ethtool")
    ports = []
    for name in system.listdir("/sys/class/net"):
        base = "/sys/class/net/" + name
        if not system.exists(base + "/device"):
            continue  # software interface: lo, bridge, bond, vlan, veth, ...
        bus = system.link_name(base + "/device/subsystem")

        # A bond or a user can change a port's MAC; the record holds the one
        # burned into the hardware, so look for that first.
        address = (system.read(base + "/address") or "").lower()
        permanent = ""
        if ethtool:
            found = re.search(r"Permanent address:\s*([0-9A-Fa-f:]+)", system.run([ethtool, "-P", name]))
            if found and found.group(1).strip("0:"):
                permanent = found.group(1).lower()
        permanent = permanent or (system.read(base + "/bonding_slave/perm_hwaddr") or "").lower()

        # The kernel refuses to report carrier while an interface is down, so
        # link is None (unknown) unless the interface is up.
        try:
            admin_up = bool(int(system.read(base + "/flags") or "0", 16) & 1)  # IFF_UP
        except ValueError:
            admin_up = False
        carrier = system.read(base + "/carrier")
        link = (carrier == "1") if (admin_up and carrier in ("0", "1")) else None
        speed = system.to_int(system.read(base + "/speed")) if link else None
        if speed is not None and speed <= 0:
            speed = None

        # lshw, which doni's driver names come from, asks ethtool. It reports
        # IPoIB ports as "mlx5_core[ib_ipoib]", where /sys only says mlx5_core.
        driver = None
        if ethtool:
            found = re.search(r"^driver:\s*(\S+)", system.run([ethtool, "-i", name]), re.M)
            driver = found.group(1) if found else None
        if not driver and system.exists(base + "/device/driver"):
            driver = system.link_name(base + "/device/driver")

        slot = system.link_name(base + "/device") if bus == "pci" else None
        vendor, model = pci_names.get(slot, (None, None))
        link_type = system.read(base + "/type")
        ports.append({
            "name": name,
            "mac": permanent or address,
            "mac_is_permanent": bool(permanent) or system.read(base + "/addr_assign_type") == "0",
            "interface": {"1": "Ethernet", "32": "InfiniBand"}.get(link_type, "type " + str(link_type)),
            "driver": driver,
            "bus": bus,
            "pci_slot": slot,
            "vendor": vendor,
            "model": model,
            "admin_up": admin_up,
            "link": link,
            "speed_mbps": speed,
            "max_supported_mbps": max_supported_mbps(system.run([ethtool, name])) if ethtool else None,
            "virtual_function": system.exists(base + "/device/physfn"),
        })
    return ports


def gather_infiniband():
    """InfiniBand-layer ports from /sys/class/infiniband (RoCE ports say Ethernet)."""
    ports = []
    for device in system.listdir("/sys/class/infiniband"):
        for number in system.listdir("/sys/class/infiniband/%s/ports" % device):
            base = "/sys/class/infiniband/%s/ports/%s" % (device, number)
            ports.append({
                "device": device,
                "port": number,
                "link_layer": system.read(base + "/link_layer"),
                "state": system.read(base + "/state"),
                "rate": system.read(base + "/rate"),
            })
    return ports


# --------------------------------------------------------------------------
# Disks
# --------------------------------------------------------------------------


def norm_id(value):
    """A serial number or WWN in one spelling, so tools can be compared.

    udev writes a WWN as 0x5002538c40778230, the kernel as naa.5002538c40778230
    and /dev/disk/by-id as wwn-0x5002538c40778230.
    """
    text = str(value or "").strip().lower()
    for prefix in ("wwn-", "0x", "naa.", "eui.", "nvme.", "uuid."):
        if text.startswith(prefix):
            text = text[len(prefix):]
    return text


def udev_properties(device_number):
    """udev's stored properties for a block device, such as ID_WWN."""
    properties = {}
    for line in (system.read("/run/udev/data/b" + device_number) or "").splitlines():
        if line.startswith("E:") and "=" in line:
            key, value = line[2:].split("=", 1)
            properties[key] = value
    return properties


def disk_paths():
    """Kernel disk name -> its name under /dev/disk/by-path."""
    paths = {}
    for entry in system.listdir("/dev/disk/by-path"):
        target = system.link_name("/dev/disk/by-path/" + entry)
        paths.setdefault(target, "/dev/disk/by-path/" + entry)
    return paths


def gather_disks(tools, pci_names, is_root):
    """One dict per disk, read from /sys/block, udev, lsblk and smartctl."""
    lsblk_rows = {}
    if tools.get("lsblk"):
        try:
            listing = json.loads(
                system.run([tools["lsblk"], "-J", "-d", "-o", "NAME,SERIAL,WWN,TRAN"]) or "{}")
        except ValueError:
            listing = {}
        lsblk_rows = {row.get("name"): row for row in listing.get("blockdevices", [])}
    by_path = disk_paths()

    disks = []
    for name in system.listdir("/sys/block"):
        base = "/sys/block/" + name
        sectors = system.to_int(system.read(base + "/size")) or 0
        if not DISK_NAME.match(name) or not sectors:
            continue  # not a disk, or an empty slot such as a virtual media drive
        row = lsblk_rows.get(name, {})
        udev = udev_properties(system.read(base + "/dev") or "")

        # Every identifier the OS offers; a record disk matches if it shares one.
        candidates = [
            row.get("serial"), row.get("wwn"),
            udev.get("ID_SERIAL_SHORT"), udev.get("ID_SCSI_SERIAL"),
            udev.get("ID_WWN"), udev.get("ID_WWN_WITH_EXTENSION"),
            system.read(base + "/wwid"), system.read(base + "/device/wwid"),
            system.read(base + "/device/serial"),
        ]
        vendor_raw = system.read(base + "/device/vendor")
        controller_vendor = None
        if name.startswith("nvme"):
            # An NVMe drive's maker is the PCI vendor of its controller.
            controller = system.link_name(base + "/device/device")
            controller_vendor = pci_names.get(controller, (None, None))[0]

        firmware = None
        if tools.get("smartctl") and is_root:
            found = re.search(r"^Firmware Version:\s*(\S.*)$",
                              system.run([tools["smartctl"], "-i", "/dev/" + name]), re.M)
            firmware = found.group(1).strip() if found else None

        disks.append({
            "name": name,
            "size_bytes": sectors * 512,
            "model": system.read(base + "/device/model"),
            # SCSI and SATA disks expose "rev" (4 characters), NVMe "firmware_rev".
            "rev": system.read(base + "/device/rev") or system.read(base + "/device/firmware_rev"),
            "firmware": firmware,
            # The inspection agent takes lsblk's serial first, then udev's.
            "serial": (row.get("serial") or udev.get("ID_SERIAL_SHORT") or udev.get("ID_SERIAL")
                       or system.read(base + "/device/serial")),
            "wwn": (udev.get("ID_WWN") or row.get("wwn")
                    or system.read(base + "/wwid") or system.read(base + "/device/wwid")),
            "ids": sorted({norm_id(value) for value in candidates} - {""}),
            "rotational": system.read(base + "/queue/rotational") == "1",
            "removable": system.read(base + "/removable") == "1",
            "transport": row.get("tran"),
            "by_path": by_path.get(name) or (
                "/dev/disk/by-path/" + udev["ID_PATH"] if udev.get("ID_PATH") else None),
            "vendor_raw": vendor_raw,
            "controller_vendor": controller_vendor,
        })
    return disks


# --------------------------------------------------------------------------
# CPU and memory
# --------------------------------------------------------------------------


def parse_cpu_list(text):
    """Number of CPUs in a kernel CPU list such as "0-63,128-191"."""
    count = 0
    for part in (text or "").split(","):
        if "-" in part:
            low, high = part.split("-", 1)
            count += int(high) - int(low) + 1
        elif part.strip():
            count += 1
    return count


def dmidecode_blocks(tools, kind):
    """Blocks of `dmidecode -t <kind>` as dicts; [] when dmidecode is missing."""
    if not tools.get("dmidecode"):
        return []
    blocks = []
    for chunk in system.run([tools["dmidecode"], "-t", kind]).split("\n\n"):
        fields = {}
        for line in chunk.splitlines():
            if line.startswith("\t") and not line.startswith("\t\t") and ":" in line:
                key, value = line.strip().split(":", 1)
                fields[key.strip()] = value.strip()
        if fields and chunk.lstrip().startswith("Handle"):
            blocks.append(fields)
    return blocks


def dmi_speed_hz(text):
    found = re.match(r"^([\d.]+)\s*(MHz|GHz)$", text or "")
    if not found:
        return None
    return int(float(found.group(1)) * (10**6 if found.group(2) == "MHz" else 10**9))


def dmi_size_bytes(text):
    """A dmidecode memory size. dmidecode's MB and GB are binary units."""
    found = re.match(r"^(\d+)\s*(kB|MB|GB|TB)$", text or "")
    if not found:
        return None
    return int(found.group(1)) * {"kB": 2**10, "MB": 2**20, "GB": 2**30, "TB": 2**40}[found.group(2)]


def cpuinfo_fields():
    """The first value of each key in /proc/cpuinfo."""
    fields = {}
    for line in (system.read("/proc/cpuinfo") or "").splitlines():
        if ":" in line:
            key, value = line.split(":", 1)
            fields.setdefault(key.strip(), value.strip())
    return fields


def sys_caches():
    """Exact size of each cache instance, from /sys, as text such as "48K"."""
    caches = {}
    base = "/sys/devices/system/cpu/cpu0/cache"
    for entry in system.listdir(base):
        level = system.read("%s/%s/level" % (base, entry))
        kind = system.read("%s/%s/type" % (base, entry))
        size = system.read("%s/%s/size" % (base, entry))
        if level == "1" and kind in ("Data", "Instruction"):
            caches["cache_l1" + kind[0].lower()] = size
        elif level in ("2", "3"):
            caches["cache_l" + level] = size
    return caches


def gather_cpu(tools, is_root):
    """Processor and architecture facts."""
    info = cpuinfo_fields()
    packages = set()
    for entry in system.listdir("/sys/devices/system/cpu"):
        package = system.read("/sys/devices/system/cpu/%s/topology/physical_package_id" % entry)
        if re.match(r"^cpu\d+$", entry) and package is not None:
            packages.add(package)
    sockets = []
    for block in dmidecode_blocks(tools, "processor") if is_root else []:
        status = block.get("Status") or ""
        sockets.append({
            "manufacturer": block.get("Manufacturer"),
            "version": block.get("Version"),
            "current_speed_hz": dmi_speed_hz(block.get("Current Speed")),
            "core_count": system.to_int(block.get("Core Count")),
            "thread_count": system.to_int(block.get("Thread Count")),
            "populated": "Populated" in status and "Unpopulated" not in status,
        })
    base_khz = system.to_int(system.read("/sys/devices/system/cpu/cpu0/cpufreq/base_frequency"))
    return {
        "arch": platform.machine(),
        "model_name": info.get("model name"),
        "vendor_id": info.get("vendor_id") or ARM_IMPLEMENTERS.get((info.get("CPU implementer") or "").lower()),
        "packages": len(packages) or None,
        "present": parse_cpu_list(system.read("/sys/devices/system/cpu/present")) or None,
        "online": parse_cpu_list(system.read("/sys/devices/system/cpu/online")) or None,
        "smt_control": system.read("/sys/devices/system/cpu/smt/control"),
        "cmdline": system.read("/proc/cmdline"),
        "base_frequency_hz": base_khz * 1000 if base_khz else None,
        "lscpu": system.run([tools["lscpu"]]) if tools.get("lscpu") else None,
        "caches_sys": sys_caches(),
        "dmi_sockets": sockets,
    }


def gather_memory(tools, is_root):
    """Installed memory (DMI, root only) and what the kernel has online."""
    dimms = []
    for block in dmidecode_blocks(tools, "17") if is_root else []:
        size = dmi_size_bytes(block.get("Size"))
        if size:
            dimms.append({"size": size, "type": block.get("Type"), "locator": block.get("Locator")})
    try:
        block_size = int(system.read("/sys/devices/system/memory/block_size_bytes") or "0", 16)
    except ValueError:
        block_size = 0
    online = sum(1 for entry in system.listdir("/sys/devices/system/memory")
                 if entry.startswith("memory")
                 and system.read("/sys/devices/system/memory/%s/online" % entry) == "1")
    total_kib = None
    for line in (system.read("/proc/meminfo") or "").splitlines():
        if line.startswith("MemTotal:"):
            total_kib = system.to_int(line.split()[1])
    return {
        "dimms": dimms,
        "dmi_total": sum(d["size"] for d in dimms) or None,
        "online_bytes": (online * block_size) or None,
        "memtotal_bytes": total_kib * 1024 if total_kib else None,
        "nvdimm_bus": bool(system.listdir("/sys/bus/nd/devices")),
    }


def gather_firmware():
    """BIOS, system and boot facts. The system serial is readable only by root."""
    dmi = "/sys/class/dmi/id/"
    return {
        "bios_vendor": system.read(dmi + "bios_vendor"),
        "bios_version": system.read(dmi + "bios_version"),
        "bios_date": system.read(dmi + "bios_date"),
        "sys_vendor": system.read(dmi + "sys_vendor"),
        "product_name": system.read(dmi + "product_name"),
        "product_serial": system.read(dmi + "product_serial"),
        "boot_mode": "uefi" if system.isdir("/sys/firmware/efi") else "bios",
    }


def gather():
    """Everything the check needs from this machine, as JSON-ready facts."""
    tools = system.find_tools([name for name, _package, _use in TOOLS])
    is_root = system.is_root()
    pci_names = lspci_names(tools)
    return {
        "kind": FACTS_KIND,
        "format_version": FACTS_VERSION,
        "hostname": platform.node(),
        "os": os_name(),
        "kernel": platform.release(),
        "is_root": is_root,
        "tools": tools,
        "cpu": gather_cpu(tools, is_root),
        "memory": gather_memory(tools, is_root),
        "pci_devices": gather_pci(pci_names),
        "infiniband_ports": gather_infiniband(),
        "firmware": gather_firmware(),
        "network_adapters": gather_network(tools, pci_names),
        "storage_devices": gather_disks(tools, pci_names, is_root),
    }


def is_facts(document):
    return isinstance(document, dict) and document.get("kind") == FACTS_KIND
