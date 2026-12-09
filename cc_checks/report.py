"""Reporting: the comparison as text for people, or as JSON for programs."""

import json

from . import __version__
from .compare import DIFF, NOTE, OK
from .gather import TOOLS


def show(field, value):
    """A value as a person would write it."""
    if value is None or value == "":
        return "none"
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, int):
        if field in ("rate", "link speed"):
            return "%g Gb/s" % (value / 10**9)
        if field == "size":
            return "%d GB" % (value // 10**9)
        if field == "ram_size":
            return "%d bytes (%.1f GiB)" % (value, value / 2**30)
        if field == "clock_speed":
            return "%g GHz" % (value / 10**9)
        if field.startswith("cache_"):
            return "%d bytes (%.1f KiB)" % (value, value / 1024)
    return str(value)


def render(record, source, local, facts, result, verbose=False):
    lines = ["cc-checks %s: hardware drift check" % __version__, ""]
    lines.append("Node:      %s (%s, %s)" % (
        record.get("uid", "?"), record.get("node_name", "?"), record.get("node_type", "?")))
    lines.append("Record:    %s" % source)
    if facts:
        lines.append("Machine:   %s, %s, kernel %s, %s" % (
            facts.get("hostname"), facts.get("os"), facts.get("kernel"),
            "run as root" if facts.get("is_root") else "not run as root"))
    else:
        lines.append("Machine:   %s (a saved record, compared as it stands)" % local.get("uid", "?"))

    for name, section in result["sections"].items():
        if "title" in section:
            lines += ["", "%-5s %s" % (section["items"][0]["level"], name)]
        else:
            lines += ["", "%s: %d in the record, %d on the machine" % (
                name, section["record_count"], section["machine_count"])]
        for entry in section["items"]:
            if "title" not in section:
                lines.append("  %-5s %-24s %s" % (entry["level"], entry["id"], entry["label"] or ""))
            for found in entry["findings"]:
                if found["level"] == OK and not verbose:
                    continue
                lines.append("          %-4s %s: record %s, machine %s" % (
                    found["level"], found["field"],
                    show(found["field"], found["record"]), show(found["field"], found["machine"])))
                if found["why"]:
                    lines.append("               %s" % found["why"])
        for note in section["notes"]:
            lines.append("  (%s)" % note)

    if facts:
        tools = facts.get("tools") or {}
        lines += ["", "Tools"]
        for name, package, use in TOOLS:
            if tools.get(name):
                lines.append("  %-9s %s" % (name, tools[name]))
            else:
                lines.append("  %-9s not installed. Used for: %s. Add it with: apt install %s" % (name, use, package))
        skipped = [t for t in ("smartctl", "dmidecode") if tools.get(t)]
        if skipped and not facts.get("is_root"):
            lines.append("  %s skipped because the check was not run as root." % " and ".join(skipped))

    counts = result["counts"]
    lines += ["", "Result: %d DIFF, %d NOTE, %d OK" % (counts[DIFF], counts[NOTE], counts[OK])]
    if not verbose and counts[OK]:
        lines.append("Fields that match are hidden; pass -v to list them.")
    return "\n".join(lines)


def as_json(record, source, local, facts, result):
    return json.dumps({
        "version": __version__,
        "node": record.get("uid"),
        "record_source": source,
        "local_record": local,
        "facts": facts,
        "counts": result["counts"],
        "sections": result["sections"],
    }, indent=2, sort_keys=True)
