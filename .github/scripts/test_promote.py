"""python .github/scripts/test_promote.py - the rules, and one run against a throwaway repository."""
import os
import subprocess
import tempfile
import unittest

import promote

HOUR = 3600
NOW = 1_800_000_000


def rel(version, hours):
    return (version, NOW - int(hours * HOUR), b"", b"")


class Choose(unittest.TestCase):
    def pick(self, releases, customers="1.0.0", **more):
        release, _ = promote.choose(releases, customers, releases[0][0], NOW, **more)
        return release and release[0]

    def test_a_newer_release_does_not_restart_the_wait(self):
        self.assertEqual("1.0.1", self.pick([rel("1.0.3", 1), rel("1.0.2", 20), rel("1.0.1", 30)]))

    def test_the_newest_of_those_ready(self):
        self.assertEqual("1.0.10", self.pick([rel("1.0.11", 2), rel("1.0.10", 24), rel("1.0.9", 50)]))

    def test_nothing_before_24_hours(self):
        self.assertIsNone(self.pick([rel("1.0.1", 23.9)]))

    def test_never_backwards_or_again(self):
        self.assertIsNone(self.pick([rel("1.0.3", 1), rel("1.0.2", 30), rel("1.0.1", 40)], customers="1.0.2"))

    def test_a_version_pulled_from_testing_is_not_sent(self):
        release, _ = promote.choose([rel("1.0.3", 30), rel("1.0.2", 40)], "1.0.1", "1.0.2", NOW)
        self.assertEqual("1.0.2", release[0])

    def test_hold_and_skip(self):
        releases = [rel("1.0.3", 1), rel("1.0.2", 30), rel("1.0.1", 40)]
        self.assertIsNone(self.pick(releases, hold=""))
        self.assertEqual("1.0.1", self.pick(releases, skip=promote.skipped("# bad\n1.0.2  # crashes\n")))

    def test_force_sends_the_newest_whatever(self):
        self.assertEqual("1.0.3", self.pick([rel("1.0.3", 1), rel("1.0.2", 30)], force=True, hold="x", skip={"1.0.3"}))


class Repository(unittest.TestCase):
    def test_takes_the_bytes_of_the_ready_version_and_not_a_mismatched_pair(self):
        here = os.getcwd()
        with tempfile.TemporaryDirectory() as root:
            def git(*args, at=None):
                env = dict(os.environ, **({"GIT_COMMITTER_DATE": f"{at} +0000"} if at else {}))
                subprocess.run(["git", *args], check=True, capture_output=True, env=env)

            git("init", "--bare", "-b", "main", f"{root}/origin")
            git("clone", f"{root}/origin", f"{root}/work")
            try:
                os.chdir(f"{root}/work")
                git("config", "user.name", "t")
                git("config", "user.email", "t@example.com")
                git("config", "core.autocrlf", "false")
                os.mkdir("test")

                def publish(hours, manifest=None, signature=None, where="test/"):
                    for name, text in (("latest.json", manifest), ("latest.json.sig", signature)):
                        if text:
                            with open(where + name, "w", newline="") as file:
                                file.write(text)
                    git("add", ".")
                    git("commit", "-m", "x", at=NOW - int(hours * HOUR))

                body = '{{"version": "{}"}}\r\n'.format
                publish(90, body("1.0.0"), "sig 1.0.0", where="")
                publish(60, body("1.0.1"), "sig 1.0.1")
                publish(30, signature="sig 1.0.2")  # signature first: 1.0.1 beside 1.0.2's signature
                publish(30, manifest=body("1.0.2"))
                publish(1, body("1.0.3"), "sig 1.0.3")
                git("push", "-u", "origin", "main")
                promote.main(lambda m, s: s.decode() == "sig " + promote.read_version(m), NOW)
                with open("latest.json", "rb") as file:
                    self.assertEqual(body("1.0.2").encode(), file.read())
                with open("latest.json.sig", "rb") as file:
                    self.assertEqual(b"sig 1.0.2", file.read())
                before = subprocess.check_output(["git", "rev-parse", "origin/main"])
                promote.main(lambda m, s: s.decode() == "sig " + promote.read_version(m), NOW)
                self.assertEqual(before, subprocess.check_output(["git", "rev-parse", "HEAD"]))
            finally:
                os.chdir(here)


if __name__ == "__main__":
    unittest.main()
