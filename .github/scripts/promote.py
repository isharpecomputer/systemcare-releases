"""Moves a tested SystemCare version from the test channel (test/latest.json) to customers (latest.json).

Customers get the newest version that has itself been in testing for 24 hours, even when a newer one has come out since. (Until
2026-12-15 only the newest test version counted, so each new release restarted the wait and a busy week kept customers waiting.)

  HOLD   a file with this name in the repository stops every release to customers until it is deleted.
  SKIP   a file listing versions (one per line, "#" starts a comment) that must never go to customers: use it for a version found
         bad in testing, because publishing a fix no longer stops the bad one from going out when its own 24 hours are up.
  FORCE  ("Release to customers now") sends the newest test version at once, whatever the wait, HOLD or SKIP say.

The signed files are taken byte for byte from the commit that published them, and only where the signature matches the manifest (a
release is sometimes pushed as two commits, so one commit can hold a mismatched pair). Computers check the signature again.
"""

import base64
import json
import os
import re
import subprocess
import sys
import tempfile
import time

TEST_FOR = 24 * 3600
MANIFEST, SIGNATURE = "latest.json", "latest.json.sig"

# The public half of the release key, the same as ReleasePublicKey in SystemCare's SignedUpdateChecker.cs.
PUBLIC_KEY = "MFkwEwYHKoZIzj0CAQYIKoZIzj0DAQcDQgAE+KUoZq0aZXOStaZTdp069yLuIJ6sr9z+pKLcf9ysBS3hmjhER+CAUg+5XV/ILahE30RHLFcP9RCXVeO6+q0ohQ=="


def git(*args, check=True):
    done = subprocess.run(["git", *args], capture_output=True)
    if done.returncode != 0:
        if check:
            raise SystemExit(f"git {' '.join(args)} failed: {done.stderr.decode(errors='replace')}")
        return None
    return done.stdout


def parse(version):
    if not re.fullmatch(r"\d+(\.\d+)+", version):
        raise ValueError(version)
    return tuple(int(part) for part in version.split("."))


def read_version(manifest):
    version = json.loads(manifest)["version"]
    parse(version)
    return version


def der(raw):
    """The signature as openssl wants it: .NET writes the two numbers one after the other."""
    half = len(raw) // 2
    body = b""
    for part in (raw[:half], raw[half:]):
        number = part.lstrip(b"\0") or b"\0"
        if number[0] & 0x80:
            number = b"\0" + number
        body += bytes([2, len(number)]) + number
    return bytes([0x30, len(body)]) + body


def signed(manifest, signature_text, key=None):
    try:
        raw = base64.b64decode(signature_text.strip(), validate=True)
    except ValueError:
        return False
    if len(raw) != 64:
        return False
    with tempfile.TemporaryDirectory() as folder:
        paths = [os.path.join(folder, name) for name in ("key.der", "signature", "manifest")]
        for path, data in zip(paths, (base64.b64decode(key or PUBLIC_KEY), der(raw), manifest)):
            with open(path, "wb") as file:
                file.write(data)
        check = subprocess.run(["openssl", "dgst", "-sha256", "-verify", paths[0], "-keyform", "DER", "-signature", paths[1], paths[2]],
                               capture_output=True)
        return check.returncode == 0


def test_releases(is_signed):
    """Each version that has been on the test channel: (version, published, manifest, signature), from its last properly signed commit."""
    found = {}
    for line in git("log", "--format=%H %ct", "--", f"test/{MANIFEST}", f"test/{SIGNATURE}").decode().splitlines():
        commit, published = line.split()
        manifest = git("show", f"{commit}:test/{MANIFEST}", check=False)
        signature = git("show", f"{commit}:test/{SIGNATURE}", check=False)
        if manifest is None or signature is None:
            continue
        try:
            version = read_version(manifest)
        except (ValueError, KeyError, TypeError):
            continue
        if version not in found and is_signed(manifest, signature):
            found[version] = (version, int(published), manifest, signature)
    return sorted(found.values(), key=lambda release: parse(release[0]), reverse=True)


def skipped(text):
    return {line.split("#")[0].strip() for line in text.splitlines()} - {""}


def choose(releases, customers, newest, now, force=False, hold=None, skip=()):
    """Which release goes to customers now (or None), and a sentence saying why."""
    ahead = [release for release in releases if parse(customers) < parse(release[0]) <= parse(newest)]
    if force:
        ready = [release for release in ahead if release[0] == newest]
        return (ready[0], "released early") if ready else (None, f"Nothing to release: customers have {customers}, testing has {newest}.")
    if not ahead:
        return None, f"Customers already have the tested version ({customers})."
    if hold is not None:
        return None, f"On hold: {hold[:300]}"
    waiting = []
    for release in ahead:
        hours = (now - release[1]) / 3600
        if release[0] in skip:
            waiting.append(f"{release[0]} is in SKIP")
        elif now - release[1] >= TEST_FOR:
            return release, f"in testing for {hours:.0f} hours"
        else:
            waiting.append(f"{release[0]} has been in testing for {hours:.1f} of 24 hours")
    return None, f"Customers stay on {customers}: " + "; ".join(waiting) + "."


def read(path):
    if not os.path.exists(path):
        return None
    with open(path, encoding="utf-8", errors="replace") as file:
        return file.read()


def main(is_signed=signed, now=None):
    newest, customers = read(f"test/{MANIFEST}"), read(MANIFEST)
    if newest is None or customers is None:
        raise SystemExit("latest.json or test/latest.json is missing.")
    newest, customers = read_version(newest), read_version(customers)
    releases = test_releases(is_signed)
    if parse(newest) > parse(customers) and newest not in [release[0] for release in releases]:
        # Only a warning, so that an older version that is ready still goes out below.
        print(f"::warning::The test channel's {newest} is not properly signed, so it cannot go to customers.")
    force = os.environ.get("FORCE") == "true"
    release, why = choose(releases, customers, newest, now or time.time(), force, read("HOLD"), skipped(read("SKIP") or ""))
    if release is None:
        print(why)
        return
    version, _, manifest, signature = release
    for path, data in ((MANIFEST, manifest), (SIGNATURE, signature)):
        with open(path, "wb") as file:
            file.write(data)
    git("add", MANIFEST, SIGNATURE)
    git("commit", "-m", f"Promote SystemCare {version} to customers" + (" (released early)" if force else ""))
    git("push")
    print(f"SystemCare {version} is now available to customers ({why}).")


if __name__ == "__main__":
    sys.exit(main())
