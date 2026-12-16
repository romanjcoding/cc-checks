"""The cc-checks command.

Exit status, as with diff: 0 no DIFF, 1 at least one DIFF, 2 the check could not run.
"""

import argparse
import json
import sys
import traceback

from . import __version__, doni_output_rules, gather, reference, report
from .compare import DIFF, compare
from .reference import CheckError


def parse_args(argv):
    parser = argparse.ArgumentParser(
        prog="cc-checks",
        description="Compare this Chameleon bare metal node's hardware with its reference record.",
        epilog="Exit status: 0 no DIFF, 1 at least one DIFF, 2 the check could not run.",
    )
    where = parser.add_argument_group("finding the record")
    where.add_argument("--api-url", default=reference.DEFAULT_API_URL, metavar="URL",
                       help="reference API to read the record from (default: %(default)s)")
    where.add_argument("--site", help="site to look in, such as uc or tacc "
                                      "(default: the one vendordata names, else every site the API lists)")
    where.add_argument("--node", metavar="UUID", help="node UUID (default: read from vendordata)")
    where.add_argument("--reference", metavar="FILE_OR_URL",
                       help="use this record instead of looking it up, such as a reference-repository file")

    machine = parser.add_argument_group("this machine")
    machine.add_argument("--machine", metavar="FILE",
                         help="compare a record written by --save-machine instead of this machine")
    machine.add_argument("--save-machine", metavar="FILE",
                         help="write this machine as a reference-repository node record, for diffing")
    parser.add_argument("--json", action="store_true",
                        help="print the result as JSON, with both records and the raw measurements")
    parser.add_argument("--version", action="version", version="cc-checks " + __version__)
    return parser.parse_args(argv)


def load_record(path):
    try:
        with open(path) as handle:
            return reference.clean_record(json.load(handle))
    except (OSError, ValueError) as error:
        raise CheckError("cannot read %s: %s" % (path, error))


def write(path, text):
    try:
        with open(path, "w") as handle:
            handle.write(text)
    except OSError as error:
        raise CheckError("cannot write %s: %s" % (path, error))


def run(args):
    facts = None if args.machine else gather.gather()
    try:
        record, source = reference.load_reference(args.reference, args.node, args.site, args.api_url)
    except CheckError:
        # Still save this machine, without the fields only a record can supply.
        if args.save_machine and facts:
            write(args.save_machine, doni_output_rules.dumps(doni_output_rules.node_from_facts(facts, args.node)))
        raise

    if facts:
        local = doni_output_rules.node_from_facts(facts, args.node, record)
    else:
        local = load_record(args.machine)
    if args.save_machine:
        write(args.save_machine, doni_output_rules.dumps(local))

    found = compare(record, local)
    if args.json:
        print(report.as_json(record, source, local, facts, found))
    else:
        print(report.render(record, source, local, facts, found))
    return 1 if any(entry["level"] == DIFF for entry in found) else 0


def main(argv=None):
    args = parse_args(argv)
    try:
        return run(args)
    except CheckError as error:
        print("cc-checks: %s" % error, file=sys.stderr)
        return 2
    except Exception:  # a bug must not look like drift, which is exit status 1
        traceback.print_exc()
        print("cc-checks: unexpected error; please report it with the output above", file=sys.stderr)
        return 2
