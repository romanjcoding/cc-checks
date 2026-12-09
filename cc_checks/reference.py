"""Finding this node's record: vendordata for the node id, the reference API for the record.

The reference API (https://api.chameleoncloud.org by default) serves the
reference-repository's node files, plus "links" and "version" fields:

    GET /sites                                    -> {"items": [{"uid", "name", "site_class"}, ...]}
    GET /sites/{site}/clusters/chameleon/nodes/{node}

Docs: https://chameleoncloud.readthedocs.io/en/latest/technical/discovery/rest_api.html
"""

import json
import re
import urllib.error
import urllib.request

from . import __version__

DEFAULT_API_URL = "https://api.chameleoncloud.org"

# Chameleon images cache vendordata here (cc-update-vendordata-cache in cc-images).
VENDORDATA_CACHE = "/var/cache/vendordata2.json"
VENDORDATA_URL = "http://169.254.169.254/openstack/latest/vendor_data2.json"

# Fields the API adds to a node file.
API_ONLY_FIELDS = ("links", "version")


class CheckError(Exception):
    """The check could not run; the message says why."""


def read_vendordata():
    """The "chameleon" block of this instance's vendordata, or {}."""
    data = {}
    try:
        with open(VENDORDATA_CACHE) as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        pass
    if not (isinstance(data, dict) and (data.get("chameleon") or {}).get("node")):
        try:
            # The metadata address is link-local, so never send it through a proxy.
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            with opener.open(VENDORDATA_URL, timeout=5) as response:
                data = json.loads(response.read().decode())
        except (OSError, ValueError):
            data = {}
    chameleon = data.get("chameleon") if isinstance(data, dict) else None
    return chameleon if isinstance(chameleon, dict) else {}


def fetch_json(url, timeout=15):
    request = urllib.request.Request(url, headers={
        "Accept": "application/json",
        "User-Agent": "cc-checks/" + __version__,
    })
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read().decode())


def api_sites(api_url):
    """Sites from GET /sites, as dicts with uid, name and site_class."""
    url = api_url.rstrip("/") + "/sites"
    try:
        document = fetch_json(url)
    except (OSError, ValueError) as error:
        raise CheckError("cannot list sites from %s: %s" % (url, error))
    items = document.get("items") if isinstance(document, dict) else None
    if not isinstance(items, list):
        raise CheckError("unexpected answer from %s: no list of sites" % url)
    return [item for item in items if isinstance(item, dict) and item.get("uid")]


def node_url(api_url, site, node):
    return "%s/sites/%s/clusters/chameleon/nodes/%s" % (api_url.rstrip("/"), site, node)


def clean_record(document):
    """A node as stored in the reference-repository, without the fields the API adds."""
    if not isinstance(document, dict):
        raise ValueError("not a JSON object")
    return {key: value for key, value in document.items() if key not in API_ONLY_FIELDS}


def site_order(sites, vendordata):
    """Site uids to try: the one vendordata names first, and never CHI@Edge (no clusters)."""
    hint_uid = vendordata.get("site")
    hint_name = vendordata.get("region")
    candidates = [s for s in sites if s.get("site_class") != "edge"]
    first = [s["uid"] for s in candidates if s["uid"] == hint_uid or (hint_name and s.get("name") == hint_name)]
    return first + [s["uid"] for s in candidates if s["uid"] not in first]


def find_record(api_url, node, sites):
    """Return (record, url) for the first site that has this node."""
    for site in sites:
        url = node_url(api_url, site, node)
        try:
            return clean_record(fetch_json(url)), url
        except urllib.error.HTTPError as error:
            if error.code != 404:
                raise CheckError("cannot download %s: %s" % (url, error))
        except (OSError, ValueError) as error:
            raise CheckError("cannot download %s: %s" % (url, error))
    raise CheckError("node %s has no record in the reference API at %s (sites tried: %s)"
                     % (node, api_url, ", ".join(sites) or "none"))


def load_reference(reference=None, node=None, site=None, api_url=DEFAULT_API_URL):
    """Return (record, where it came from).

    reference: a file or URL holding the record, instead of looking it up.
    node, site: override what vendordata says; without --site, every site the
    API lists is tried, starting with the one vendordata names.
    """
    if reference:
        try:
            if re.match(r"^https?://", reference):
                return clean_record(fetch_json(reference)), reference
            with open(reference) as handle:
                return clean_record(json.load(handle)), reference
        except (OSError, ValueError, AttributeError) as error:
            raise CheckError("cannot read the reference record %s: %s" % (reference, error))

    vendordata = {} if node else read_vendordata()
    node = node or vendordata.get("node")
    if not node:
        raise CheckError(
            "no node id in vendordata. This is expected on a virtual machine (KVM) "
            "or off Chameleon. Pass --node UUID, or --reference FILE.")
    sites = [site] if site else site_order(api_sites(api_url), vendordata)
    return find_record(api_url, node, sites)
