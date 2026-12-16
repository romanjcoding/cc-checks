"""Reporting: the differences as text for people, or as JSON for programs."""

import json

from . import __version__
from .compare import DIFF, NOTE
from .gather import TOOLS


def show(value):
    """A value as it appears in a record; a whole port or disk by its name."""
    if value is None:
        return "none"
    if isinstance(value, dict):
        return " ".join(str(value[key]) for key in ("device", "model") if value.get(key)) or "present"
    return json.dumps(value)


def render(record, source, local, facts, found):
    lines = ["cc-checks %s: hardware drift check" % __version__, ""]
    lines.append("Node:     %s (%s, %s)" % (
        record.get("uid", "?"), record.get("node_name", "?"), record.get("node_type", "?")))
    lines.append("Record:   %s" % source)
    if facts:
        lines.append("Machine:  %s, %s, kernel %s, %s" % (
            facts.get("hostname"), facts.get("os"), facts.get("kernel"),
            "run as root" if facts.get("is_root") else "not run as root"))
    else:
        lines.append("Machine:  a saved record, %s" % local.get("uid", "?"))
    lines.append("")
    for entry in found:
        why = " (%s)" % entry["why"] if entry["why"] else ""
        lines.append("%-4s  %s: record %s, machine %s%s" % (
            entry["level"], entry["field"], show(entry["record"]), show(entry["machine"]), why))
    if not found:
        lines.append("The machine matches the record.")

    if facts:
        missing = ["%s (apt install %s)" % (tool, package)
                   for tool, package in TOOLS.items() if not facts["tools"].get(tool)]
        if missing:
            lines += ["", "Missing tools: " + ", ".join(missing)]
        if not facts.get("is_root"):
            lines += ["", "Run with sudo to also check memory, SATA disk firmware and the chassis serial."]
    counts = {level: sum(1 for entry in found if entry["level"] == level) for level in (DIFF, NOTE)}
    lines += ["", "Result: %d DIFF, %d NOTE" % (counts[DIFF], counts[NOTE])]
    return "\n".join(lines)


def as_json(record, source, local, facts, found):
    return json.dumps({
        "version": __version__,
        "node": record.get("uid"),
        "record_source": source,
        "record": record,
        "local_record": local,
        "facts": facts,
        "differences": found,
    }, indent=2, sort_keys=True)
