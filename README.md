# cc-checks

Checks that compare a Chameleon bare metal node's hardware with its record in the
[reference API](https://chameleoncloud.readthedocs.io/en/latest/technical/discovery/rest_api.html),
the data behind the [reference-repository](https://github.com/ChameleonCloud/reference-repository).

The check runs inside a researcher's instance. It reads the node id from vendordata,
fetches the node's record from the reference API, measures the same hardware from
the running OS, and marks each field:

| Level | Meaning |
| --- | --- |
| `OK` | the record and the machine agree |
| `NOTE` | they differ for a known reason (a recording rule, an OS setting), or the field could not be checked |
| `DIFF` | they differ with no known reason: possible hardware drift |

Exit status, as with `diff`: 0 no DIFF, 1 at least one DIFF, 2 the check could not run.

It needs Python 3.8 or newer and nothing else, and it changes nothing on the machine.

## Running it

On a bare metal instance, from a checkout, without installing anything:

```
git clone https://github.com/ChameleonCloud/cc-checks.git
cd cc-checks
sudo python3 -m cc_checks -v
```

Or install the `cc-checks` command:

```
python3 -m venv ~/cc-venv && ~/cc-venv/bin/pip install ./cc-checks
sudo ~/cc-venv/bin/cc-checks -v
```

On Ubuntu, `python3 -m venv` needs `sudo apt install python3-venv` first.

Running as root lets it read DMI (CPU sockets, threads, model, clock speed and
installed memory) and full disk firmware versions. Without root it uses
approximate sources and says so. It lists any missing tools (`lscpu`, `lsblk`,
`lspci`, `ethtool`, `smartctl`, `dmidecode`) with the package to install.

Fields compared: architecture, processor, main_memory, gpu, fpga, infiniband,
network_adapters, storage_devices, bios, chassis, boot_mode. Fields about
scheduling rather than hardware (node_name, node_type, placement, lease_mode)
are not compared.

## Options

| Option | Use |
| --- | --- |
| `--api-url URL` | Reference API to use (default `https://api.chameleoncloud.org`) |
| `--site SITE` | Look only at this site, such as `uc`; by default every site the API lists is tried, starting with the one vendordata names |
| `--node UUID` | Name the node instead of reading vendordata |
| `--reference FILE_OR_URL` | Use this record instead of looking it up, such as a reference-repository file |
| `--save-machine FILE` | Write this machine as a node record in reference-repository format |
| `--save-reference FILE` | Write the record as found, in the same format |
| `--save-facts FILE` | Write the raw measurements |
| `--machine FILE` | Compare a `--save-facts` file, or any node record, instead of this machine |
| `--json` | Print the result as JSON |
| `-v` | Also list fields that match |

`--save-machine` and `--save-reference` write the same JSON format as the
reference-repository files, so the two can be compared directly:

```
sudo python3 -m cc_checks --save-machine machine.json --save-reference record.json
diff record.json machine.json
```

`diff` shows every difference, including expected ones. The check itself
explains them, using the raw measurements: a port that is down rather than
missing, memory measured without root. A `--save-facts` file keeps those
measurements, so `--machine facts.json` gives the same verdicts later, on any
computer.

`--machine` also accepts any node record, so a record can be compared with an
older version of itself. That finds drift a refresh has already written into the
record, which a live check can't see:

```
cd reference-repository
git show 866906c^:data/chameleoncloud/sites/tacc/clusters/chameleon/nodes/ef1ff5cf-c16a-4c48-9e44-33b62fa826a2.json > before.json
python3 -m cc_checks --reference before.json \
    --machine data/chameleoncloud/sites/tacc/clusters/chameleon/nodes/ef1ff5cf-c16a-4c48-9e44-33b62fa826a2.json
```

For node c11-03 this shows the August 2025 refresh: 4 GPUs became 2, an NVMe
add-in card appeared, and the network cables moved to an add-in NIC. Records of
two different nodes can be compared too, but their MACs and serial numbers always
differ, so only the other fields say anything.

## How it is organized

| Module | Job |
| --- | --- |
| `cc_checks/gather.py` | Read the hardware from the running OS: `/sys`, `/proc` and the tools above |
| `cc_checks/doni_output_rules.py` | Write those facts as a node record, the way doni-referenceapi does |
| `cc_checks/doni_tables.py` | Lookup tables copied from doni-referenceapi, behind small functions |
| `cc_checks/reference.py` | Find the node id (vendordata) and its record (reference API) |
| `cc_checks/compare.py` | Compare the record with this machine, field by field |
| `cc_checks/report.py` | Print the result as text or JSON |
| `cc_checks/cli.py` | The `cc-checks` command |

`doni_output_rules.py` and `doni_tables.py` mirror
[doni-referenceapi](https://github.com/ChameleonCloud/doni-referenceapi)'s
`reference_transmogrifier/models/reference_repo.py`. They are copied rather than
imported because doni is an application with heavy dependencies. If doni becomes
an importable library, these two files can import from it instead; nothing else
needs to change. Until then, a change to how doni writes a record needs the same
change here.

## Tests

```
python3 -m unittest -v
```

The tests build a fake `/sys` tree with canned tool output, and a fake reference
API; they need no real hardware or network.
