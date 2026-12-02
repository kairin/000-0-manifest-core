"""Tests for scripts/bootstrap.sh.

Standard library only. Run from the repository root with:

    python3 -m unittest discover -s tests

Every test runs the script with a fake PATH that holds stub programs. The stubs
record their arguments in a log file. HOME, APPS_ROOT and the os-release file
point into a temporary directory. No real sudo, package manager, GitHub CLI or
update command is ever run.
"""

import getpass
import hashlib
import os
import platform
import re
import shutil
import socket
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "bootstrap.sh"
README = ROOT / "README.md"
SH = shutil.which("sh") or "/bin/sh"

# Real utilities the script needs. Everything else (git, gh, python3, sudo ...)
# comes only from the stubs, so the host's own tools cannot leak in.
BASE_TOOLS = ["basename", "cat", "chmod", "cut", "dirname", "env", "grep", "head", "ls", "mkdir",
              "printf", "readlink", "rm", "sed", "sh", "sort", "tail", "tr", "wc"]
STUB_NAMES = ["sudo", "apt-get", "apt-cache", "dnf", "gh", "git", "python3", "uname"]


def logging_preamble(name):
    return ("#!/bin/sh\n"
            f'{{ printf "%s" "{name}"; for a in "$@"; do printf " %s" "$a"; done; printf "\\n"; }} '
            '>>"$BOOTSTRAP_TEST_LOG"\n')


STUBS = {
    "sudo": logging_preamble("sudo") + 'exec "$@"\n',
    "apt-get": logging_preamble("apt-get") + "exit 0\n",
    "apt-cache": logging_preamble("apt-cache") + '[ -z "${STUB_GH_NOT_OFFERED:-}" ]\n',
    "dnf": logging_preamble("dnf") + 'case " $* " in *" info "*) [ -z "${STUB_GH_NOT_OFFERED:-}" ] ;; '
           "*) exit 0 ;; esac\n",
    "gh": logging_preamble("gh") + 'case "$1 $2" in\n'
          '  "auth status") exit "${STUB_GH_AUTH:-0}" ;;\n'
          '  "api user") echo "${STUB_LOGIN:-octo-test}" ;;\n'
          '  "repo clone") mkdir -p "$4" ;;\n'
          '  "release list") printf "%s\\n" "${STUB_RELEASES:-}" ;;\n'
          "  *) exit 2 ;;\n"
          "esac\n",
    "git": logging_preamble("git") + 'case "$*" in\n'
            '  *rev-parse*) [ -z "${STUB_TAG_MISSING:-}" ] ;;\n'
            "  *) exit 0 ;;\n"
            "esac\n",
    "python3": ('#!/bin/sh\nif [ "$1" = "-c" ]; then [ -z "${STUB_PY_OLD:-}" ]; exit $?; fi\n'
                + logging_preamble("python3")[len("#!/bin/sh\n"):] + "exit 0\n"),
    "uname": '#!/bin/sh\nif [ "$1" = "-m" ]; then echo "${STUB_ARCH:-x86_64}"; else echo Linux; fi\n',
    "update": logging_preamble("update") + "exit 0\n",
}

# Names that must never appear in the public script, except the two core names.
ALLOWED_000 = {"000-0-ai", "000-0-manifest-core"}


class BootstrapCase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="bootstrap-test."))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.home = self.tmp / "home"
        self.apps = self.tmp / "apps"
        self.bin = self.tmp / "bin"
        self.log = self.tmp / "calls.log"
        self.osrel = self.tmp / "os-release"
        for path in (self.home / ".local" / "bin", self.bin):
            path.mkdir(parents=True)
        self.log.write_text("")
        for name in BASE_TOOLS:
            source = shutil.which(name)
            if source:
                os.symlink(source, self.bin / name)
        for name in STUB_NAMES:
            self.stub(name)
        self.stub_file(self.home / ".local" / "bin" / "update", "update")
        self.set_os("debian")

    def setUp_fresh(self):
        """Reset the stubs and the logs inside one test, between subtests."""
        self.log.write_text("")
        for name in STUB_NAMES:
            if (self.bin / name).exists() or (self.bin / name).is_symlink():
                (self.bin / name).unlink()
            self.stub(name)
        self.set_os("debian")


    def stub(self, name):
        self.stub_file(self.bin / name, name)

    def stub_file(self, path, name):
        path.write_text(STUBS[name])
        path.chmod(0o755)

    def drop(self, name):
        (self.bin / name).unlink()

    def set_os(self, distro_id):
        self.osrel.write_text(f'NAME="Test"\nID="{distro_id}"\nVERSION_ID="1"\n')

    def env(self, **extra):
        values = {
            "PATH": str(self.bin),
            "HOME": str(self.home),
            "APPS_ROOT": str(self.apps),
            "BOOTSTRAP_OS_RELEASE": str(self.osrel),
            "BOOTSTRAP_TEST_LOG": str(self.log),
        }
        values.update({key: str(value) for key, value in extra.items()})
        return values

    def run_script(self, **extra):
        return subprocess.run([SH, str(SCRIPT)], env=self.env(**extra), cwd=str(self.tmp),
                              capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL)

    def calls(self):
        return [line for line in self.log.read_text().splitlines() if line]

    def sudo_calls(self):
        return [line for line in self.calls() if line.startswith("sudo ")]

    def calls_of(self, program):
        return [line for line in self.calls() if line.split(" ", 1)[0] == program]

    def snapshot(self, root):
        result = {}
        if not root.exists():
            return result
        for path in sorted(root.rglob("*")):
            rel = path.relative_to(root).as_posix()
            if path.is_symlink():
                result[rel] = ("link", os.readlink(path))
            elif path.is_dir():
                result[rel] = ("dir",)
            else:
                result[rel] = ("file", path.read_bytes())
        return result

    def assertNoSudoOrPackageManager(self):
        self.assertEqual(self.sudo_calls(), [])
        self.assertEqual(self.calls_of("apt-get"), [])
        self.assertEqual(self.calls_of("dnf"), [])


class DistroTests(BootstrapCase):
    """Run 1 on each supported distro: one sudo call, the right package manager."""

    def test_apt_distros_install_missing_gh_with_one_sudo_call(self):
        cases = [("debian", "x86_64"), ("ubuntu", "x86_64"), ("debian", "aarch64")]
        for distro_id, arch in cases:
            with self.subTest(distro=distro_id, arch=arch):
                self.setUp_fresh()
                self.set_os(distro_id)
                self.drop("gh")
                result = self.run_script(STUB_ARCH=arch)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(len(self.sudo_calls()), 1)
                self.assertIn("sudo sh -c", self.sudo_calls()[0])
                self.assertIn("apt-get update", self.sudo_calls()[0])
                install = [c for c in self.calls_of("apt-get") if "install" in c]
                self.assertEqual(install, ["apt-get install -y gh"])
                self.assertIn("gh auth login", result.stdout)
                self.assertIn("Then run the same command again", result.stdout)
                self.assertEqual(self.calls_of("dnf"), [])

    def test_dnf_distros_install_missing_gh_with_one_sudo_call(self):
        cases = [("fedora", "x86_64"), ("rhel", "x86_64"), ("fedora-asahi-remix", "aarch64"),
                 ("fedora", "aarch64")]
        for distro_id, arch in cases:
            with self.subTest(distro=distro_id, arch=arch):
                self.setUp_fresh()
                self.set_os(distro_id)
                self.drop("gh")
                result = self.run_script(STUB_ARCH=arch)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(self.sudo_calls(), ["sudo dnf install -y gh"])
                self.assertIn("gh auth login", result.stdout)
                self.assertEqual(self.calls_of("apt-get"), [])

    def test_quoted_os_release_id_is_read(self):
        self.set_os("rhel")  # writes ID="rhel" with quotes
        self.drop("gh")
        result = self.run_script()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.sudo_calls(), ["sudo dnf install -y gh"])

    def test_python_missing_on_ubuntu_installs_python_and_stops_when_still_too_old(self):
        self.set_os("ubuntu")
        self.drop("python3")
        result = self.run_script()
        self.assertEqual(result.returncode, 1)
        self.assertEqual(len(self.sudo_calls()), 1)
        self.assertIn("python3", self.sudo_calls()[0])
        self.assertIn("Python 3.12", result.stderr + result.stdout)
        self.assertNotIn("gh auth login", result.stdout)

    def test_python_too_old_is_treated_as_missing(self):
        self.set_os("fedora")
        result = self.run_script(STUB_PY_OLD="1")
        self.assertEqual(result.returncode, 1)
        self.assertEqual(self.sudo_calls(), ["sudo dnf install -y python3.12"])
        self.assertIn("Python 3.12", result.stderr + result.stdout)

    def test_dnf_python_is_python312(self):
        self.set_os("rhel")
        self.drop("python3")
        self.drop("gh")
        result = self.run_script()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.sudo_calls(), ["sudo dnf install -y gh python3.12"])
        self.assertIn("gh auth login", result.stdout)

class SkipTests(BootstrapCase):
    def test_unsupported_device_is_skipped_with_exit_zero(self):
        cases = [
            ("arch", "x86_64", {}),
            ("raspbian", "aarch64", {}),
            ("debian", "armv7l", {"STUB_ARCH": "armv7l"}),
        ]
        for distro_id, arch, extra in cases:
            with self.subTest(distro=distro_id, arch=arch):
                self.setUp_fresh()
                self.set_os(distro_id)
                self.drop("gh")
                result = self.run_script(STUB_ARCH=arch, **{k: v for k, v in extra.items()
                                                            if k != "STUB_ARCH"})
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn("skipped", result.stdout)
                self.assertNoSudoOrPackageManager()
                self.assertEqual(self.calls_of("update"), [])


class SignInTests(BootstrapCase):
    def test_all_tools_present_and_logged_out_prints_sign_in_without_sudo(self):
        result = self.run_script(STUB_GH_AUTH="1")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("gh auth login", result.stdout)
        self.assertIn("Then run the same command again", result.stdout)
        self.assertEqual(self.sudo_calls(), [])
        self.assertEqual(self.calls_of("update"), [])

    def test_gh_not_offered_by_repositories_names_install_page_and_stops(self):
        for distro_id, manager in (("debian", "apt-get"), ("fedora", "dnf")):
            with self.subTest(distro=distro_id):
                self.setUp_fresh()
                self.set_os(distro_id)
                self.drop("gh")
                result = self.run_script(STUB_GH_NOT_OFFERED="1")
                self.assertEqual(result.returncode, 1)
                self.assertIn("GitHub CLI", result.stdout + result.stderr)
                self.assertIn("installation page", result.stdout + result.stderr)
                self.assertEqual(self.sudo_calls(), [])
                self.assertFalse(any("install" in c for c in self.calls()))

    def test_signed_in_clones_installs_newest_tag_then_runs_update(self):
        releases = "update-v1.0.041\nupdate-v1.0.999\nupdate-v1.1.0\nupdate-vnext\nlatest\n"
        result = self.run_script(STUB_TAG_MISSING="1", STUB_RELEASES=releases)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.sudo_calls(), [])

        clones = self.calls_of("gh")
        clone_lines = [c for c in clones if c.startswith("gh repo clone")]
        self.assertEqual(clone_lines, [f"gh repo clone octo-test/000-0-ai {self.apps / '000-0-ai'}"])
        self.assertTrue((self.apps / "000-0-ai").is_dir())

        self.assertIn("git -C", " ".join(self.calls_of("git")))
        self.assertTrue(any(c.endswith("fetch --tags --quiet") or c.endswith(" fetch --tags")
                            or " fetch --tags" in c for c in self.calls_of("git")))
        self.assertFalse(any(" config" in c for c in self.calls_of("git")))

        installer = [c for c in self.calls_of("python3") if "install-update.py" in c]
        self.assertEqual(len(installer), 1)
        self.assertTrue(installer[0].endswith("local-bin/install-update.py --release-tag update-v1.1.0"),
                        installer[0])

        order = self.calls()
        clone_index = order.index(clone_lines[0])
        install_index = order.index(installer[0])
        update_index = next(i for i, c in enumerate(order) if c.startswith("update"))
        self.assertLess(clone_index, install_index)
        self.assertLess(install_index, update_index)

    def test_only_one_repository_is_named(self):
        self.run_script(STUB_TAG_MISSING="1", STUB_RELEASES="update-v1.0.042\n")
        clone_lines = [c for c in self.calls_of("gh") if c.startswith("gh repo clone")]
        self.assertEqual(len(clone_lines), 1)
        self.assertIn("000-0-ai", clone_lines[0])

    def test_existing_folder_is_never_touched(self):
        ai = self.apps / "000-0-ai"
        ai.mkdir(parents=True)
        (ai / "marker.txt").write_text("keep me\n")
        before = self.snapshot(ai)
        result = self.run_script(STUB_RELEASES="update-v1.0.042\n")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual([c for c in self.calls_of("gh") if c.startswith("gh repo clone")], [])
        self.assertEqual(self.snapshot(ai), before)
        self.assertFalse(any("fetch" in c for c in self.calls_of("git")))  # tag present: no fetch
        self.assertEqual(len(self.calls_of("update")), 1)

    def test_rerun_with_nothing_to_do_changes_nothing_before_update(self):
        ai = self.apps / "000-0-ai"
        ai.mkdir(parents=True)
        (ai / "marker.txt").write_text("keep me\n")
        home_before = self.snapshot(self.home)
        apps_before = self.snapshot(self.apps)
        result = self.run_script(STUB_RELEASES="update-v1.0.042\n")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.snapshot(self.home), home_before)
        self.assertEqual(self.snapshot(self.apps), apps_before)
        self.assertEqual(self.sudo_calls(), [])
        self.assertEqual(self.calls()[-1].split(" ")[0], "update")

    def test_owner_can_be_set_by_environment(self):
        self.run_script(STUB_TAG_MISSING="1", STUB_RELEASES="update-v1.0.042\n",
                        BOOTSTRAP_OWNER="other-owner")
        clone_lines = [c for c in self.calls_of("gh") if c.startswith("gh repo clone")]
        self.assertTrue(clone_lines[0].startswith("gh repo clone other-owner/000-0-ai"), clone_lines)

    def test_no_published_tag_stops_before_update(self):
        ai = self.apps / "000-0-ai"
        ai.mkdir(parents=True)
        result = self.run_script(STUB_RELEASES="update-vnext\nlatest\n")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("no published", (result.stdout + result.stderr).lower())
        self.assertEqual(self.calls_of("update"), [])

    def test_missing_update_command_stops(self):
        (self.home / ".local" / "bin" / "update").unlink()
        ai = self.apps / "000-0-ai"
        ai.mkdir(parents=True)
        result = self.run_script(STUB_RELEASES="update-v1.0.042\n")
        self.assertNotEqual(result.returncode, 0)


class StaticTests(unittest.TestCase):
    def script_text(self):
        return SCRIPT.read_text(encoding="utf-8")

    def test_script_is_executable_posix_sh_and_short(self):
        self.assertTrue(SCRIPT.is_file())
        self.assertTrue(os.access(SCRIPT, os.X_OK), "scripts/bootstrap.sh must be executable")
        lines = self.script_text().splitlines()
        self.assertEqual(lines[0], "#!/bin/sh")
        self.assertIn("set -eu", lines[:5])
        self.assertLessEqual(len(lines), 150)
        check = subprocess.run([SH, "-n", str(SCRIPT)], capture_output=True, text=True)
        self.assertEqual(check.returncode, 0, check.stderr)

    def test_script_does_not_write_git_config_or_policy(self):
        text = self.script_text()
        for forbidden in ("git config", "setup-git", "sudoers", "visudo", "pkexec", "--global"):
            self.assertNotIn(forbidden, text)

    def test_name_denylist(self):
        text = self.script_text()
        patterns = {
            "email address": r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}",
            "home path": r"/home/",
            "IPv4 address": r"\b\d{1,3}(?:\.\d{1,3}){3}\b",
            "domain or host name": r"\b[A-Za-z0-9-]+\.(?:com|net|org|io|dev|local|lan|internal|home)\b",
            "private repository name": r"manifest-private",
        }
        for label, pattern in patterns.items():
            with self.subTest(check=label):
                self.assertIsNone(re.search(pattern, text), f"script holds a {label}")
        for name in sorted(set(re.findall(r"\b000-[A-Za-z0-9-]+", text))):
            with self.subTest(repository=name):
                self.assertIn(name, ALLOWED_000, f"script names repository {name}")
        for label, value in (("machine host name", socket.gethostname()),
                             ("machine short host name", platform.node().split(".")[0]),
                             ("local account name", getpass.getuser())):
            if len(value) >= 3:
                with self.subTest(check=label):
                    self.assertNotIn(value, text, f"script holds a {label}")


class ReadmeChecksumTests(unittest.TestCase):
    def test_readme_publishes_the_script_sha256(self):
        digest = hashlib.sha256(SCRIPT.read_bytes()).hexdigest()
        readme = README.read_text(encoding="utf-8")
        published = re.findall(r"SHA-256[^\n]*?\b([0-9a-f]{64})\b", readme)
        self.assertEqual(published, [digest], "README must publish the SHA-256 of scripts/bootstrap.sh")


if __name__ == "__main__":
    unittest.main()
