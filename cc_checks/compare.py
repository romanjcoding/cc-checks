"""Comparing: a plain diff of two node records in reference-repository format.

Ports are matched by MAC and disks by serial number, not by position. A value
that differs is a DIFF, unless MAY_DIFFER explains it. A value only one side
has is a NOTE: the machine could not measure it (often it needs root), has no
such part, or the record never had the field. A port or disk in the record
that the machine does not have is a DIFF.

Only a MAY_DIFFER match carries a reason; "record X, machine none" says the rest.
"""

from .doni_tables import COMPOSABLE_NODE_TYPES

DIFF, NOTE = "DIFF", "NOTE"

# How entries of a list are told apart. A few hand-written records lack MACs.
LIST_KEYS = {
    "network_adapters": lambda nic: nic.get("mac") or nic.get("device"),
    "storage_devices": lambda disk: disk.get("serial") or disk.get("wwn") or disk.get("device"),
}

# doni takes a port's rate from lshw, which caps it at 40 or 100 Gb/s.
LSHW_RATE_CAPS = (40 * 10**9, 100 * 10**9)

# Fields that can differ without the hardware changing: (field, when, why).
# A field covers everything under it; [] stands for any port or disk.
MAY_DIFFER = [
    ("gpu", lambda record, recorded, measured: record.get("node_type") in COMPOSABLE_NODE_TYPES,
     "GPUs on composable nodes are attached per lease"),
    ("network_adapters[].rate", lambda record, recorded, measured: recorded in LSHW_RATE_CAPS
     and (measured or 0) > recorded, "the record's rate is lshw's cap, not the port's speed"),
    ("storage_devices[].device", lambda record, recorded, measured: True,
     "the kernel can name disks in a different order on each boot"),
]


def diff(record, machine, path="", field=""):
    """(path, field, record value, machine value) for every value that differs.

    path names the exact port or disk, such as storage_devices[S3BSNX0J800427].rev;
    field is the same with [] in place of the name.
    """
    if isinstance(record, dict) and isinstance(machine, dict):
        for key in sorted(set(record) | set(machine)):
            dot = "." if path else ""
            yield from diff(record.get(key), machine.get(key), path + dot + key, field + dot + key)
    elif isinstance(record, list) and isinstance(machine, list) and path in LIST_KEYS:
        key = LIST_KEYS[path]
        recorded = {key(entry): entry for entry in record}
        measured = {key(entry): entry for entry in machine}
        for name in sorted(set(recorded) | set(measured), key=str):
            yield from diff(recorded.get(name), measured.get(name), "%s[%s]" % (path, name), field + "[]")
    elif record != machine:
        yield path, field, record, machine


def explain(record, field, recorded, measured):
    """(level, reason) for one difference."""
    if recorded is None or measured is None:
        missing_part = field.endswith("[]") and measured is None
        return (DIFF if missing_part else NOTE), ""
    for name, when, why in MAY_DIFFER:
        if (field == name or field.startswith(name + ".")) and when(record, recorded, measured):
            return NOTE, why
    return DIFF, ""


def compare(record, local):
    """Every difference between the record and this machine's record, as dicts."""
    found = []
    for path, field, recorded, measured in diff(record, local):
        level, why = explain(record, field, recorded, measured)
        found.append({"level": level, "field": path, "record": recorded, "machine": measured, "why": why})
    return found
