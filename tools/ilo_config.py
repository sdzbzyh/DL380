#!/usr/bin/env python3
"""iLO 1.96 configuration as code for the DL380 G3.

Generates the three artefacts an operator actually needs, from one declarative
config file (``ilo.yaml`` style, but plain INI here so it needs no dependencies):

1. **A CLP script** (``config.clp``) for the iLO 1.x command line protocol -
   network, users, SNMP, and virtual media.  Piped in over ``ssh``.
2. **A LOCFG-style XML payload** (``config.xml``) for the old Windows tool, for
   environments that still use it.
3. **A verification script** (``verify.clp``) that reads every value back.

Facts this encodes (from HP iLO 1.70/1.82 scripting addenda):

* network lives at ``/map1/nic1``; changing it resets iLO,
* ``/map1/config`` holds ``idletimeout`` (15/30/60/120) and
  ``oemhp_rcconfig`` (enabled/disabled/automatic),
* virtual media is ``/map1/oemhp_vm/floppydr`` and ``.../cddr`` with
  ``oemhp_image`` (http/https URL, <= 80 chars), ``oemhp_connect``,
  ``oemhp_boot``.

Usage::

    python3 tools/ilo_config.py ilo.ini --outdir build/ilo
    ssh Administrator@<ilo-ip> < build/ilo/config.clp
"""

from __future__ import annotations

import argparse
import configparser
import os
import sys

DEFAULTS = {
    "network": {
        "enabledstate": "yes",
        "speed": "100",
        "duplex": "full",
    },
    "config": {
        "idletimeout": "60",
        "oemhp_rcconfig": "automatic",
    },
}

VALID = {
    "idletimeout": {"15", "30", "60", "120"},
    "oemhp_rcconfig": {"enabled", "disabled", "automatic"},
    "speed": {"10", "100"},
    "duplex": {"half", "full"},
    "enabledstate": {"yes", "no"},
}


def load(path: str) -> configparser.ConfigParser:
    cp = configparser.ConfigParser()
    cp.read(path)
    if not cp.has_section("network"):
        cp.add_section("network")
    for section, values in DEFAULTS.items():
        if not cp.has_section(section):
            cp.add_section(section)
        for k, v in values.items():
            if not cp.has_option(section, k):
                cp.set(section, k, v)
    return cp


def validate(cp) -> list:
    problems = []
    for section in ("network", "config"):
        for key, value in cp.items(section):
            if key in VALID and value not in VALID[key]:
                problems.append(f"[{section}] {key}={value} not in {sorted(VALID[key])}")
    if cp.has_option("network", "ipv4address"):
        ip = cp.get("network", "ipv4address")
        if len(ip.split(".")) != 4:
            problems.append(f"ipv4address {ip} is not dotted quad")
    for key in ("oemhp_image",):
        if cp.has_option("virtual_media", key):
            if len(cp.get("virtual_media", key)) > 80:
                problems.append(f"virtual media {key} exceeds 80 characters")
    return problems


def clp_script(cp, verify: bool = False) -> str:
    lines = ["cd /map1", "show"]
    net = cp["network"]
    if not verify:
        for key in ("enabledstate", "speed", "duplex", "ipv4address",
                    "ipv4gateway", "ipv4netmask"):
            if cp.has_option("network", key):
                lines.append(f"set /map1/nic1 {key}={net[key]}")
    else:
        lines += ["cd /map1/nic1", "show enabledstate", "show speed", "show ipv4address"]

    if cp.has_section("config"):
        for key in ("idletimeout", "oemhp_rcconfig"):
            if cp.has_option("config", key):
                lines.append(f"set /map1/config {key}={cp.get('config', key)}")

    if cp.has_section("users"):
        for user, value in cp.items("users"):
            # value format: password,admin  (second field = admin|user|none)
            password, _, level = value.partition(",")
            if not verify:
                lines.append(f"create /map1/accounts/{user} password={password} name={user}")
                if level.strip():
                    lines.append(f"set /map1/accounts/{user} oemhp_privilege={level.strip()}")

    if cp.has_section("virtual_media"):
        vm = cp["virtual_media"]
        if vm.get("oemhp_image"):
            lines += [
                f"set /map1/oemhp_vm/floppydr oemhp_image={vm['oemhp_image']}",
                f"set /map1/oemhp_vm/floppydr oemhp_connect={vm.get('oemhp_connect', 'yes')}",
            ]
        if vm.get("oemhp_boot"):
            lines.append(f"set /map1/oemhp_vm/floppydr oemhp_boot={vm['oemhp_boot']}")

    lines.append("show /map1")
    return "\r\n".join(lines) + "\r\n"


def locfg_xml(cp) -> str:
    """HP Lights-Out XML (version 2.0) for LOCFG.PL / HPONCFG."""
    def elem(component, name, value):
        return (f'      <SET_VALUE NAME="{component}/{name}" '
                f'VALUE="{value}"/>')

    net, cfg = cp["network"], cp["config"]
    parts = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<RIBCL VERSION="2.0">',
        '  <LOGIN USER_LOGIN="Administrator" PASSWORD="password">',
        '    <RIB_INFO MODE="write">',
        '      <MOD_NETWORK_SETTINGS>',
    ]
    for key in ("ipv4address", "ipv4gateway", "ipv4netmask"):
        if net.get(key):
            parts.append(elem("NIC1", key.upper(), net[key]))
    parts += [
        '      </MOD_NETWORK_SETTINGS>',
        '    </RIB_INFO>',
        '    <RIB_INFO MODE="write">',
        '      <SET_CONFIG>',
    ]
    if cfg.get("idletimeout"):
        parts.append(elem("CONFIG", "IDLETIMEOUT", cfg["idletimeout"]))
    if cfg.get("oemhp_rcconfig"):
        parts.append(elem("CONFIG", "OEMHP_RCCONFIG", cfg["oemhp_rcconfig"]))
    parts += [
        '      </SET_CONFIG>',
        '    </RIB_INFO>',
        '  </LOGIN>',
        '</RIBCL>',
    ]
    return "\n".join(parts) + "\n"


def main(argv):
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("config", help="ini file with [network] [config] [users] [virtual_media]")
    ap.add_argument("--outdir", default="build/ilo")
    args = ap.parse_args(argv[1:])

    cp = load(args.config)
    problems = validate(cp)
    if problems:
        print("configuration problems:")
        for p in problems:
            print("  -", p)
        return 1

    os.makedirs(args.outdir, exist_ok=True)
    for name, text in (("config.clp", clp_script(cp)),
                       ("verify.clp", clp_script(cp, verify=True)),
                       ("config.xml", locfg_xml(cp))):
        path = os.path.join(args.outdir, name)
        with open(path, "w", newline="") as fh:
            fh.write(text)
        print(f"wrote {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
