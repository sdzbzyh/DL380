#!/usr/bin/env python3
"""Check, normalise, and install iLO Advanced licence keys.

Why this is not just "paste it into the web page"
-------------------------------------------------
The DL380 G3 runs **iLO 1**, and iLO 1 has three traps that iLO 2+ does not:

1. **It will not accept a key that was generated for iLO 2/3/4/5.**  Keys are
   per-generation; a "works on iLO 2-5" key from the internet is simply
   rejected by a first-generation iLO.
2. **Firmware older than ~1.60 silently ignores keys.**  An HPE forum thread
   documents iLO 1.41 going back to the same page with no error when a valid
   key is entered; upgrading to 1.91B made the same key work immediately.
   This box should be on 1.96, which is fine.
3. **Only one evaluation key can ever be applied** to a given iLO.  Reapplying
   is refused, so spending the trial on a wrong-format key wastes it.

What this tool does
-------------------
* ``check``    -- validate the *shape* of a key (5x5, base-32 alphabet) without
                  touching the network.  Catches transcription errors, which
                  are the most common cause of "invalid key".
* ``detect``   -- ask the iLO which generation and firmware it is, so you know
                  which key family you need before spending anything.
* ``install``  -- build the correct CLP/RIBCL payload and (optionally) run it
                  over ssh, then read the result back.

What it deliberately does not do
--------------------------------
It does not contain, fetch, or generate licence keys.  Keys are issued by HPE
against an HPE Passport account (``https://www.hpe.com/info/tryilo`` for the
evaluation licence) and are bound to a server; a key lifted from a pastebin is
either for the wrong iLO generation or a licence violation.

Usage::

    # 1. shape check before you spend the evaluation key
    python3 tools/ilo_license.py check 247RH-ZPJ8S-7B17D-FCE55-DDD17

    # 2. which iLO is this, and what does it already have?
    python3 tools/ilo_license.py detect --host 192.168.1.50 --user Administrator

    # 3. write the payload, then apply it
    python3 tools/ilo_license.py install --key <KEY> --outdir build/ilo
    ssh -o MACs=hmac-sha1 Administrator@192.168.1.50 < build/ilo/license.clp
"""

from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
import sys
import textwrap

# iLO keys use Crockford-style base 32: no I, L, O or U, so that 1/I and 0/O
# cannot be confused when the key is read off a printed certificate.
ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
GROUP = 5
GROUPS = 5
KEY_LEN = GROUP * GROUPS          # 25

KEY_RE = re.compile(r"^[%s]{%d}$" % (ALPHABET, KEY_LEN))

# Characters an operator commonly mistypes, and what they most likely meant.
CONFUSABLE = {
    "I": "1", "L": "1", "O": "0", "U": "V",
    "i": "1", "l": "1", "o": "0", "u": "V",
}

# Firmware floor below which iLO 1 ignores licence keys (see module docstring).
ILO1_LICENSE_FLOOR = (1, 60)


class KeyError_(ValueError):
    """Raised when a licence key cannot be normalised to a valid shape."""


def normalise(raw: str) -> str:
    """Strip formatting and upper-case a key.  Raises on stray characters.

    Accepts spaces, dashes, underscores and any mix of case, because the same
    key gets copied out of a PDF, an email, and a web form.
    """
    cleaned = re.sub(r"[\s\-_]", "", raw or "")
    if not cleaned:
        raise KeyError_("empty key")
    bad = sorted({c for c in cleaned if c.upper() not in ALPHABET})
    if bad:
        raise KeyError_(
            "contains character(s) %s that never appear in an iLO key "
            "(the alphabet excludes I, L, O and U)" % ", ".join(repr(c) for c in bad)
        )
    return cleaned.upper()


def format_key(flat: str) -> str:
    """Group a flat 25-character key as xxxxx-xxxxx-xxxxx-xxxxx-xxxxx."""
    return "-".join(flat[i:i + GROUP] for i in range(0, len(flat), GROUP))


def suggest(raw: str) -> list[str]:
    """Plausible readings of a key that fails the alphabet check.

    Only the four ambiguous letters are rewritten, so a key with other junk in
    it still fails -- that keeps the suggestion honest.
    """
    cleaned = re.sub(r"[\s\-_]", "", raw or "")
    fixed = "".join(CONFUSABLE.get(c, c) for c in cleaned).upper()
    if len(fixed) == KEY_LEN and KEY_RE.match(fixed):
        return [format_key(fixed)]
    return []


def validate(raw: str) -> tuple[str, list[str]]:
    """Return ``(formatted_key, problems)``.  An empty problem list means ok."""
    problems: list[str] = []
    try:
        flat = normalise(raw)
    except KeyError_ as exc:
        problems.append(str(exc))
        guesses = suggest(raw)
        if guesses:
            problems.append("did you mean %s ?" % " or ".join(guesses))
        return (raw.strip(), problems)

    if len(flat) != KEY_LEN:
        problems.append(
            "is %d characters; an iLO key is exactly %d (5 groups of %d)"
            % (len(flat), KEY_LEN, GROUP)
        )
        return (format_key(flat), problems)

    if not KEY_RE.match(flat):
        problems.append("is not a valid 5x5 key")
        return (format_key(flat), problems)

    return (format_key(flat), problems)


def generation_note(formatted: str) -> str:
    """Warn about the generation-mismatch trap, which shape checking cannot see.

    The key format is identical across iLO 1..5, so there is no way to tell
    from the string which generation it was issued for.  What the string does
    carry is a rough issue-date fingerprint: keys issued before June 2005 for
    the original iLO Advanced Pack start with "2" (per HPE customer notice
    c00789949), which is also the era this hardware belongs to.
    """
    if formatted.startswith("2"):
        return ("starts with '2' -- the pre-2005 format used by the original "
                "iLO Advanced Pack, i.e. the right era for a G3. Note that "
                "iLO 2 firmware >= 1.10 rejects this format, so this key "
                "belongs on iLO 1 hardware.")
    return ("does not start with '2', so it was issued in the newer format. "
            "That is what iLO 2+ requires and iLO 1 accepts on firmware >= 1.60, "
            "but the key must still *have been issued for* an iLO 1 system -- "
            "an iLO 2/3/4/5 key will be rejected even though it looks fine.")


# -- talking to the device ---------------------------------------------------

CLP_LICENSE = "set /map1 license={key}"


def clp_payload(key: str, reset: bool = True) -> str:
    """CLP script that installs the key and reads the result back.

    ``set /map1 license=...`` is the documented iLO 1 form (HPE advisory
    c00910223 and the iLO 1 scripting addendum).  A bare ``reset`` afterwards
    restarts iLO, not the server, which is required for the licence to take.
    """
    lines = [
        "show /map1/firmware1",
        CLP_LICENSE.format(key=key),
        "show /map1/license",
    ]
    if reset:
        lines += ["reset /map1"]
    return "\r\n".join(lines) + "\r\n"


def ribcl_payload(key: str, user: str, password: str) -> str:
    """RIBCL XML for CPQLOCFG/HPONCFG, for when ssh is not available."""
    return textwrap.dedent("""\
        <RIBCL VERSION="2.0">
          <LOGIN USER_LOGIN="{user}" PASSWORD="{password}">
            <RIB_INFO MODE="write">
              <LICENSE>
                <ACTIVATE="{key}"/>
              </LICENSE>
            </RIB_INFO>
          </LOGIN>
        </RIBCL>
        """).format(user=user, password=password, key=key)


DETECT_CLP = "show /map1/firmware1\r\nshow /map1/license\r\nshow /map1\r\n"


def ssh_command(host: str, user: str) -> list[str]:
    """ssh invocation that survives iLO 1's ancient algorithm set."""
    return [
        "ssh",
        "-o", "MACs=hmac-sha1",
        "-o", "KexAlgorithms=+diffie-hellman-group14-sha1",
        "-o", "HostKeyAlgorithms=+ssh-rsa",
        "-o", "PubkeyAcceptedAlgorithms=+ssh-rsa",
        "-o", "StrictHostKeyChecking=no",
        "-o", "UserKnownHostsFile=/dev/null",
        "-o", "BatchMode=yes",
        "-o", "ConnectTimeout=10",
        "%s@%s" % (user, host),
    ]


def parse_firmware(text: str) -> str | None:
    """Pull a version number out of ``show /map1/firmware1`` output."""
    m = re.search(r"(?:firmware|version)\D{0,20}(\d+\.\d+)", text, re.I)
    if m:
        return m.group(1)
    m = re.search(r"\b(\d\.\d\d)\b", text)
    return m.group(1) if m else None


def parse_license(text: str) -> dict:
    """Extract licence state from ``show /map1/license`` / ``show /map1``.

    iLO 1 prints these in ``key=value`` form mixed with prose, so the parser is
    deliberately forgiving: it looks for the interesting words anywhere.
    """
    state = {"licensed": None, "type": None, "key": None, "raw": text}
    low = text.lower()

    m = re.search(r"license(?:\s*key)?\s*[=:]\s*([0-9A-Za-z\-]{5,40})", text, re.I)
    if m and not re.match(r"^(none|n/a|not)", m.group(1), re.I):
        state["key"] = m.group(1).strip()

    m = re.search(r"license\s*(?:type)?\s*[=:]\s*([^\r\n]+)", text, re.I)
    if m:
        state["type"] = m.group(1).strip()

    if "not licensed" in low or "unlicensed" in low or "insufficient license" in low:
        state["licensed"] = False
    elif state["key"] or "advanced" in low:
        state["licensed"] = True
    return state


# -- commands ----------------------------------------------------------------

def cmd_check(args) -> int:
    formatted, problems = validate(args.key)
    print("input   : %s" % args.key.strip())
    print("normalised: %s" % formatted)
    if problems:
        print("result  : REJECTED")
        for p in problems:
            print("  - %s" % p)
        return 1
    print("shape   : ok (%d characters, 5x5)" % KEY_LEN)
    print("note    : %s" % generation_note(formatted))
    print()
    print("Shape checking cannot prove a key is for iLO 1 -- only the device can.")
    print("Run 'detect' first so you spend the evaluation key knowingly.")
    return 0


def cmd_detect(args) -> int:
    if not shutil.which("ssh"):
        print("ssh not found; run these by hand:", file=sys.stderr)
        print(DETECT_CLP)
        return 2
    payload = DETECT_CLP
    if args.dry_run:
        print("would run: %s" % " ".join(ssh_command(args.host, args.user)))
        print("feeding it:\n%s" % payload)
        return 0
    proc = subprocess.run(ssh_command(args.host, args.user), input=payload,
                          capture_output=True, text=True, timeout=60)
    out = proc.stdout + proc.stderr
    print(out.strip() or "(no output)")
    version = parse_firmware(out)
    if version:
        major, minor = (version.split(".") + ["0"])[:2]
        try:
            below = (int(major), int(minor)) < ILO1_LICENSE_FLOOR
        except ValueError:
            below = False
        if below:
            print("\n!! firmware %s predates the licence floor; upgrade to 1.96 "
                  "before installing a key" % version)
    state = parse_license(out)
    if state["licensed"] is False:
        print("\n=> no Advanced licence installed (expected on a stock G3)")
    elif state["licensed"]:
        print("\n=> a licence appears to be installed: %s" % (state["type"] or "?"))
    return 0 if proc.returncode == 0 else proc.returncode


def cmd_install(args) -> int:
    formatted, problems = validate(args.key)
    if problems:
        print("refusing to install an invalid key:", file=sys.stderr)
        for p in problems:
            print("  - %s" % p, file=sys.stderr)
        return 1

    outdir = args.outdir
    os.makedirs(outdir, exist_ok=True)
    clp_path = os.path.join(outdir, "license.clp")
    xml_path = os.path.join(outdir, "license.xml")

    with open(clp_path, "w", newline="") as fh:
        fh.write(clp_payload(formatted, reset=not args.no_reset))
    with open(xml_path, "w") as fh:
        fh.write(ribcl_payload(formatted, args.user, args.password or "<PASSWORD>"))

    print("key      : %s" % formatted)
    print("note     : %s" % generation_note(formatted))
    print("wrote    : %s" % clp_path)
    print("wrote    : %s" % xml_path)

    script = clp_payload(formatted, reset=not args.no_reset).encode()
    if args.apply:
        if not shutil.which("ssh"):
            print("ssh not found; pipe the script yourself:", file=sys.stderr)
            return 2
        proc = subprocess.run(ssh_command(args.host, args.user), input=script,
                              capture_output=True, timeout=90)
        sys.stdout.write(proc.stdout.decode(errors="replace"))
        sys.stderr.write(proc.stderr.decode(errors="replace"))
        if proc.returncode != 0:
            print("\n!! install failed; see docs/HOWTO-ILO.md section 5.4 for "
                  "the generation/format traps", file=sys.stderr)
            return proc.returncode
        print("\n=> key accepted. Verify with: ssh ilo1 'show /map1/license'")
        return 0

    print()
    print("apply it with:")
    print("  ssh -o MACs=hmac-sha1 %s@%s < %s" % (args.user, args.host or "<ilo-ip>", clp_path))
    if args.host:
        print("  # or re-run with --apply")
    return 0


def main(argv) -> int:
    ap = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("check", help="validate the shape of a key, offline")
    p.add_argument("key")
    p.set_defaults(func=cmd_check)

    p = sub.add_parser("detect", help="ask the iLO for firmware and licence state")
    p.add_argument("--host", required=True)
    p.add_argument("--user", default="Administrator")
    p.add_argument("--dry-run", action="store_true")
    p.set_defaults(func=cmd_detect)

    p = sub.add_parser("install", help="write (and optionally apply) the licence payload")
    p.add_argument("--key", required=True)
    p.add_argument("--host")
    p.add_argument("--user", default="Administrator")
    p.add_argument("--password", default="")
    p.add_argument("--outdir", default="build/ilo")
    p.add_argument("--apply", action="store_true",
                   help="run the CLP script over ssh too")
    p.add_argument("--no-reset", action="store_true",
                   help="do not restart iLO afterwards")
    p.set_defaults(func=cmd_install)

    args = ap.parse_args(argv[1:])
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
