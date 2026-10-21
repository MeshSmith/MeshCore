#!/usr/bin/env python3
"""Build and package the three MeshSmith variants without editing upstream files."""
import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import zipfile

# Keep helper imports from creating untracked files that taint build provenance.
sys.dont_write_bytecode = True
from p4_artifacts import SCHEMA_VERSION, TARGETS as P4_TARGETS, package_metadata, verify_metadata

ROOT = Path(__file__).resolve().parents[2]
CONFIG = Path(__file__).with_name("release.json")
ALLOWED = (
    "variants/meshsmith/", "variants/meshsmith_photon_c6/",
    "variants/meshsmith_photon_nrf/", "variants/ethermesh_1w/",
)
WORKFLOW = ".github/workflows/build-meshsmith.yml"


def git(*args):
    return subprocess.check_output(["git", *args], cwd=ROOT, text=True).strip()


def verify_upstream(config):
    base = config["upstream_commit"]
    git("cat-file", "-e", base + "^{commit}")
    changed = set(git("diff", "--name-only", base, "--").splitlines())
    changed.update(git("ls-files", "--others", "--exclude-standard").splitlines())
    unexpected = sorted(p for p in changed if p != WORKFLOW and not p.startswith(ALLOWED))
    if unexpected:
        raise RuntimeError("Changes outside MeshSmith variants/build workflow:\n" + "\n".join(unexpected))
    print(f"Upstream verified: {config['upstream_tag']} ({base[:12]})", flush=True)


def pio_command():
    for name in ("pio", "platformio"):
        if shutil.which(name):
            return [shutil.which(name)]
    core = Path(os.environ.get("PLATFORMIO_CORE_DIR", Path.home() / ".platformio"))
    for relative in ("penv/Scripts/pio.exe", "penv/bin/pio"):
        candidate = core / relative
        if candidate.is_file():
            return [str(candidate)]
    return [sys.executable, "-m", "platformio"]


def run(args, env=None):
    subprocess.run([str(a) for a in args], cwd=ROOT, env=env, check=True)


def build_target(config, target, platform, jobs, output):
    if target.startswith("EtherMesh") and target not in P4_TARGETS:
        raise RuntimeError(f"EtherMesh target has no silicon compatibility definition: {target}")
    version = config["version"]
    source_commit = git("rev-parse", "HEAD")
    source_dirty = bool(git("status", "--porcelain"))
    output.mkdir(parents=True, exist_ok=True)
    # Remove only this target's prior package so failed builds cannot look complete.
    for item in output.iterdir():
        if item.is_file():
            item.unlink()
    env = os.environ.copy()
    # Pioarduino releases use identical package names for incompatible SDKs.
    # Separate packages by chip so building P4 cannot replace C6's active SDK.
    chip = "nrf52" if platform == "nrf52" else ("esp32p4" if target.startswith("EtherMesh") else "esp32c6")
    core = Path(env.get("PLATFORMIO_CORE_DIR", Path.home() / ".platformio"))
    if chip != "nrf52":
        env["PLATFORMIO_PACKAGES_DIR"] = str(core / "meshsmith-packages" / chip)
    # PlatformIO invalidates the whole build directory when package configuration
    # changes. Keep that directory separate too, including its project checksum.
    env["PLATFORMIO_BUILD_DIR"] = str(ROOT / ".pio" / ("meshsmith-build-" + chip))
    date = datetime.now(timezone.utc).strftime("%d-%b-%Y")
    env["PLATFORMIO_BUILD_FLAGS"] = (
        env.get("PLATFORMIO_BUILD_FLAGS", "")
        + f" -DFIRMWARE_VERSION='\"{version}\"' -DFIRMWARE_BUILD_DATE='\"{date}\"'"
    )
    command = pio_command() + ["run", "-e", target, "-j", str(jobs)]
    run(command, env)
    build_dir = Path(env["PLATFORMIO_BUILD_DIR"]) / target
    if platform == "esp32":
        merged = build_dir / "firmware-merged.bin"
        merged.unlink(missing_ok=True)
        env["MERGED_BIN_PATH"] = '"' + merged.as_posix() + '"'
        run(command + ["-t", "mergebin"], env)
        sources = [build_dir / "firmware.bin", merged]
    else:
        uf2 = build_dir / "firmware.uf2"
        uf2.unlink(missing_ok=True)
        run([sys.executable, ROOT / "bin/uf2conv/uf2conv.py", build_dir / "firmware.hex",
             "-c", "-o", uf2, "-f", "0xADA52840"], env)
        sources = [uf2, build_dir / "firmware.zip"]
    files = []
    p4_metadata = package_metadata(target, build_dir) if target in P4_TARGETS else {}
    for source in sources:
        if not source.is_file() or not source.stat().st_size:
            raise RuntimeError(f"Missing build output: {source}")
        suffix = "-merged.bin" if source.name == "firmware-merged.bin" else source.suffix
        destination = output / f"{target}-{version}{suffix}"
        shutil.copy2(source, destination)
        files.append({"name": destination.name, "bytes": destination.stat().st_size,
                      "sha256": hashlib.sha256(destination.read_bytes()).hexdigest()})
    manifest = {
        "schema_version": SCHEMA_VERSION,
        "version": version, "target": target, "platform": platform,
        "upstream_tag": config["upstream_tag"], "upstream_commit": config["upstream_commit"],
        "source_commit": source_commit,
        "source_dirty": (source_dirty or bool(git("status", "--porcelain"))
                         or source_commit != git("rev-parse", "HEAD")),
        "built_at": datetime.now(timezone.utc).isoformat(),
        "hardware_verified": False, "files": files,
        **p4_metadata,
    }
    manifest_text = json.dumps(manifest, indent=2) + "\n"
    (output / "manifest.json").write_text(manifest_text, encoding="utf-8")
    # Unique release-asset names keep the four EtherMesh manifests from colliding.
    (output / f"{target}-{version}-manifest.json").write_text(manifest_text, encoding="utf-8")
    (output / "SHA256SUMS").write_text(
        "".join(f"{f['sha256']}  {f['name']}\n" for f in files), encoding="utf-8")
    print(f"Packaged {target}: {output}", flush=True)


def verify_artifacts(config, selected, output):
    if git("status", "--porcelain"):
        raise RuntimeError("Artifact verification requires a clean source tree; commit changes and rebuild")
    commit = git("rev-parse", "HEAD")
    for target, platform in selected:
        if target.startswith("EtherMesh") and target not in P4_TARGETS:
            raise RuntimeError(f"EtherMesh target has no silicon compatibility definition: {target}")
        directory = output / target
        manifest_bytes = (directory / "manifest.json").read_bytes()
        named_manifest = directory / f"{target}-{config['version']}-manifest.json"
        if named_manifest.read_bytes() != manifest_bytes:
            raise RuntimeError(f"{target}: named manifest does not match manifest.json")
        manifest = json.loads(manifest_bytes)
        expected = {"version": config["version"], "target": target, "platform": platform,
                    "upstream_commit": config["upstream_commit"], "source_commit": commit,
                    "source_dirty": False}
        for key, value in expected.items():
            if manifest.get(key) != value:
                raise RuntimeError(f"{target}: {key} does not match this clean source commit; rebuild")
        suffixes = [".bin", "-merged.bin"] if platform == "esp32" else [".uf2", ".zip"]
        names = {f"{target}-{config['version']}{suffix}" for suffix in suffixes}
        if {f["name"] for f in manifest["files"]} != names or len(manifest["files"]) != len(names):
            raise RuntimeError(f"{target}: incomplete or unexpected artifact list")
        for item in manifest["files"]:
            data = (directory / item["name"]).read_bytes()
            if len(data) != item["bytes"] or hashlib.sha256(data).hexdigest() != item["sha256"]:
                raise RuntimeError(f"{target}: checksum mismatch for {item['name']}")
        if target in P4_TARGETS:
            stem = f"{target}-{config['version']}"
            verify_metadata(target, manifest, (directory / (stem + ".bin")).read_bytes(),
                            (directory / (stem + "-merged.bin")).read_bytes())
    print(f"Verified {len(selected)} artifact sets from {commit[:12]}. Hardware testing is still required.")


def main():
    config = json.loads(CONFIG.read_text(encoding="utf-8"))
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--board", choices=["all", *config["boards"]], default="all")
    parser.add_argument("--target", help="Build one exact target instead of a complete board")
    parser.add_argument("--check", action="store_true", help="Only verify upstream isolation")
    parser.add_argument("--list", action="store_true", help="List selected targets")
    parser.add_argument("--check-artifacts", action="store_true", help="Verify complete files, hashes and clean source provenance")
    parser.add_argument("--zip", action="store_true", help="Verify and zip existing artifacts without rebuilding")
    parser.add_argument("--jobs", type=int, default=min(os.cpu_count() or 2, 8))
    args = parser.parse_args()
    if args.jobs < 1:
        parser.error("--jobs must be positive")
    selected = [(target, board["platform"]) for name, board in config["boards"].items()
                if args.board in ("all", name) for target in board["targets"]
                if args.target is None or args.target == target]
    if not selected:
        parser.error("Unknown target or target does not belong to the selected board")
    if args.list:
        print("\n".join(target for target, _ in selected))
        return
    verify_upstream(config)
    if args.check:
        return
    output = ROOT / "out" / "meshsmith" / config["version"]
    if args.check_artifacts or args.zip:
        verify_artifacts(config, selected, output)
        if args.zip:
            archive = output / f"meshsmith-{args.board}-{config['version']}-{git('rev-parse', '--short', 'HEAD')}.zip"
            with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as bundle:
                bundle.write(Path(__file__).with_name("README.md"), "README.md")
                for target, _ in selected:
                    for path in sorted((output / target).iterdir()):
                        if path.is_file():
                            bundle.write(path, str(path.relative_to(output)))
            print(archive)
        return
    failures = []
    for target, platform in selected:
        try:
            build_target(config, target, platform, args.jobs, output / target)
        except (RuntimeError, subprocess.CalledProcessError) as exc:
            failures.append(target)
            print(f"FAILED {target}: {exc}", file=sys.stderr, flush=True)
    if failures:
        raise RuntimeError("Failed targets: " + ", ".join(failures))
    print(f"All {len(selected)} targets built. Hardware testing is still required.\n{output}")


if __name__ == "__main__":
    try:
        main()
    except (RuntimeError, subprocess.CalledProcessError, OSError, ValueError) as error:
        sys.exit(str(error))
