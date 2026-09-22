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
    version = config["version"]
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
    date = datetime.now(timezone.utc).strftime("%d-%b-%Y")
    env["PLATFORMIO_BUILD_FLAGS"] = (
        env.get("PLATFORMIO_BUILD_FLAGS", "")
        + f" -DFIRMWARE_VERSION='\"{version}\"' -DFIRMWARE_BUILD_DATE='\"{date}\"'"
    )
    command = pio_command() + ["run", "-e", target, "-j", str(jobs)]
    run(command, env)
    build_dir = ROOT / ".pio" / "build" / target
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
    for source in sources:
        if not source.is_file() or not source.stat().st_size:
            raise RuntimeError(f"Missing build output: {source}")
        suffix = "-merged.bin" if source.name == "firmware-merged.bin" else source.suffix
        destination = output / f"{target}-{version}{suffix}"
        shutil.copy2(source, destination)
        files.append({"name": destination.name, "bytes": destination.stat().st_size,
                      "sha256": hashlib.sha256(destination.read_bytes()).hexdigest()})
    manifest = {
        "version": version, "target": target, "platform": platform,
        "upstream_tag": config["upstream_tag"], "upstream_commit": config["upstream_commit"],
        "source_commit": git("rev-parse", "HEAD"),
        "source_dirty": bool(git("status", "--porcelain")),
        "built_at": datetime.now(timezone.utc).isoformat(),
        "hardware_verified": False, "files": files,
    }
    (output / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    (output / "SHA256SUMS").write_text(
        "".join(f"{f['sha256']}  {f['name']}\n" for f in files), encoding="utf-8")
    print(f"Packaged {target}: {output}", flush=True)


def main():
    config = json.loads(CONFIG.read_text(encoding="utf-8"))
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--board", choices=["all", *config["boards"]], default="all")
    parser.add_argument("--target", help="Build one exact target instead of a complete board")
    parser.add_argument("--check", action="store_true", help="Only verify upstream isolation")
    parser.add_argument("--list", action="store_true", help="List selected targets")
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
    except (RuntimeError, subprocess.CalledProcessError) as error:
        sys.exit(str(error))
