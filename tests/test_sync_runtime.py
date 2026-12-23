import unittest
from pathlib import Path

from scripts.sync_runtime import inventory, pack, resolve


class SyncTests(unittest.TestCase):
    def test_keep_compatible_pin_offline(self):
        self.assertEqual(resolve("demo", {"^1.0.0"}, "1.2.0", self.fail), "1.2.0")

    def test_shared_stable_version(self):
        versions = ["1.1.1", "1.1.3", "1.2.0", "1.1.5-beta"]
        for current in (None, "1.0.0"):
            self.assertEqual(resolve("demo", {"^1.1.0", "~1.1.0"}, current,
                                     lambda _: versions), "1.1.3")

    def test_conflict_downgrade_and_invalid_name(self):
        for name, specs in (("demo", {"^1.0.0", "^2.0.0"}), ("demo", {"1.0.0"}),
                            ("../demo", {"^2.0.0"})):
            with self.assertRaises(pack.PackBuildError):
                resolve(name, specs, "2.0.0", lambda _: ["1.0.0", "2.0.0"])

    def test_inventory_and_guardrails(self):
        root = Path(__file__).resolve().parents[1] / "runtime"
        policy = pack.load_android_policy(root / pack.ANDROID_POLICY_FILE)
        lock = pack.read_json(root / "package-lock.json")
        self.assertEqual(inventory(lock, policy), policy["approvedPackages"])
        entry = lock["packages"]["node_modules/pako"]
        for key, value in (("resolved", "file:test"), ("hasInstallScript", True),
                           ("os", ["linux"]), ("version", "0.0.1")):
            old = entry.copy()
            entry[key] = value
            with self.assertRaises(pack.PackBuildError):
                inventory(lock, policy)
            entry.clear()
            entry.update(old)

    def test_sync_add_failure_and_removal(self):
        import shutil
        import tempfile
        from unittest.mock import patch
        from scripts import sync_runtime as module

        def fake_npm(args, cwd, **kwargs):
            self.assertIn("--ignore-scripts", args)
            lock = pack.read_json(cwd / "package-lock.json")
            deps = pack.read_json(cwd / "package.json")["dependencies"]
            packages = lock["packages"]
            packages[""]["dependencies"] = deps
            if "demo" in deps:
                packages["node_modules/demo"] = {
                    "version": "1.0.0", "resolved": module.REGISTRY + "demo/-/demo.tgz",
                    "integrity": "sha512-fixture",
                }
            else:
                packages.pop("node_modules/demo")
            module.write(cwd / "package-lock.json", lock)

        with tempfile.TemporaryDirectory() as tmp, \
                patch.object(pack, "validate_excluded_core_dependency_references", return_value=set()), \
                patch.object(pack, "validate_runtime_definition") as validate, \
                patch.object(module.subprocess, "run", side_effect=fake_npm), \
                patch.object(module, "resolve", return_value="1.0.0"):
            root = Path(tmp) / "runtime"
            root.mkdir()
            for file in module.FILES:
                shutil.copyfile(Path(__file__).resolve().parents[1] / "runtime" / file, root / file)
            cores = {label: Path(tmp) / label for label in ("stable", "dev")}
            for directory in cores.values():
                directory.mkdir()
                module.write(directory / "package.json", {"dependencies": {"demo": "^1.0.0"}})
            before = [(root / file).read_bytes() for file in module.FILES]
            validate.side_effect = pack.PackBuildError("fixture")
            with self.assertRaises(pack.PackBuildError):
                module.sync(root, cores)
            self.assertEqual(before, [(root / file).read_bytes() for file in module.FILES])
            validate.side_effect = None
            module.sync(root, cores)
            self.assertEqual(pack.read_json(root / module.FILES[2])["autoManagedDependencies"], ["demo"])
            for directory in cores.values():
                module.write(directory / "package.json", {})
            module.sync(root, cores)
            self.assertNotIn("demo", pack.read_json(root / "package.json")["dependencies"])
