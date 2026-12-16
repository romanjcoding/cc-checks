"""Gathering: what the running OS says about the hardware.

gather() returns plain, JSON-ready "facts": raw measurements plus how they
were obtained (root or not, which tools). Nothing here decides what a record
should say; doni_output_rules turns facts into a record. --json prints them.
"""

import json
import platform
import re

from . import system

# Tool -> Ubuntu package. smartctl (disk firmware) and dmidecode (CPU model,
# clock speed, memory) are used only as root.
TOOLS = {"lsblk": "util-linux", "lscpu": "util-linux", "ethtool": "ethtool",
         "lspci": "pciutils", "smartctl": "smartmontools", "dmidecode": "dmidecode"}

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
    """Every responding PCI function: class, vendor and device ids, lspci names."""
    devices = []
    for slot in system.listdir("/sys/bus/pci/devices"):
        base = "/sys/bus/pci/devices/" + slot
        # The vendor and class files are filled in at boot; config is read from
        # the device now. One that has stopped responding, such as a GPU that
        # has fallen off the bus, reads as all ones.
        if system.read_bytes(base + "/config", 2) == b"\xff\xff":
            continue
        vendor_name, device_name = pci_names.get(slot, (None, None))
        devices.append({
            "slot": slot,
            "class": (system.read(base + "/class") or "").replace("0x", ""),
            "vendor_id": (system.read(base + "/vendor") or "").replace("0x", ""),
            "device_id": (system.read(base + "/device") or "").replace("0x", ""),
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


def permanent_mac(name, base, ethtool):
    """The MAC burned into the port, which is the one the record holds.

    A bond, or a user, can change a port's current MAC, so that comes last.
    """
    if ethtool:
        found = re.search(r"Permanent address:\s*([0-9A-Fa-f:]+)", system.run([ethtool, "-P", name]))
        if found and found.group(1).strip("0:"):
            return found.group(1).lower()
    return (system.read(base + "/bonding_slave/perm_hwaddr") or system.read(base + "/address") or "").lower()


def link_state(base):
    """(link, speed in Mb/s).

    The kernel won't report carrier while an interface is down, so link is
    None (unknown) unless the interface is up.
    """
    try:
        admin_up = bool(int(system.read(base + "/flags") or "0", 16) & 1)  # IFF_UP
    except ValueError:
        admin_up = False
    carrier = system.read(base + "/carrier")
    link = (carrier == "1") if (admin_up and carrier in ("0", "1")) else None
    speed = system.to_int(system.read(base + "/speed")) if link else None
    return link, (speed if speed and speed > 0 else None)


def driver_name(name, base, ethtool):
    """The driver as lshw, and so doni, reports it.

    lshw asks ethtool, which says "mlx5_core[ib_ipoib]" for an IPoIB port
    where /sys only says mlx5_core.
    """
    if ethtool:
        found = re.search(r"^driver:\s*(\S+)", system.run([ethtool, "-i", name]), re.M)
        if found:
            return found.group(1)
    return system.link_name(base + "/device/driver") if system.exists(base + "/device/driver") else None


def gather_network(tools, pci_names):
    """One dict per hardware network port, read from /sys/class/net."""
    ethtool = tools.get("ethtool")
    ports = []
    for name in system.listdir("/sys/class/net"):
        base = "/sys/class/net/" + name
        if not system.exists(base + "/device"):
            continue  # software interface: lo, bridge, bond, vlan, veth, ...
        on_pci = system.link_name(base + "/device/subsystem") == "pci"
        vendor, model = pci_names.get(system.link_name(base + "/device") if on_pci else None, (None, None))
        link_type = system.read(base + "/type")
        link, speed = link_state(base)
        ports.append({
            "name": name,
            "mac": permanent_mac(name, base, ethtool),
            "interface": {"1": "Ethernet", "32": "InfiniBand"}.get(link_type, "type " + str(link_type)),
            "driver": driver_name(name, base, ethtool),
            "vendor": vendor,
            "model": model,
            "link": link,
            "speed_mbps": speed,
            "max_supported_mbps": max_supported_mbps(system.run([ethtool, name])) if ethtool else None,
            "virtual_function": system.exists(base + "/device/physfn"),
        })
    return ports


# --------------------------------------------------------------------------
# Disks
# --------------------------------------------------------------------------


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


def lsblk_rows(tools):
    """Disk name -> lsblk's serial number and WWN."""
    if not tools.get("lsblk"):
        return {}
    try:
        listing = json.loads(system.run([tools["lsblk"], "-J", "-d", "-o", "NAME,SERIAL,WWN"]) or "{}")
    except ValueError:
        return {}
    return {row.get("name"): row for row in listing.get("blockdevices", [])}


def disk_ids(base, row, udev):
    """(serial, wwn), looked up in the order the inspection agent uses."""
    serial = (row.get("serial") or udev.get("ID_SERIAL_SHORT") or udev.get("ID_SERIAL")
              or system.read(base + "/device/serial"))
    wwn = (udev.get("ID_WWN") or row.get("wwn")
           or system.read(base + "/wwid") or system.read(base + "/device/wwid"))
    return serial, wwn


def kernel_rev(base, vendor_raw):
    """The firmware version the kernel shows, when it shows all of it.

    SAS disks have it in full as rev and NVMe drives as firmware_rev. A SATA
    disk ("ATA") shows only the last 4 characters, too little to compare.
    """
    if vendor_raw != "ATA":
        rev = system.read(base + "/device/rev")
        if rev:
            return rev
    return system.read(base + "/device/firmware_rev")


def smartctl_firmware(smartctl, name):
    """The full firmware version from `smartctl -i`, which needs root."""
    found = re.search(r"^Firmware Version:\s*(\S.*)$", system.run([smartctl, "-i", "/dev/" + name]), re.M)
    return found.group(1).strip() if found else None


def gather_disks(tools, pci_names, is_root):
    """One dict per disk, read from /sys/block, udev, lsblk and smartctl."""
    rows, by_path = lsblk_rows(tools), disk_paths()
    disks = []
    for name in system.listdir("/sys/block"):
        base = "/sys/block/" + name
        sectors = system.to_int(system.read(base + "/size")) or 0
        if not DISK_NAME.match(name) or not sectors:
            continue  # not a disk, or an empty slot such as a virtual media drive
        udev = udev_properties(system.read(base + "/dev") or "")
        serial, wwn = disk_ids(base, rows.get(name, {}), udev)
        vendor_raw = system.read(base + "/device/vendor")
        disks.append({
            "name": name,
            "size_bytes": sectors * 512,
            "model": system.read(base + "/device/model"),
            "rev": kernel_rev(base, vendor_raw),
            "firmware": smartctl_firmware(tools["smartctl"], name) if tools.get("smartctl") and is_root else None,
            "serial": serial,
            "wwn": wwn,
            "rotational": system.read(base + "/queue/rotational") == "1",
            "by_path": by_path.get(name) or (
                "/dev/disk/by-path/" + udev["ID_PATH"] if udev.get("ID_PATH") else None),
            "vendor_raw": vendor_raw,
            # An NVMe drive's maker is the PCI vendor of its controller.
            "controller_vendor": (pci_names.get(system.link_name(base + "/device/device"), (None, None))[0]
                                  if name.startswith("nvme") else None),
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
        sockets.append({
            "manufacturer": block.get("Manufacturer"),
            "version": block.get("Version"),
            "current_speed_hz": dmi_speed_hz(block.get("Current Speed")),
            "thread_count": system.to_int(block.get("Thread Count")),
        })
    base_khz = system.to_int(system.read("/sys/devices/system/cpu/cpu0/cpufreq/base_frequency"))
    return {
        "arch": platform.machine(),
        "model_name": info.get("model name"),
        "vendor_id": info.get("vendor_id") or ARM_IMPLEMENTERS.get((info.get("CPU implementer") or "").lower()),
        "packages": len(packages) or None,
        "present": parse_cpu_list(system.read("/sys/devices/system/cpu/present")) or None,
        "base_frequency_hz": base_khz * 1000 if base_khz else None,
        "lscpu": system.run([tools["lscpu"]]) if tools.get("lscpu") else None,
        "dmi_sockets": sockets,
    }


def gather_memory(tools, is_root):
    """Installed memory: the DIMM sizes in DMI, readable only by root."""
    sizes = [dmi_size_bytes(block.get("Size")) for block in (dmidecode_blocks(tools, "17") if is_root else [])]
    return {"dmi_total": sum(size for size in sizes if size) or None}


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
    tools = system.find_tools(list(TOOLS))
    is_root = system.is_root()
    pci_names = lspci_names(tools)
    return {
        "hostname": platform.node(),
        "os": os_name(),
        "kernel": platform.release(),
        "is_root": is_root,
        "tools": tools,
        "cpu": gather_cpu(tools, is_root),
        "memory": gather_memory(tools, is_root),
        "pci_devices": gather_pci(pci_names),
        "firmware": gather_firmware(),
        "network_adapters": gather_network(tools, pci_names),
        "storage_devices": gather_disks(tools, pci_names, is_root),
    }

