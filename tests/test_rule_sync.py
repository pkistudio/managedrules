"""Exercise rule sync without Git, GitHub credentials or network access."""
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "sync-managed-rules.mjs"
RETIRED = ("pkistudiojs", "certgadgets", "pvkgadgets", "asn1instancebuilder", "asn1defsifter")


class RuleSyncTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.target = self.root / "absent-checkout"

    def sync(self, manifest, *options):
        return subprocess.run(
            [shutil.which("node"), SCRIPT, "--manifest", manifest, "--target-dir", self.target, *options],
            cwd=self.root, capture_output=True, text=True, env={"PATH": str(self.root)},
        )

    def test_retired_manifests_skip_before_git_or_writes(self):
        for name in RETIRED:
            for options in ([], ["--dry-run"]):
                with self.subTest(name=name, options=options):
                    result = self.sync(ROOT / "manifests" / f"{name}.yml", *options)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertIn(f"Rule sync disabled for pkistudio/{name}.", result.stdout)
                    self.assertFalse(self.target.exists())

    def test_enabled_and_unflagged_manifests_still_detect_drift(self):
        for setting in ("", "syncEnabled: true"):
            with self.subTest(setting=setting):
                result = self.sync(self.example_manifest(setting), "--dry-run")
                self.assertEqual(result.returncode, 1)
                self.assertIn("created: example.md", result.stdout)
                self.assertFalse(self.target.exists())

    def test_invalid_flag_fails_before_sync(self):
        result = self.sync(self.example_manifest('syncEnabled: "false"'))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("must use true or false for syncEnabled", result.stderr)
        self.assertFalse(self.target.exists())

    def example_manifest(self, setting):
        manifest = self.root / "manifests" / "example.yml"
        manifest.parent.mkdir(exist_ok=True)
        (self.root / "source.md").write_text("Example", encoding="utf-8")
        manifest.write_text(f"""repository: example/product
{setting}
defaultBranch: main
branchPrefix: sync/rules
commitMessage: Sync rules
pullRequest:
  title: Sync rules
  body: Update example
files:
  - source: source.md
    target: example.md
""", encoding="utf-8")
        return manifest
