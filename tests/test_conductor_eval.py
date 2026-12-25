import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from evals.conductor import run

RULES = "# Start\nglobal-only\n### Conductor\nother\n## Conductor\nroute\n## End\nend\n"
# Runs the script with a permissive umask, and exits 99 if it starts a process,
# opens a socket, or opens or lists anything under the synthetic home.
AUDITED = """
import os, runpy, sys
home, script = sys.argv[1:3]
def hook(event, args):
    if event.startswith(("subprocess.", "socket.", "os.system", "os.exec", "os.fork",
                         "os.posix_spawn", "os.spawn", "pty.")):
        os._exit(99)
    if event in ("open", "os.listdir", "os.scandir") and (str(args[0]) + "/").startswith(home + "/"):
        os._exit(99)
os.umask(0)
sys.argv = sys.argv[2:]
sys.addaudithook(hook)
runpy.run_path(script, run_name="__main__")
"""


class ConductorTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.home = self.root / "home"
        (self.home / ".codex").mkdir(parents=True)
        for name in ("AGENTS.md", ".codex/AGENTS.md", ".codex/auth.json"):
            (self.home / name).write_text("HOME-SENTINEL")
        self.tmp = self.root / "tmp"
        self.tmp.mkdir(mode=0o700)
        self.inputs = [self.write("global.md", RULES), self.write("home.md", "home-only"),
                       self.write("skill.md", "skill-text")]
        self.cases = [json.loads(line) for line in run.CASES.read_text().splitlines()]
        self.answers = {case["id"]: case["expected"] for case in self.cases}
        self.good = self.write("good.json", json.dumps(self.answers))

    def write(self, name, text):
        path = self.root / name
        path.write_bytes(text if isinstance(text, bytes) else text.encode())
        return path

    def cli(self, *args, script=run.__file__, tmp=None):
        env = {"HOME": str(self.home), "CODEX_HOME": str(self.home / ".codex"),
               "TMPDIR": str(tmp or self.tmp), "OPENAI_API_KEY": "ENV-SENTINEL",
               "CODEX_API_KEY": "ENV-SENTINEL"}
        result = subprocess.run(
            # Apple's Python otherwise looks for its own bytecode cache under HOME.
            [sys.executable, "-X", f"pycache_prefix={self.root / 'pycache'}", "-c", AUDITED,
             str(self.home), str(script), *map(str, args)],
            cwd=self.root, env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=30)
        self.assertNotIn("SENTINEL", result.stdout + result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        return result

    def export(self, inputs=None, **kwargs):
        rules, home, skill = inputs or self.inputs
        return self.cli("export", "--global-rules", rules, "--home-rules", home,
                        "--skill", skill, **kwargs)

    def grade(self, full, focused):
        return self.cli("grade", "--full", full, "--focused", focused)

    def test_contexts(self):
        data = run.contexts(RULES, "home", "skill")
        self.assertIn(RULES, data["full"])
        self.assertIn("home", data["full"])
        self.assertEqual(data["focused"].split(), ["##", "Conductor", "route", "skill"])
        for bad in ("no heading", "## Conductor", RULES + "\n" + RULES):
            with self.assertRaises(run.EvalError):
                run.contexts(bad, "home", "skill")
        for heading in ("# Other", "## Other", "##"):
            with self.subTest(heading=heading):
                focused = run.contexts(f"## Conductor\nroute\n### Deep\nkeep\n{heading}\nother\n",
                                       "home", "skill")["focused"]
                self.assertEqual(focused.split(), ["##", "Conductor", "route", "###", "Deep", "keep", "skill"])
                with self.assertRaises(run.EvalError):
                    run.contexts(f"## Conductor\n{heading}\nother\n", "home", "skill")

    def test_export(self):
        result = self.export()
        self.assertEqual(result.returncode, 0, result.stderr)
        directory, = self.tmp.iterdir()
        self.assertIn(json.dumps(str(directory)), result.stdout)
        self.assertEqual(stat.S_IMODE(directory.stat().st_mode), 0o700)
        self.assertEqual({p.name for p in directory.iterdir()}, {"full.txt", "focused.txt"})
        prompts = {}
        for path in directory.iterdir():
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
            text = path.read_text()
            self.assertNotIn("SENTINEL", text)
            self.assertNotIn("expected", text)
            guide, rest = text.split("\nCandidate instructions:\n")
            context, cases = rest.split("\nCases:\n")
            self.assertEqual(guide, run.GUIDE)
            self.assertEqual(json.loads(cases), [
                {"id": case["id"], "scenario": case["scenario"]} for case in self.cases])
            prompts[path.stem] = context
        self.assertEqual(len(self.cases), 13)
        self.assertEqual(prompts, run.contexts(RULES, "home-only", "skill-text"))
        self.assertNotIn("global-only", prompts["focused"])
        self.assertNotIn("home-only", prompts["focused"])

    def test_unsafe_inputs(self):
        link = self.root / "SENTINEL-link"
        link.symlink_to(self.inputs[0])
        fifo = self.root / "SENTINEL-fifo"
        os.mkfifo(fifo)
        bad = [link, fifo, self.root, self.root / "SENTINEL-missing", Path("/dev/null"),
               self.write("SENTINEL-empty", ""), self.write("SENTINEL-bytes", b"SENTINEL\xff"),
               self.write("SENTINEL-large", "x" * (run.MAX_CHARS + 1))]
        for path in bad:
            for position in range(3):
                with self.subTest(path=path.name, position=position):
                    inputs = list(self.inputs)
                    inputs[position] = path
                    self.assertEqual(self.export(inputs).returncode, 2)
            with self.subTest(path=path.name, command="grade"):
                self.assertEqual(self.grade(path, self.good).returncode, 2)
                self.assertEqual(self.grade(self.good, path).returncode, 2)
        no_section = self.write("SENTINEL-section", "SENTINEL")
        self.assertEqual(self.export([no_section, *self.inputs[1:]]).returncode, 2)
        self.assertEqual(list(self.tmp.iterdir()), [])

    def test_symlinked_parents(self):
        (self.root / "real/sub").mkdir(parents=True)
        (self.root / "SENTINEL-link").symlink_to(self.root / "real")
        names = [path.name for path in self.inputs]
        for name in (*names, "good.json"):
            shutil.copy(self.root / name, self.root / "real/sub")
        other = shutil.copy(self.good, self.root / "other.json")
        # The commands run in self.root. Every path here reaches a valid file if symlinks are followed.
        for prefix in ("SENTINEL-link/sub/", f"{self.root}/SENTINEL-link/sub/", "SENTINEL-link/../",
                       "real/../SENTINEL-link/sub/"):
            for position in range(3):
                with self.subTest(prefix=prefix, position=position):
                    inputs = list(names)
                    inputs[position] = prefix + names[position]
                    self.assertEqual(self.export(inputs).returncode, 2)
            with self.subTest(prefix=prefix, command="grade"):
                self.assertEqual(self.grade(prefix + "good.json", other).returncode, 2)
                self.assertEqual(self.grade(other, prefix + "good.json").returncode, 2)
        self.assertEqual(list(self.tmp.iterdir()), [])
        for prefix in ("", "./real/sub/", "real/../", f"{self.root}/real/../"):
            with self.subTest(prefix=prefix):
                self.assertEqual(self.export([prefix + name for name in names]).returncode, 0)
                self.assertEqual(self.grade(prefix + "good.json", other).returncode, 0)

    def test_temporary_directory_inside_repository(self):
        # A synthetic checkout, so the test never writes to the real one.
        checkout = self.root / "checkout"
        script = checkout / "evals/conductor/run.py"
        script.parent.mkdir(parents=True)
        shutil.copy(run.__file__, script)
        shutil.copy(run.CASES, script.parent)
        inside = checkout / "scratch"
        inside.mkdir()
        link = self.root / "link"
        link.symlink_to(inside)
        other = self.root / "other"
        (other / ".git").mkdir(parents=True)
        for tmp in (inside, link, other):
            with self.subTest(tmp=tmp.name):
                self.assertEqual(self.export(script=script, tmp=tmp).returncode, 2)
        self.assertEqual(list(inside.iterdir()), [])
        self.assertEqual([p.name for p in other.iterdir()], [".git"])
        self.assertEqual(self.export(script=script).returncode, 0)

    def test_replaceable_temporary_directory(self):
        parent = self.root / "SENTINEL-parent"
        child = parent / "child"
        child.mkdir(parents=True)
        child.chmod(0o700)
        link = self.root / "SENTINEL-link"
        link.symlink_to(child)
        for mode in (0o777, 0o775, 0o757):
            parent.chmod(mode)
            for tmp in (parent, child, link):
                with self.subTest(mode=oct(mode), tmp=tmp.name):
                    result = self.export(tmp=tmp)
                    self.assertEqual((result.returncode, result.stdout), (2, ""))
                    self.assertIn("could be replaced by another user", result.stderr)
                    self.assertEqual(list(parent.iterdir()), [child])
                    self.assertEqual(list(child.iterdir()), [])
        # A successful export prints its path, so drop the sentinel name.
        parent = parent.rename(self.root / "sticky")
        parent.chmod(0o1777)
        for tmp in (parent, parent / "child"):
            with self.subTest(mode="sticky", tmp=tmp.name):
                result = self.export(tmp=tmp)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(len(list(tmp.glob("conductor-eval-*/*.txt"))), 2)

    def test_temporary_directory_owner_and_type(self):
        run.check_not_replaceable(self.tmp)
        link = self.root / "link"
        link.symlink_to(self.tmp)
        for path in (link, self.good):
            with self.subTest(path=path.name), self.assertRaises(run.EvalError):
                run.check_not_replaceable(path)
        # Only the owner of self.tmp changes, to neither root nor this user, so this also holds as root.
        real_lstat = os.lstat

        def foreign_lstat(path, *args, **kwargs):
            info = real_lstat(path, *args, **kwargs)
            if os.fspath(path) != str(self.tmp):
                return info
            return os.stat_result((*info[:4], os.geteuid() + 1, *info[5:]))

        with patch.object(run.tempfile, "gettempdir", return_value=str(self.tmp)), \
                patch.object(run.os, "lstat", side_effect=foreign_lstat), \
                patch.object(run.tempfile, "mkdtemp") as mkdtemp:
            with self.assertRaises(run.EvalError):
                run.export({"full": "a", "focused": "b"})
        mkdtemp.assert_not_called()

    def test_never_overwrites_and_cleans_up(self):
        target = self.write("target", "keep")
        link = self.root / "link"
        link.symlink_to(target)
        dangling = self.root / "dangling"
        dangling.symlink_to(self.root / "absent")
        for path in (target, link, dangling):
            with self.assertRaises(FileExistsError):
                run.write_new(path, "new")
        self.assertEqual(target.read_text(), "keep")
        self.assertFalse((self.root / "absent").exists())
        with patch.object(run.tempfile, "gettempdir", return_value=str(self.tmp)), \
                patch.object(run, "write_new", side_effect=[None, OSError]):
            with self.assertRaises(OSError):
                run.export({"full": "a", "focused": "b"})
        self.assertEqual(list(self.tmp.iterdir()), [])

    def test_grade(self):
        copy = self.write("copy.json", json.dumps(self.answers))
        result = self.grade(self.good, copy)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("not verified", result.stdout)
        answers = dict(self.answers, receipt="SENTINEL", **{"SENTINEL-key": "read"})
        del answers["missing"]
        bad = self.write("bad.json", json.dumps(answers))
        line = "13 cases, wrong or missing: missing, receipt, unknown keys: 1"
        for label, pair in (("full", (bad, copy)), ("focused", (copy, bad))):
            result = self.grade(*pair)
            self.assertEqual(result.returncode, 1)
            self.assertIn(f"{label}: {line}\n", result.stdout)
        extra = self.write("extra.json", json.dumps(dict(self.answers, extra="read")))
        self.assertEqual(self.grade(extra, copy).returncode, 1)
        self.assertEqual(self.grade(self.write("none.json", "{}"), copy).returncode, 1)

    def test_grade_needs_two_files(self):
        hard_link = self.root / "hard.json"
        os.link(self.good, hard_link)
        for path in (self.good, hard_link):
            self.assertEqual(self.grade(self.good, path).returncode, 2)

    def test_invalid_answers(self):
        text = json.dumps(self.answers)
        right, wrong, escaped = '"ambient": "read"', '"ambient": "SENTINEL"', '"\\u0061mbient": "read"'
        self.assertIn(right, text)
        invalid = {
            "wrong then right": text.replace(right, wrong + ", " + right),
            "right then wrong": text.replace(right, right + ", " + wrong),
            "identical": text.replace(right, right + ", " + right),
            "escaped": text.replace(right, right + ", " + escaped),
            "escaped first": text.replace(right, escaped + ", " + wrong),
            "unknown duplicate": text.replace(right, right + ', "SENTINEL": "a", "SENTINEL": "b"'),
            "fenced": "```json\n" + text + "\n```",
            "prose": "SENTINEL " + text,
            "two objects": text + text,
            "truncated": text[:-1],
            "array": "[" + text + "]",
            "null value": text.replace(right, '"ambient": null'),
            "nested value": text.replace(right, '"ambient": {"SENTINEL": "read"}'),
            "deep": "[" * 100_000,
        }
        for name, content in invalid.items():
            with self.subTest(name=name):
                path = self.write("invalid.json", content)
                for pair in ((path, self.good), (self.good, path)):
                    result = self.grade(*pair)
                    self.assertEqual((result.returncode, result.stdout), (2, ""))

    def test_invalid_arguments(self):
        for args in ((), ("SENTINEL",), ("export",), ("grade", "--full", "SENTINEL"),
                     ("grade", "--full", "a", "--focused", "b", "--SENTINEL")):
            with self.subTest(args=args):
                result = self.cli(*args)
                self.assertEqual((result.returncode, result.stdout), (2, ""))
        self.assertEqual(list(self.tmp.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
