# cc-checks

[![Python 3.8+](https://img.shields.io/badge/python-3.8%2B-blue.svg)](pyproject.toml)
[![License: Apache 2.0](https://img.shields.io/badge/license-Apache%202.0-blue.svg)](LICENSE)

cc-checks compares a Chameleon bare metal node with its hardware record.

Chameleon keeps a record of each bare metal node in its
[reference API](https://chameleoncloud.readthedocs.io/en/latest/technical/discovery/rest_api.html).
The record lists the node's CPUs, memory, disks, network ports and GPUs. It is made
by infrequently inspecting the hardware on the admin side. However, the hardware can change between inspections (e.g.
a memory module fails). After that, the record no longer matches the machine. The intention of cc-checks is to allow a user-level program to monitor those differences, so that researchers can run their experiments with trust in their hardware provisions.

## Contents

- [Quick start](#quick-start)
- [Example](#example)
- [How it works](#how-it-works)
- [Reading the result](#reading-the-result)
- [Usage](#usage)
- [Requirements](#requirements)
- [License](#license)

## Quick start

On a Chameleon bare metal instance, such as one running CC-Ubuntu24.04:

```sh
git clone https://github.com/ChameleonCloud/cc-checks.git
cd cc-checks
sudo apt install -y smartmontools
sudo python3 -m cc_checks
```

The check reads the node's ID from the instance metadata, fetches the node's
record and prints every difference it finds.

## Example

**A healthy node**:

```
$ sudo python3 -m cc_checks
cc-checks 0.4.2: hardware drift check
 
Node:     04d91a7a-db07-4d15-8958-10127b145ac3 (P3-CPU-020, compute_cascadelake_r)
Record:   https://api.chameleoncloud.org/sites/uc/clusters/chameleon/nodes/04d91a7a-db07-4d15-8958-10127b145ac3
Machine:  my-instance, Ubuntu 24.04.5 LTS, kernel 6.8.0-151-generic, run as root
 
NOTE  network_adapters[b8:ce:f6:44:02:87].enabled: record true, machine none
 
Result: 0 DIFF, 1 NOTE
```

The NOTE is the node's second network port. The instance never configured it,
so the OS cannot tell whether it has link.

**A node that changed**:

```
DIFF  gpu.gpu_count: record 4, machine 2
NOTE  network_adapters[a0:36:9f:f2:48:c4]: record none, machine enp9s0f0 Ethernet 10G 2P X520 Adapter
DIFF  network_adapters[f4:8e:38:cf:09:b8]: record eno1 NetXtreme II BCM57800 1/10 Gigabit Ethernet, machine none
NOTE  storage_devices[S2MBNA0J200277]: record none, machine nvme0n1 Dell Express Flash NVMe PM1725 1.6TB AIC
```

This is an excerpt from comparing node c11-03's record before
and after its August 2025 refresh. The node went from four GPUs to two, its
network moved to an add-in card, and an NVMe card appeared:

## How it works

```mermaid
flowchart LR
    meta["Instance metadata<br/>(vendordata)"] -- node ID --> api["Reference API"]
    api -- record --> diff{"diff"}
    hw["/sys, /proc, lscpu, lsblk,<br/>lspci, ethtool, dmidecode, smartctl"] -- measurements --> local["This machine,<br/>written as a record"]
    local --> diff
    diff --> out["Report and exit status"]
```

1. **Find the record.** It reads the node ID and site from vendordata and
   fetches `GET /sites/{site}/clusters/chameleon/nodes/{node}` from the
   reference API.
2. **Measure the machine.** It reads `/sys` and `/proc` and runs the standard
   Linux tools. As root, it also reads DMI tables and disk firmware.
3. **Write it as a record.** It applies the rules of
   [doni-referenceapi](https://github.com/ChameleonCloud/doni-referenceapi)
4. **Diff the two records.**

## Reading the result

| Level | Meaning |
| --- | --- |
| `DIFF` | The record and the machine disagree, or a port or disk in the record is missing from the machine. This may be drift. |
| `NOTE` | Only one side has a value, or the field is one that can legitimately differ. Not drift. |

These fields may differ without the hardware changing, so a difference in them is a NOTE:

| Field | Why |
| --- | --- |
| `network_adapters[].rate` | The record holds lshw's 40 or 100 Gb/s cap, and the port is faster. |
| `storage_devices[].device` | The kernel can name disks in a different order on each boot. |
| `gpu` on `compute_liqid` and `compute_gigaio` | GPUs on composable nodes are attached per lease. |

The exit status works like `diff`'s:

| Status | Meaning |
| --- | --- |
| `0` | No DIFF |
| `1` | At least one DIFF |
| `2` | The check could not run, (e.g. the record could not be fetched) |

## Usage

```
cc-checks [--api-url URL] [--site SITE] [--node UUID] [--reference FILE_OR_URL]
          [--machine FILE] [--save-machine FILE] [--json] [--version]
```

| Option | Description |
| --- | --- |
| `--api-url URL` | Reference API to use. Default: `https://api.chameleoncloud.org` |
| `--site SITE` | Site to look in, such as `uc` or `tacc`. Default: the one vendordata names; without one, every site is tried |
| `--node UUID` | Node ID to use instead of the one in vendordata |
| `--reference FILE_OR_URL` | Use this record instead of looking it up |
| `--save-machine FILE` | Write this machine as a reference-repository record |
| `--machine FILE` | Compare a saved record instead of measuring this machine |
| `--json` | Print the result as JSON, with both records and the raw measurements |

Run from a clone with `python3 -m cc_checks`, or install the `cc-checks` command
into a virtual environment:

```sh
python3 -m venv ~/cc-venv    # needs: sudo apt install python3-venv
~/cc-venv/bin/pip install git+https://github.com/ChameleonCloud/cc-checks.git
sudo ~/cc-venv/bin/cc-checks
```

## Requirements

- Linux on a Chameleon bare metal node, with Python 3.8 or newer.
- No Python packages beyond the standard library.
- Network access to the reference API, or a record passed with `--reference`.

It uses these tools when they are present:

| Tool | Package (Ubuntu) | Used for | Needs root |
| --- | --- | --- | --- |
| `lscpu`, `lsblk` | `util-linux` | Cache sizes, disk serial numbers | No |
| `lspci` | `pciutils` | Names of GPUs, network cards and NVMe drives | No |
| `ethtool` | `ethtool` | Permanent MACs, drivers, port speeds | No |
| `dmidecode` | `dmidecode` | CPU sockets and clock, installed memory | Yes |
| `smartctl` | `smartmontools` | Full firmware version of SATA disks | Yes |

## License

[Apache License 2.0](LICENSE)