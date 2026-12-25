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

    def test_unknown_transitive_package(self):
        root = Path(__file__).resolve().parents[1] / "runtime"
        policy = pack.load_android_policy(root / pack.ANDROID_POLICY_FILE)
        lock = pack.read_json(root / "package-lock.json")
        lock["packages"]["node_modules/unknown"] = lock["packages"]["node_modules/pako"]
        with self.assertRaisesRegex(pack.PackBuildError, "新增间接依赖"):
            inventory(lock, policy)

    def test_entry_changes_without_version_change(self):
        import shutil
        import tempfile
        from unittest.mock import patch
        from scripts import sync_runtime as module

        with tempfile.TemporaryDirectory() as tmp, \
                patch.object(pack, "validate_excluded_core_dependency_references", return_value=set()), \
                patch.object(pack, "validate_runtime_definition") as validate, \
                patch.object(module.subprocess, "run", side_effect=AssertionError("unexpected npm")):
            root = Path(tmp) / "runtime"
            shutil.copytree(Path(__file__).resolve().parents[1] / "runtime", root)
            cores = {label: Path(tmp) / label for label in ("stable", "dev")}
            js, wasm = "@dan-uni/dan-any", "@ani-uni/dan-any"
            for label, directory in cores.items():
                directory.mkdir()
                module.write(directory / "package.json", {"dependencies": {js: "^3.6.6", wasm: "^3.6.6"}})
                (directory / "core.js").write_text(f"import '{js}/{label}'; import('opencc-js/core')")
            before = [(root / file).read_bytes() for file in module.FILES]
            validate.side_effect = pack.PackBuildError("fixture")
            with self.assertRaisesRegex(pack.PackBuildError, "fixture"):
                module.sync(root, cores)
            self.assertEqual(before, [(root / file).read_bytes() for file in module.FILES])
            validate.side_effect = None
            module.sync(root, cores)
            policy = pack.read_json(root / module.FILES[2])
            pack.validate_reviewed_core_imports(cores, policy)
            (cores["stable"] / "core.js").write_text(f"import '{js}/renamed'")
            with self.assertRaises(pack.PackBuildError):
                pack.validate_reviewed_core_imports(cores, policy)
            module.sync(root, cores)
            policy = pack.read_json(root / module.FILES[2])
            pack.validate_reviewed_core_imports(cores, policy)
            self.assertEqual(policy["runtimeImportsByCore"]["stable"], {js: [js + "/renamed"]})
            self.assertEqual(policy["danAnyV3ImportsByCore"]["dev"][js], [js + "/dev"])
            self.assertEqual(before[1], (root / module.FILES[1]).read_bytes())
            (cores["dev"] / "core.js").write_text("import 'pako/../escape'")
            with self.assertRaisesRegex(pack.PackBuildError, "不支持自动适配"):
                module.sync(root, cores)
            module.write(cores["dev"] / "package.json", {"dependencies": {"demo": "^1.0.0"}})
            with self.assertRaisesRegex(pack.PackBuildError, "新增直接依赖"):
                module.sync(root, cores)
