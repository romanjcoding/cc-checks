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
    where.add_argument("--site", help="look only at this site, such as uc or tacc "
                                      "(default: every site the API lists, starting with the one vendordata names)")
    where.add_argument("--node", metavar="UUID", help="node UUID (default: read from vendordata)")
    where.add_argument("--reference", metavar="FILE_OR_URL",
                       help="use this record instead of looking it up, such as a reference-repository file")

    machine = parser.add_argument_group("this machine")
    machine.add_argument("--machine", metavar="FILE",
                         help="compare FILE instead of this machine: a --save-facts file, "
                              "or any node record in reference-repository format")
    machine.add_argument("--save-machine", metavar="FILE",
                         help="write this machine as a reference-repository node record, for diffing")
    machine.add_argument("--save-facts", metavar="FILE",
                         help="write the raw measurements, which --machine reads back with full detail")
    machine.add_argument("--save-reference", metavar="FILE",
                         help="write the record as found, in the same format as --save-machine")

    output = parser.add_argument_group("output")
    output.add_argument("--json", action="store_true", help="print the result as JSON")
    output.add_argument("-v", "--verbose", action="store_true", help="also list fields that match")
    parser.add_argument("--version", action="version", version="cc-checks " + __version__)
    return parser.parse_args(argv)


def load_machine(path):
    """(facts, local record) from a --machine file; one of them may be None."""
    try:
        with open(path) as handle:
            document = json.load(handle)
    except (OSError, ValueError) as error:
        raise CheckError("cannot read %s: %s" % (path, error))
    if gather.is_facts(document):
        return document, None
    if isinstance(document, dict) and (document.get("type") == "node" or "network_adapters" in document):
        return None, reference.clean_record(document)
    raise CheckError("%s is neither a --save-facts file nor a node record" % path)


def write(path, text):
    try:
        with open(path, "w") as handle:
            handle.write(text)
    except OSError as error:
        raise CheckError("cannot write %s: %s" % (path, error))


def run(args):
    if args.machine:
        facts, local = load_machine(args.machine)
    else:
        facts, local = gather.gather(), None
    if args.save_facts and facts:
        write(args.save_facts, json.dumps(facts, indent=2, sort_keys=True))

    try:
        record, source = reference.load_reference(args.reference, args.node, args.site, args.api_url)
    except CheckError:
        # Still save this machine, without the fields only a record can supply.
        if args.save_machine and facts:
            write(args.save_machine, doni_output_rules.dumps(doni_output_rules.node_from_facts(facts, args.node)))
        raise

    if local is None:
        local = doni_output_rules.node_from_facts(facts, args.node, record)
    if args.save_machine:
        write(args.save_machine, doni_output_rules.dumps(local))
    if args.save_reference:
        write(args.save_reference, doni_output_rules.dumps(record))

    result = compare(record, local, facts)
    if args.json:
        print(report.as_json(record, source, local, facts, result))
    else:
        print(report.render(record, source, local, facts, result, args.verbose))
    return 1 if result["counts"][DIFF] else 0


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
