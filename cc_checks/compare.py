"""Comparing: a node's record against this machine, field by field.

Both sides are node records in reference-repository format: the record from
the reference API, and this machine as written by doni_output_rules. When the
facts behind the local record are available, they explain differences the
format cannot express: a port that is down rather than missing, memory
measured without root, SMT turned off in this OS.

Without facts, two records are compared as they stand. That also works for
two records of different nodes, or two versions of one record.

Each field gets a level:
    OK    they agree
    NOTE  they differ for a known reason, or the field could not be checked
    DIFF  they differ with no known reason: possible hardware drift
"""

import re

from . import doni_output_rules, doni_tables
from .gather import norm_id

OK, NOTE, DIFF = "OK", "NOTE", "DIFF"
RANK = {OK: 0, NOTE: 1, DIFF: 2}

# Node types whose GPUs sit on a PCIe fabric and can be attached or detached.
COMPOSABLE_NODE_TYPES = {"compute_liqid", "compute_gigaio"}

# lshw, which the record's NIC rate comes from, reports at most 40 Gb/s
# (the 2021 release distributions ship) or 100 Gb/s (B.02.20).
LSHW_RATE_CAPS = (40 * 10**9, 100 * 10**9)

TRANSPORT_INTERFACE = {"sata": "SATA", "ata": "SATA", "sas": "SAS", "nvme": "PCIe"}


def finding(level, field, record=None, machine=None, why=""):
    return {"level": level, "field": field, "record": record, "machine": machine, "why": why}


def item(identity, label, findings):
    level = max((f["level"] for f in findings), key=RANK.get, default=OK)
    return {"id": identity, "label": label, "level": level, "findings": findings}


def list_section(items, record_count, machine_count, notes=None):
    return {"record_count": record_count, "machine_count": machine_count, "items": items, "notes": notes or []}


def single_section(name, findings, label=""):
    return {"title": name, "items": [item(name, label, findings)], "notes": []}


def squash(text):
    """Lower case with runs of whitespace collapsed, for loose string compares."""
    return " ".join(str(text or "").lower().split())


def same_arch(a, b):
    """Hand-written records say "x86-64" where doni writes "x86_64"."""
    return bool(a and b) and str(a).replace("-", "_") == str(b).replace("-", "_")


def same_version(a, b):
    """Versions written differently: "2.8" and "2.8.0"."""
    def parts(text):
        items = str(text or "").strip().lower().split(".")
        while len(items) > 1 and items[-1] in ("0", "00"):
            items.pop()
        return items
    return bool(a and b) and parts(a) == parts(b)


def same_maker(a, b):
    """Two maker names that mean the same company ("Intel", "Intel Corporation")."""
    def canonical(name):
        return doni_tables.manufacturer(name) or (squash(name).split(" ") or [""])[0]
    return bool(a and b) and canonical(a) == canonical(b)


# --------------------------------------------------------------------------
# Network adapters
# --------------------------------------------------------------------------


def check_port(recorded, entry, port):
    """Findings for a record NIC and the local entry with its MAC.

    port: the facts for that port, or None when comparing two records.
    """
    out = []

    if recorded.get("device"):
        same = recorded["device"] == entry.get("device")
        out.append(finding(OK if same else NOTE, "device", recorded["device"], entry.get("device"),
                           "" if same else "interface names are chosen by the OS"))

    if recorded.get("interface"):
        same = recorded["interface"] == entry.get("interface")
        out.append(finding(OK if same else DIFF, "interface", recorded["interface"], entry.get("interface")))

    if recorded.get("driver"):
        # The part in brackets, as in "mlx5_core[ib_ipoib]", depends on the kernel.
        same = (re.sub(r"\[.*\]", "", recorded["driver"])
                == re.sub(r"\[.*\]", "", entry.get("driver") or ""))
        out.append(finding(OK if same else NOTE, "driver", recorded["driver"], entry.get("driver"),
                           "" if same else "the driver is software, so a different OS can load a different one"))

    for field in ("vendor", "model"):
        if not recorded.get(field):
            continue
        if not entry.get(field):
            out.append(finding(NOTE, field, recorded[field], None, "not checked: needs lspci"))
            continue
        same = (same_maker if field == "vendor" else lambda a, b: squash(a) == squash(b))(
            recorded[field], entry[field])
        out.append(finding(OK if same else NOTE, field, recorded[field], entry[field],
                           "" if same else "same MAC, so the card is the same; the name differs"))

    rate = recorded.get("rate")
    if port is not None:
        supported = port.get("max_supported_mbps") and port["max_supported_mbps"] * 10**6
        current = port.get("speed_mbps") and port["speed_mbps"] * 10**6
    else:
        supported, current = entry.get("rate"), None
    if rate and supported:
        if supported == rate:
            out.append(finding(OK, "rate", rate, supported))
        elif supported > rate and rate in LSHW_RATE_CAPS:
            out.append(finding(NOTE, "rate", rate, supported,
                               "the record comes from lshw, which reports at most 40 or 100 Gb/s"))
        else:
            out.append(finding(DIFF, "rate", rate, supported,
                               "fastest supported link mode; a different transceiver or cable changes it"))
        if current and current < min(rate, supported):
            out.append(finding(NOTE, "link speed", rate, current,
                               "the link is running slower than the port's rated speed"))
    elif rate and current:
        out.append(finding(OK if current == rate else NOTE, "rate", rate, current,
                           "" if current == rate else
                           "the current link speed; install ethtool to compare the fastest supported mode"))
    elif rate:
        out.append(finding(NOTE, "rate", rate, None, "not checked: needs ethtool, or the interface up"))

    # doni records only ports that had link, so enabled is true in a record.
    if recorded.get("enabled") is True:
        enabled = entry.get("enabled")
        if enabled is True:
            out.append(finding(OK, "enabled", True, True))
        elif enabled is False:
            out.append(finding(DIFF, "enabled", True, False,
                               "the port had link at inspection and has none now: cable or switch port"))
        else:
            out.append(finding(NOTE, "enabled", True, None,
                               "not checked: the interface is down in this OS, so link state is unknown"))
    return out


def compare_network(record, local, facts):
    recorded_nics = record.get("network_adapters") or []
    local_nics = {doni_tables.record_mac(nic.get("mac")): nic
                  for nic in local.get("network_adapters") or [] if nic.get("mac")}
    all_ports = [p for p in (facts or {}).get("network_adapters") or [] if p.get("mac")]
    ports = {doni_tables.record_mac(p["mac"]): p for p in all_ports if not p.get("virtual_function")}
    mac_unknown = [p["name"] for p in ports.values() if not p.get("mac_is_permanent")]

    items, used = [], set()
    for recorded in recorded_nics:
        key = doni_tables.record_mac(recorded.get("mac"))
        label = recorded.get("device") or "?"
        if not key:
            items.append(item("(no MAC)", label, [finding(
                NOTE, "presence", "listed", None, "the record has no MAC for this port, so it cannot be matched")]))
        elif key in local_nics or key in ports:
            used.add(key)
            # A port without link is left out of the local record, as doni would,
            # but the facts still describe it.
            entry = local_nics.get(key) or doni_output_rules.network_adapter(ports[key])
            items.append(item(key, entry.get("device") or label, check_port(recorded, entry, ports.get(key))))
        else:
            why = "no port on the machine has this MAC"
            if not facts:
                why = "no port with link has this MAC"
            elif mac_unknown:
                why += ("; %s may have a changed MAC (install ethtool to read the permanent one)"
                        % ", ".join(mac_unknown))
            items.append(item(key, label, [finding(DIFF, "presence", "listed", "not found", why)]))

    for key in sorted(set(local_nics) | set(ports)):
        if key in used:
            continue
        port, nic = ports.get(key), local_nics.get(key)
        name = (nic or {}).get("device") or (port or {}).get("name")
        if port and port.get("bus") != "pci":
            found = finding(NOTE, "presence", "not listed", "present",
                            "not a PCI device (%s), so not a fixed network card" % port.get("bus"))
        elif nic is not None:
            found = finding(DIFF, "presence", "not listed", "present, with link",
                            "the record should list every port that has link")
        else:
            found = finding(NOTE, "presence", "not listed",
                            "present, no link" if port.get("link") is False else "present, interface down",
                            "expected: the record only lists ports that had link at inspection")
        items.append(item(key, name, [found]))

    notes = []
    functions = sum(1 for p in all_ports if p.get("virtual_function"))
    if functions:
        notes.append("%d SR-IOV virtual function(s) ignored" % functions)
    machine_count = len(ports) if facts else len(local_nics)
    return list_section(items, len(recorded_nics), machine_count, notes)


# --------------------------------------------------------------------------
# Storage devices
# --------------------------------------------------------------------------


def gigabytes(size):
    return (size or 0) // 10**9


def same_model(a, b):
    """True if one model starts with the other; the kernel cuts SCSI models at 16 characters."""
    a, b = squash(a), squash(b)
    return bool(a and b) and (a.startswith(b) or b.startswith(a))


def media_type(text):
    """doni reads "HDD" as "Rotational"."""
    return "Rotational" if text in ("HDD", "Rotational") else text


def share_prefix(a, b):
    """True for identifiers where one extends the other, like a WWN and its extended form."""
    return a == b or (min(len(a), len(b)) >= 8 and (a.startswith(b) or b.startswith(a)))


def disk_ids(disk, disk_facts):
    ids = {norm_id(disk.get("serial")), norm_id(disk.get("wwn"))}
    ids.update((disk_facts or {}).get("ids") or [])
    return ids - {""}


def check_disk(recorded, disk, matched_by, disk_facts):
    """Findings for a record disk and the local disk it matched."""
    out = []
    ids = disk_ids(disk, disk_facts)

    if matched_by == "id":
        if recorded.get("serial"):
            same = norm_id(recorded["serial"]) in ids
            out.append(finding(OK if same else NOTE, "serial", recorded["serial"], disk.get("serial"),
                               "" if same else "matched on WWN; tools disagree on what a SAS disk's serial is"))
        if recorded.get("wwn"):
            same = any(share_prefix(norm_id(recorded["wwn"]), known) for known in ids)
            out.append(finding(OK if same else NOTE, "wwn", recorded["wwn"], disk.get("wwn"),
                               "" if same else "matched on serial number; the WWN is written differently"))
    elif recorded.get("serial") or recorded.get("wwn"):
        out.append(finding(DIFF, "serial", recorded.get("serial") or recorded.get("wwn"), disk.get("serial"),
                           "same model and size but a different serial: the disk was probably replaced"))
    else:
        out.append(finding(NOTE, "serial", None, disk.get("serial"),
                           "the record has no serial or WWN, so this was matched on model and size"))

    wanted_name = str(recorded.get("device") or "").replace("/dev/", "")
    out.append(finding(OK, "device", wanted_name, disk.get("device"),
                       "" if wanted_name == disk.get("device") else "disk names are assigned at boot and may change"))

    same = gigabytes(recorded.get("size")) == gigabytes(disk.get("size"))
    out.append(finding(OK if same else DIFF, "size", recorded.get("size"), disk.get("size"),
                       "" if same else "compared in whole GB"))

    if recorded.get("model"):
        out.append(finding(OK if same_model(recorded["model"], disk.get("model")) else DIFF,
                           "model", recorded["model"], disk.get("model")))

    if recorded.get("media_type"):
        same = media_type(recorded["media_type"]) == media_type(disk.get("media_type"))
        out.append(finding(OK if same else DIFF, "media_type", recorded["media_type"], disk.get("media_type")))

    if recorded.get("interface"):
        # Accept doni's guess from the device path, or what the kernel says the transport is.
        accepted = {disk.get("interface"), TRANSPORT_INTERFACE.get((disk_facts or {}).get("transport") or "")}
        if recorded["interface"] in accepted:
            out.append(finding(OK, "interface", recorded["interface"], recorded["interface"]))
        else:
            out.append(finding(NOTE, "interface", recorded["interface"], disk.get("interface"),
                               "the record guesses this from the device path, so a SATA disk "
                               "on a SAS controller reads SAS"))

    if recorded.get("rev"):
        wanted = str(recorded["rev"]).strip()
        got = str(disk.get("rev") or "").strip()
        shorter, longer = sorted((wanted, got), key=len)
        if wanted == got:
            out.append(finding(OK, "rev", wanted, got))
        elif len(shorter) >= 4 and (longer.endswith(shorter) or longer.startswith(shorter)):
            # The kernel shows only part of a SATA disk's version; smartctl shows all of it.
            out.append(finding(OK, "rev", wanted, got, "one side holds only part of the version"
                               if got == longer or (disk_facts or {}).get("firmware") else
                               "the kernel shows only part of it; smartctl as root shows all"))
        else:
            out.append(finding(DIFF, "rev", wanted, got or None, "firmware revision"))

    if recorded.get("vendor"):
        if not disk.get("vendor"):
            out.append(finding(NOTE, "vendor", recorded["vendor"], None,
                               "not checked: the OS reports no maker for this disk"))
        else:
            same = same_maker(recorded["vendor"], disk["vendor"])
            out.append(finding(OK if same else NOTE, "vendor", recorded["vendor"], disk["vendor"],
                               "" if same else "same serial, so the disk is the same; the name differs"))
    return out


def compare_storage(record, local, facts):
    recorded_disks = record.get("storage_devices") or []
    local_disks = list(local.get("storage_devices") or [])
    disk_facts = {d.get("name"): d for d in (facts or {}).get("storage_devices") or []}
    free = list(local_disks)
    matches = {}  # index of record disk -> (local disk, how it matched)

    # First by serial number or WWN, which identify one physical disk, then by
    # model and size: hand-written records have no serial, and a replaced disk
    # has a new one.
    for exact in (True, False):
        for index, recorded in enumerate(recorded_disks):
            if index in matches:
                continue
            keys = {norm_id(recorded.get("serial")), norm_id(recorded.get("wwn"))} - {""}
            for disk in free:
                ids = disk_ids(disk, disk_facts.get(disk.get("device")))
                hit = bool(keys & ids) if exact else any(share_prefix(k, i) for k in keys for i in ids)
                if hit:
                    matches[index] = (disk, "id")
                    free.remove(disk)
                    break
    for index, recorded in enumerate(recorded_disks):
        if index in matches:
            continue
        for disk in free:
            if same_model(recorded.get("model"), disk.get("model")) and \
                    gigabytes(recorded.get("size")) == gigabytes(disk.get("size")):
                matches[index] = (disk, "model")
                free.remove(disk)
                break

    items = []
    for index, recorded in enumerate(recorded_disks):
        identity = recorded.get("serial") or recorded.get("wwn") or "(no serial)"
        if index in matches:
            disk, matched_by = matches[index]
            items.append(item(identity, disk.get("device"),
                              check_disk(recorded, disk, matched_by, disk_facts.get(disk.get("device")))))
        else:
            label = ("%s %s" % (recorded.get("device") or "?", recorded.get("model") or "")).strip()
            items.append(item(identity, label, [finding(
                DIFF, "presence", "listed", "not found",
                "no disk on the machine has this serial, WWN, or model and size")]))

    for disk in free:
        about = disk_facts.get(disk.get("device")) or {}
        label = ("%s %s" % (disk.get("device"), disk.get("model") or "")).strip()
        if about.get("removable") or about.get("transport") in ("usb", "iscsi", "fc"):
            found = finding(NOTE, "presence", "not listed", "present",
                            "removable or network-attached (%s), so not the node's fixed hardware"
                            % (about.get("transport") or "removable"))
        else:
            found = finding(DIFF, "presence", "not listed", "present",
                            "%d GB disk on the machine that the record does not list" % gigabytes(disk.get("size")))
        items.append(item(disk.get("serial") or disk.get("wwn") or "(no serial)", label, [found]))

    return list_section(items, len(recorded_disks), len(local_disks))


# --------------------------------------------------------------------------
# CPU and memory
# --------------------------------------------------------------------------


def _cpu_facts(facts):
    return (facts or {}).get("cpu")


def _has_dmi(facts):
    return bool((_cpu_facts(facts) or {}).get("dmi_sockets"))


def compare_architecture(record, local, facts):
    wanted, got = record.get("architecture") or {}, local.get("architecture") or {}
    cpu = _cpu_facts(facts)
    approximate = cpu is not None and not _has_dmi(facts)
    out = []
    if wanted.get("platform_type"):
        out.append(finding(OK if same_arch(wanted["platform_type"], got.get("platform_type")) else DIFF,
                           "platform_type", wanted["platform_type"], got.get("platform_type")))

    if wanted.get("smp_size") is not None:
        if got.get("smp_size") is None:
            out.append(finding(NOTE, "smp_size", wanted["smp_size"], None, "not checked: no socket information"))
        else:
            same = got["smp_size"] == wanted["smp_size"]
            out.append(finding(OK if same else DIFF, "smp_size", wanted["smp_size"], got["smp_size"],
                               "" if same or not approximate else
                               "counted from CPU topology, because there was no DMI data (needs root and dmidecode)"))

    if wanted.get("smt_size") is not None and got.get("smt_size") is not None:
        same = got["smt_size"] == wanted["smt_size"]
        limited = approximate and (
            cpu.get("smt_control") in ("off", "forceoff")
            or re.search(r"\b(nosmt|maxcpus=|nr_cpus=)", cpu.get("cmdline") or ""))
        if same:
            out.append(finding(OK, "smt_size", wanted["smt_size"], got["smt_size"]))
        elif limited and got["smt_size"] < wanted["smt_size"]:
            out.append(finding(NOTE, "smt_size", wanted["smt_size"], got["smt_size"],
                               "the OS has SMT or CPUs turned off (%s); the record counts hardware threads"
                               % (cpu.get("smt_control") or "kernel command line")))
        else:
            out.append(finding(DIFF, "smt_size", wanted["smt_size"], got["smt_size"],
                               "hardware threads the kernel found" if approximate
                               else "sum of DMI thread counts, the same source the record uses"))
    if cpu and cpu.get("online") and cpu.get("present") and cpu["online"] < cpu["present"]:
        out.append(finding(NOTE, "online CPUs", cpu["present"], cpu["online"], "some CPUs are offline in this OS"))
    return out


def processor_model(processor):
    """The CPU model; hand-written records say "Intel Xeon" and put the full name in other_description."""
    if processor.get("model") == "Intel Xeon" and processor.get("other_description"):
        return processor["other_description"]
    return processor.get("model")


def compare_processor(record, local, facts):
    wanted, got = record.get("processor") or {}, local.get("processor") or {}
    approximate = _cpu_facts(facts) is not None and not _has_dmi(facts)
    out = []
    model = processor_model(wanted)

    if wanted.get("instruction_set"):
        out.append(finding(OK if same_arch(wanted["instruction_set"], got.get("instruction_set")) else DIFF,
                           "instruction_set", wanted["instruction_set"], got.get("instruction_set")))

    if model:
        got_model = processor_model(got)
        if squash(model) == squash(got_model):
            out.append(finding(OK, "model", model, got_model))
        elif approximate or not got_model:
            out.append(finding(NOTE, "model", model, got_model,
                               "the record uses the DMI name; ARM CPUs and some others use a different name "
                               "in /proc/cpuinfo. Run as root with dmidecode to compare exactly"))
        else:
            out.append(finding(DIFF, "model", model, got_model))
        versions = sorted({s.get("version") for s in (_cpu_facts(facts) or {}).get("dmi_sockets") or []
                           if s.get("version")})
        if len(versions) > 1:
            out.append(finding(DIFF, "mixed models", model, ", ".join(versions),
                               "the sockets hold different CPU models"))

    if wanted.get("vendor"):
        if not got.get("vendor"):
            out.append(finding(NOTE, "vendor", wanted["vendor"], None, "not checked: no vendor information"))
        else:
            same = same_maker(wanted["vendor"], got["vendor"])
            out.append(finding(OK if same else (NOTE if approximate else DIFF), "vendor",
                               wanted["vendor"], got["vendor"], "" if same or not approximate else
                               "the ARM implementer code can name the core designer, not the chip maker"))

    if wanted.get("clock_speed"):
        if not got.get("clock_speed"):
            out.append(finding(NOTE, "clock_speed", wanted["clock_speed"], None,
                               "not checked: run as root with dmidecode"))
        else:
            same = got["clock_speed"] == wanted["clock_speed"]
            out.append(finding(OK if same else NOTE, "clock_speed", wanted["clock_speed"], got["clock_speed"],
                               "" if same else "compared with the base frequency; run as root for the DMI value"
                               if approximate else "a BIOS setting can change the speed DMI reports"))

    exact = doni_output_rules.exact_caches((_cpu_facts(facts) or {}).get("caches_sys"))
    for key in ("cache_l1d", "cache_l1i", "cache_l2", "cache_l3"):
        if wanted.get(key) is None:
            continue
        target, mine = wanted[key], got.get(key)
        if mine == target or exact.get(key) == target:
            out.append(finding(OK, key, target, mine if mine == target else exact[key]))
        elif mine and abs(mine - target) <= target * 0.05:
            out.append(finding(OK, key, target, mine,
                               "within 5%: the record divides lscpu's rounded total"))
        elif mine:
            out.append(finding(DIFF, key, target, mine, "cache size per instance"))
        else:
            out.append(finding(NOTE, key, target, None, "not checked: the OS reports no cache size"))
    return out


def compare_memory(record, local, facts):
    wanted = (record.get("main_memory") or {}).get("ram_size")
    got = (local.get("main_memory") or {}).get("ram_size")
    if not wanted:
        return []
    if not got:
        return [finding(NOTE, "ram_size", wanted, None, "not checked: no memory information")]
    gib = 2**30
    # Some hand-written records hold decimal gigabytes but are labelled GiB.
    targets = {wanted}
    if wanted % 10**9 == 0 and wanted % gib != 0:
        targets.add(wanted // 10**9 * gib)
    memory = (facts or {}).get("memory")
    special = (memory or {}).get("nvdimm_bus") or record.get("node_type") == "compute_nvdimm"

    if got in targets:
        return [finding(OK, "ram_size", wanted, got, "" if got == wanted else "the record was written in decimal GB")]

    if memory is None or memory.get("dmi_total"):
        # Exact: installed DIMMs from DMI, or a record compared as it stands.
        seen = [v for v in ((memory or {}).get("online_bytes"), (memory or {}).get("memtotal_bytes")) if v]
        if any(abs(v - wanted) <= wanted * 0.01 for v in seen):
            return [finding(NOTE, "ram_size", wanted, got,
                            "the record holds memory as an OS saw it, not the installed DIMMs (old record)")]
        why = "sum of installed DIMMs from DMI, the same data lshw reads" if memory else ""
        if special and memory:
            why += "; this node has persistent memory, which DMI lists as DIMMs"
        return [finding(DIFF, "ram_size", wanted, got, why)]

    # Approximate: memory the kernel has online, measured without root.
    nearest = min(targets, key=lambda t: abs(t - got))
    if abs(got - nearest) <= nearest * 0.03:
        return [finding(OK, "ram_size", wanted, got,
                        "compared within 3% using what the kernel sees; run as root with dmidecode for exact")]
    if special:
        return [finding(NOTE, "ram_size", wanted, got,
                        "persistent memory changes what the OS sees; run as root with dmidecode")]
    if got > nearest and (record.get("architecture") or {}).get("platform_type") == "aarch64":
        return [finding(NOTE, "ram_size", wanted, got,
                        "on Grace Hopper the GPU's memory can show up as system memory")]
    return [finding(DIFF, "ram_size", wanted, got,
                    "what the kernel sees, more than 3% from the record; run as root with dmidecode to confirm")]


# --------------------------------------------------------------------------
# GPU, FPGA, InfiniBand
# --------------------------------------------------------------------------


def model_core(name):
    """The part of a pci.ids name in brackets, the product name: "GA100 [A100 PCIe 40GB]"."""
    found = re.search(r"\[([^\]]+)\]\s*$", name or "")
    return squash(found.group(1) if found else name)


def contains_word(longer, shorter):
    """True if the words of shorter appear in a row in longer: "P100" in "GP100GL [Tesla P100 SXM2 16GB]"."""
    words, part = re.findall(r"[a-z0-9]+", squash(longer)), re.findall(r"[a-z0-9]+", squash(shorter))
    return bool(part) and any(words[i:i + len(part)] == part for i in range(len(words)))


def compare_gpu(record, local, facts):
    wanted, got = record.get("gpu"), local.get("gpu") or {"gpu": False}
    if not wanted:
        return [finding(NOTE, "gpu", None, None, "the record has no gpu field (hand-written record)")]
    composable = record.get("node_type") in COMPOSABLE_NODE_TYPES
    devices = doni_output_rules.gpu_devices((facts or {}).get("pci_devices") or [])
    out = []

    has = bool(got.get("gpu"))
    if bool(wanted.get("gpu")) != has:
        out.append(finding(NOTE if composable else DIFF, "gpu", wanted.get("gpu"), has,
                           "GPUs on a PCIe fabric can be attached and detached" if composable else ""))
    else:
        out.append(finding(OK, "gpu", wanted.get("gpu"), has))
    if not wanted.get("gpu") and not has:
        return out

    if wanted.get("gpu_count") is not None:
        count = got.get("gpu_count") or 0
        same = count == wanted["gpu_count"]
        out.append(finding(OK if same else (NOTE if composable else DIFF), "gpu_count", wanted["gpu_count"], count,
                           "" if same else "GPUs on a PCIe fabric can be attached and detached" if composable
                           else "display-class PCI devices, counted as the record counts them"))

    dead = [d["slot"] for d in devices if d.get("revision") == "ff"]
    if dead:
        out.append(finding(DIFF, "responding", "yes", "no: " + ", ".join(dead),
                           "PCI revision ff: the GPU is not answering (often called fallen off the bus)"))

    if wanted.get("gpu_model") and has:
        names = [doni_tables.gpu_model_name(d["vendor_id"], d["device_id"], d.get("device_name"))
                 for d in devices] or [got.get("gpu_model")]
        if not any(names):
            out.append(finding(NOTE, "gpu_model", wanted["gpu_model"], None, "not checked: needs lspci"))
        elif squash(wanted["gpu_model"]) in ("nvidia corporation", ""):
            out.append(finding(NOTE, "gpu_model", wanted["gpu_model"], names[0],
                               "the record has no model: pci.ids had no name for it at inspection"))
        elif any(model_core(wanted["gpu_model"]) == model_core(n) for n in names if n):
            out.append(finding(OK, "gpu_model", wanted["gpu_model"], names[0]))
        elif any(contains_word(n, wanted["gpu_model"]) or contains_word(wanted["gpu_model"], n)
                 for n in names if n):
            out.append(finding(NOTE, "gpu_model", wanted["gpu_model"], names[0],
                               "one name contains the other; hand-written records use short names"))
        else:
            out.append(finding(DIFF, "gpu_model", wanted["gpu_model"], ", ".join(sorted({n or "?" for n in names})),
                               "compared on the bracketed name from pci.ids"))
        if len(set(names)) > 1:
            out.append(finding(NOTE, "mixed models", wanted["gpu_model"], ", ".join(sorted({n or "?" for n in names})),
                               "the record keeps only the first GPU's model"))

    if wanted.get("gpu_vendor") and got.get("gpu_vendor"):
        out.append(finding(OK if same_maker(wanted["gpu_vendor"], got["gpu_vendor"]) else DIFF,
                           "gpu_vendor", wanted["gpu_vendor"], got["gpu_vendor"]))
    return out


def compare_fpga(record, local, facts):
    wanted, got = record.get("fpga"), local.get("fpga")
    if not wanted and not got:
        return [finding(OK, "fpga", None, None)]
    if not wanted:
        return [finding(DIFF, "fpga", None, "%s %s" % (got.get("board_vendor"), got.get("board_model")),
                        "a processing-accelerator PCI device (class 12) the record does not list")]
    if not got:
        return [finding(DIFF, "fpga", wanted.get("board_model"), None, "no FPGA on the PCI bus")]
    out = []
    if got.get("board_vendor"):
        out.append(finding(OK if same_maker(wanted.get("board_vendor"), got["board_vendor"]) else DIFF,
                           "board_vendor", wanted.get("board_vendor"), got["board_vendor"]))
    if got.get("board_model"):
        same = squash(wanted.get("board_model")) == squash(got["board_model"])
        out.append(finding(OK if same else NOTE, "board_model", wanted.get("board_model"), got["board_model"],
                           "" if same else "an FPGA's PCI ID changes with the design loaded on it"))
    return out or [finding(NOTE, "fpga", wanted.get("board_model"), None, "not checked: names need lspci")]


def compare_infiniband(record, local, facts):
    if "infiniband" not in record:
        return [finding(NOTE, "infiniband", None, None, "the record has no infiniband field")]
    ib_ports = [p for p in (facts or {}).get("infiniband_ports") or [] if p.get("link_layer") == "InfiniBand"]
    active = [p for p in ib_ports if "ACTIVE" in (p.get("state") or "")]
    has = bool(local.get("infiniband"))  # an IPoIB interface with link, as doni decides
    if record["infiniband"]:
        if has:
            return [finding(OK, "infiniband", True, True)]
        if active:
            return [finding(OK, "infiniband", True, True,
                            "port active in /sys/class/infiniband; this OS has no IPoIB interface up")]
        if ib_ports:
            return [finding(NOTE, "infiniband", True, "present, no link",
                            "an InfiniBand port exists but has no link")]
        return [finding(DIFF, "infiniband", True, False,
                        "no InfiniBand port in /sys/class/infiniband or the network interfaces")]
    if has or active:
        where = ", ".join("%s/%s" % (p["device"], p["port"]) for p in active) or "an IPoIB interface"
        return [finding(DIFF, "infiniband", False, True,
                        "an InfiniBand port is active (%s); the record says the node has none" % where)]
    if ib_ports:
        return [finding(NOTE, "infiniband", False, "present, no link",
                        "an InfiniBand port exists without link; the record only counts ports with link")]
    return [finding(OK, "infiniband", False, False)]


# --------------------------------------------------------------------------
# BIOS, chassis, boot mode
# --------------------------------------------------------------------------


def compare_bios(record, local, facts):
    wanted, got = record.get("bios") or {}, local.get("bios") or {}
    if not got:
        return [finding(NOTE, "bios", None, None, "not checked: the OS shows no DMI data in /sys/class/dmi/id")]
    out = []
    if wanted.get("vendor") and got.get("vendor"):
        out.append(finding(OK if same_maker(wanted["vendor"], got["vendor"]) else DIFF,
                           "vendor", wanted["vendor"], got["vendor"]))
    if wanted.get("version"):
        if squash(wanted["version"]) == squash(got.get("version")):
            out.append(finding(OK, "version", wanted["version"], got.get("version")))
        elif same_version(wanted["version"], got.get("version")):
            out.append(finding(OK, "version", wanted["version"], got.get("version"),
                               "the same version, written differently"))
        else:
            out.append(finding(DIFF, "version", wanted["version"], got.get("version"),
                               "firmware changed since the record was written"))
    if wanted.get("release_date") and got.get("release_date"):
        same = doni_tables.bios_date(wanted["release_date"]) == doni_tables.bios_date(got["release_date"])
        out.append(finding(OK if same else DIFF, "release_date", wanted["release_date"], got["release_date"]))
    return out


def compare_chassis(record, local, facts):
    wanted, got = record.get("chassis") or {}, local.get("chassis") or {}
    if not got:
        return [finding(NOTE, "chassis", None, None, "not checked: the OS shows no DMI data in /sys/class/dmi/id")]
    out = []
    if wanted.get("manufacturer"):
        if got.get("manufacturer"):
            same = same_maker(wanted["manufacturer"], got["manufacturer"])
            out.append(finding(OK if same else DIFF, "manufacturer", wanted["manufacturer"], got["manufacturer"]))
        else:
            out.append(finding(NOTE, "manufacturer", wanted["manufacturer"], None,
                               "the machine's maker is not one doni knows"))
    if wanted.get("name") and got.get("name"):
        same = (doni_tables.chassis_model(wanted["name"]) or squash(wanted["name"])) == \
               (doni_tables.chassis_model(got["name"]) or squash(got["name"]))
        out.append(finding(OK if same else DIFF, "name", wanted["name"], got["name"]))
    if wanted.get("serial") and wanted["serial"] not in ("-", "Not Specified"):
        if got.get("serial"):
            same = squash(got["serial"]) == squash(wanted["serial"])
            out.append(finding(OK if same else DIFF, "serial", wanted["serial"], got["serial"],
                               "" if same else "a new system serial usually means a replaced motherboard"))
        else:
            out.append(finding(NOTE, "serial", wanted["serial"], None,
                               "not checked: /sys/class/dmi/id/product_serial is readable only by root"))
    return out


def compare_boot_mode(record, local, facts):
    if not record.get("boot_mode"):
        return []
    return [finding(OK if record["boot_mode"] == local.get("boot_mode") else DIFF,
                    "boot_mode", record["boot_mode"], local.get("boot_mode"))]


# --------------------------------------------------------------------------
# Everything
# --------------------------------------------------------------------------

SINGLE_SECTIONS = [
    ("architecture", compare_architecture),
    ("processor", compare_processor),
    ("main_memory", compare_memory),
    ("gpu", compare_gpu),
    ("fpga", compare_fpga),
    ("infiniband", compare_infiniband),
    ("bios", compare_bios),
    ("chassis", compare_chassis),
    ("boot_mode", compare_boot_mode),
]


def compare(record, local, facts=None):
    """Compare a record with the local node; facts, when given, explain differences."""
    sections = {}
    for name, check in SINGLE_SECTIONS:
        findings = check(record, local, facts)
        if findings:  # nothing in the record to compare: leave the section out
            label = (record.get("processor") or {}).get("model") or "" if name == "processor" else ""
            sections[name] = single_section(name, findings, label)
    sections["network_adapters"] = compare_network(record, local, facts)
    sections["storage_devices"] = compare_storage(record, local, facts)
    counts = {OK: 0, NOTE: 0, DIFF: 0}
    for section in sections.values():
        for entry in section["items"]:
            for found in entry["findings"]:
                counts[found["level"]] += 1
    return {"sections": sections, "counts": counts}
