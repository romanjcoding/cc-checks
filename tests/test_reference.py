import json
import os
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from unittest import mock

from cc_checks import reference
from cc_checks.reference import CheckError
from tests.fake_machine import RECORD

NODE = RECORD["uid"]
SITES = {
    "total": 4, "offset": 0, "version": "8dd9e9442a55fe818ba6302645ae7bcc7cdd4d92",
    "items": [
        {"uid": "edge", "name": "CHI@Edge", "site_class": "edge", "type": "site"},
        {"uid": "tacc", "name": "CHI@TACC", "site_class": "baremetal", "type": "site"},
        {"uid": "uc", "name": "CHI@UC", "site_class": "baremetal", "type": "site"},
        {"uid": "kvm", "name": "KVM@TACC", "site_class": "kvm", "type": "site"},
    ],
}


class FakeApi(BaseHTTPRequestHandler):
    """The reference API: /sites, and one node at /sites/uc/..."""

    requests = []

    def do_GET(self):  # noqa: N802 (http.server's name)
        FakeApi.requests.append(self.path)
        if self.path == "/sites":
            body = SITES
        elif self.path == "/sites/uc/clusters/chameleon/nodes/" + NODE:
            body = dict(RECORD, links=[{"rel": "self", "href": self.path}], version="8dd9e94")
        elif self.path.startswith("/sites/broken/"):
            self.send_response(500)
            self.end_headers()
            return
        else:
            self.send_response(404)
            self.end_headers()
            return
        data = json.dumps(body).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):
        pass


class ApiTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = HTTPServer(("127.0.0.1", 0), FakeApi)
        cls.url = "http://127.0.0.1:%d" % cls.server.server_address[1]
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        # Talk to the fake API directly, even where a proxy is configured.
        cls.env = mock.patch.dict(os.environ, {"no_proxy": "127.0.0.1", "NO_PROXY": "127.0.0.1"})
        cls.env.start()

    @classmethod
    def tearDownClass(cls):
        cls.env.stop()
        cls.server.shutdown()
        cls.server.server_close()

    def setUp(self):
        FakeApi.requests = []

    def test_finds_the_node_on_any_site_and_skips_edge(self):
        with mock.patch.object(reference, "read_vendordata", return_value={"node": NODE}):
            found, url = reference.load_reference(api_url=self.url)
        self.assertEqual(found, RECORD)  # links and version removed
        self.assertTrue(url.endswith("/sites/uc/clusters/chameleon/nodes/" + NODE))
        self.assertNotIn("/sites/edge/clusters/chameleon/nodes/" + NODE, FakeApi.requests)

    def test_vendordata_region_is_tried_first(self):
        with mock.patch.object(reference, "read_vendordata", return_value={"node": NODE, "region": "CHI@UC"}):
            reference.load_reference(api_url=self.url)
        self.assertEqual(FakeApi.requests, ["/sites", "/sites/uc/clusters/chameleon/nodes/" + NODE])

    def test_site_option_skips_the_listing(self):
        reference.load_reference(node=NODE, site="uc", api_url=self.url)
        self.assertEqual(FakeApi.requests, ["/sites/uc/clusters/chameleon/nodes/" + NODE])

    def test_unknown_node(self):
        with self.assertRaisesRegex(CheckError, r"no record .*\(sites tried: tacc, uc, kvm\)"):
            reference.load_reference(node="nope", api_url=self.url)

    def test_server_error_stops_the_search(self):
        with self.assertRaisesRegex(CheckError, "cannot download"):
            reference.load_reference(node=NODE, site="broken", api_url=self.url)

    def test_no_node_id(self):
        with mock.patch.object(reference, "read_vendordata", return_value={}):
            with self.assertRaisesRegex(CheckError, "no node id in vendordata"):
                reference.load_reference(api_url=self.url)

    def test_api_unreachable(self):
        with self.assertRaisesRegex(CheckError, "cannot list sites"):
            reference.load_reference(node=NODE, api_url="http://127.0.0.1:9")


class FileTest(unittest.TestCase):
    def test_reference_file(self):
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as handle:
            json.dump(RECORD, handle)
        self.addCleanup(os.remove, handle.name)
        self.assertEqual(reference.load_reference(reference=handle.name), (RECORD, handle.name))
        with self.assertRaisesRegex(CheckError, "cannot read"):
            reference.load_reference(reference=handle.name + ".missing")
