import contextlib
import io
import json
import os
from unittest import mock

from cc_checks import cli, doni_output_rules
from tests.fake_machine import FakeMachine, record


class CliTest(FakeMachine):
    def setUp(self):
        super().setUp()
        self.files = self.root + "/out"
        os.makedirs(self.files)
        self.record_file = self.path("record.json")
        self.write_json(self.record_file, record())

    def path(self, name):
        return os.path.join(self.files, name)

    @staticmethod
    def write_json(path, document):
        with open(path, "w") as handle:
            json.dump(document, handle)

    def main(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            status = cli.main(list(args))
        return status, out.getvalue(), err.getvalue()

    def test_no_diff(self):
        status, out, _err = self.main("--reference", self.record_file)
        self.assertEqual(status, 0, out)
        self.assertIn("Result: 0 DIFF", out)

    def test_diff(self):
        self.write_json(self.record_file, record(main_memory={"humanized_ram_size": "256 GiB",
                                                              "ram_size": 274877906944}))
        status, out, _err = self.main("--reference", self.record_file)
        self.assertEqual(status, 1)
        self.assertIn("DIFF ram_size", out)

    def test_could_not_check(self):
        status, _out, err = self.main("--reference", self.record_file + ".missing")
        self.assertEqual(status, 2)
        self.assertIn("cannot read the reference record", err)

    def test_a_bug_is_not_reported_as_drift(self):
        with mock.patch.object(cli, "compare", side_effect=KeyError("boom")):
            status, _out, err = self.main("--reference", self.record_file)
        self.assertEqual(status, 2)
        self.assertIn("unexpected error", err)

    def test_saved_files(self):
        machine, facts, ref = self.path("machine.json"), self.path("facts.json"), self.path("ref.json")
        status, out, _err = self.main("--reference", self.record_file, "--save-machine", machine,
                                      "--save-facts", facts, "--save-reference", ref)
        self.assertEqual(status, 0, out)
        with open(machine) as handle:
            text = handle.read()
        self.assertEqual(text, doni_output_rules.dumps(json.loads(text)))  # repository formatting
        with open(ref) as handle:
            self.assertEqual(json.load(handle), record())

        # Replaying the facts gives the same verdicts as the live run.
        status2, out2, _err = self.main("--reference", self.record_file, "--machine", facts)
        self.assertEqual((status2, out2.split("Result:")[1]), (status, out.split("Result:")[1]))

        # A saved record is compared as it stands: without the facts nothing says
        # the USB stick is removable, so it counts as a disk the record lacks.
        status3, out3, _err = self.main("--reference", self.record_file, "--machine", machine)
        self.assertIn("a saved record, compared as it stands", out3)
        self.assertEqual(status3, 1)
        self.assertIn("Result: 1 DIFF", out3)
        self.assertIn("16 GB disk on the machine that the record does not list", out3)

    def test_save_machine_works_without_a_record(self):
        machine = self.path("machine.json")
        status, _out, _err = self.main("--reference", self.record_file + ".missing", "--node", "abc",
                                       "--save-machine", machine)
        self.assertEqual(status, 2)
        with open(machine) as handle:
            self.assertEqual(json.load(handle)["uid"], "abc")

    def test_json_output(self):
        status, out, _err = self.main("--reference", self.record_file, "--json")
        document = json.loads(out)
        self.assertEqual((status, document["counts"]["DIFF"]), (0, 0))
        self.assertIn("network_adapters", document["sections"])

    def test_bad_machine_file(self):
        bad = self.path("bad.json")
        self.write_json(bad, [1, 2])
        status, _out, err = self.main("--reference", self.record_file, "--machine", bad)
        self.assertEqual(status, 2)
        self.assertIn("neither a --save-facts file nor a node record", err)
