"""Resolve Android runtime requirements before building, without running npm scripts."""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from urllib.parse import quote
from urllib.request import urlopen

from scripts import build_runtime_pack as pack

REGISTRY = "https://registry.npmjs.org/"
FILES = ("package.json", "package-lock.json", pack.ANDROID_POLICY_FILE)
NAME = re.compile(r"(?:@[a-z0-9][a-z0-9._-]*/)?[a-z0-9][a-z0-9._-]*")
VERSION = re.compile(r"[0-9]+\.[0-9]+\.[0-9]+")


def registry_versions(name):
    with urlopen(REGISTRY + quote(name, safe="@"), timeout=30) as response:
        return json.load(response)["versions"].keys()


def resolve(name, specs, current, lookup=registry_versions):
    if not NAME.fullmatch(name) or name in {"constructor", "prototype"}:
        raise pack.PackBuildError(f"不支持的包名 {name!r}")

    def compatible(version):
        return VERSION.fullmatch(version) and all(pack.version_satisfies(s, version) for s in specs)

    if current and compatible(current):
        return current
    choices = [v for v in lookup(name) if compatible(v)]
    if not choices:
        raise pack.PackBuildError(f"{name} 无共同稳定版本，请复核 {sorted(specs)}")
    version = max(choices, key=pack._parse_version)
    if current and pack._parse_version(version) < pack._parse_version(current):
        raise pack.PackBuildError(f"{name} 需要降级 {current} → {version}，请人工复核")
    return version


def inventory(lock, policy):
    approved = {}
    for path, entry in lock["packages"].items():
        if not path:
            continue
        if (not entry.get("resolved", "").startswith(REGISTRY)
                or not entry.get("integrity", "").startswith("sha512-")
                or any(entry.get(k) for k in ("link", "os", "cpu", "libc", "hasInstallScript"))):
            raise pack.PackBuildError(f"不支持自动同步的锁文件条目 {path}")
        if path not in policy["approvedPackages"] and path not in policy["excludedPackages"]:
            raise pack.PackBuildError(f"新增间接依赖路径，请人工复核：{path}")
        if path not in policy["excludedPackages"]:
            approved[path] = entry["version"]
    for key in ("retainedPackageFiles", "removedPackageFiles"):
        for path, rule in policy[key].items():
            if approved.get(path) != rule["version"]:
                raise pack.PackBuildError(f"{path} 版本变化，请复核文件裁剪规则")
    if len(approved) > policy["budgets"]["maxPackageCount"]:
        raise pack.PackBuildError(f"依赖数量超限 {len(approved)}，请复核")
    return dict(sorted(approved.items()))


def write(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def sync_entries(cores, target, policy):
    snapshots = {}
    for label, directory in cores.items():
        deps = pack.source_dependencies(pack.read_json(directory / "package.json"))
        entries = pack.scan_runtime_entries(directory, target)
        snapshots[label] = entries
        if "@ani-uni/dan-any" in deps:
            policy["danAnyV3ImportsByCore"][label] = {
                name: entries.get(name, []) for name in pack.DAN_PAIR
            }
        before = policy.get("runtimeImportsByCore", {}).get(label, {})
        for name in sorted(before.keys() | entries.keys()):
            old, new = set(before.get(name, [])), set(entries.get(name, []))
            if old != new:
                print(f"{label} {name} 新增 {sorted(new-old)} 移除 {sorted(old-new)}")
    policy["runtimeImportsByCore"] = snapshots
    policy["runtimeImportPackages"] = sorted(target)
    # Per-core snapshots replace the old cross-core list for direct packages.
    for name in target:
        policy["reviewedCoreImports"].pop(name, None)


def sync(root, cores):
    package, lock, policy = [pack.read_json(root / file) for file in FILES]
    original = package["dependencies"]
    pack.validate_lockfile(lock, original)
    pack.validate_policy_lock_inventory(lock, policy)
    excluded = pack.validate_excluded_core_dependency_references(cores, policy)
    requirements = {}
    for label, directory in cores.items():
        core = pack.read_json(directory / "package.json")
        effective, ignored = pack.effective_coverage(label, directory, core, package, policy, excluded)
        for name, spec in pack.android_core_dependencies(core, ignored).items():
            if effective["dependencies"].get(name) != original.get(name):
                pack.validate_core_coverage({"dependencies": {name: spec}}, effective, label)
                continue
            requirements.setdefault(name, set()).add(spec)

    # Preserve host and legacy pins even if neither core declares them.
    managed = set(policy.get("autoManagedDependencies", []))
    target = {k: v for k, v in original.items() if k not in managed or k in requirements}
    unknown = requirements.keys() - original.keys()
    if unknown:
        raise pack.PackBuildError(f"新增直接依赖，请人工复核：{sorted(unknown)}")
    pair = pack.DAN_PAIR
    if all(name in requirements for name in pair):
        common = requirements[pair[0]] | requirements[pair[1]]
        for name in pair:
            requirements[name] = common
    for name, specs in sorted(requirements.items()):
        target[name] = resolve(name, specs, original.get(name))
    if target.get(pair[0]) != target.get(pair[1]):
        raise pack.PackBuildError("dan-any 的 JS 与 WASM 版本不一致，请复核")
    sync_entries(cores, target, policy)
    for name in sorted(original.keys() | target.keys()):
        if target.get(name) != original.get(name):
            print(f"{name}: {original.get(name)} -> {target.get(name)}", flush=True)
    policy["autoManagedDependencies"] = sorted((managed | (target.keys() - original.keys())) & target.keys())
    package["dependencies"] = dict(sorted(target.items()))
    with tempfile.TemporaryDirectory() as tmp:
        stage = Path(tmp)
        write(stage / FILES[0], package)
        shutil.copyfile(root / FILES[1], stage / FILES[1])
        if target != original:
            subprocess.run(["npm", "install", "--package-lock-only", "--ignore-scripts",
                            "--no-audit", "--no-fund", "--engine-strict", "--registry=" + REGISTRY],
                           cwd=stage, check=True, timeout=180)
            candidate = pack.read_json(stage / FILES[1])
            pack.validate_lockfile(candidate, target)
            policy["approvedPackages"] = inventory(candidate, policy)
        write(stage / FILES[2], policy)
        pack.validate_runtime_definition(stage, cores)
        for file in FILES:
            shutil.copyfile(stage / file, root / file)


if __name__ == "__main__":
    sync(Path("runtime"), {"stable": Path(sys.argv[1]), "dev": Path(sys.argv[2])})
