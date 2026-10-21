"""Keep EtherMesh P4 images bounded to the SDK's actual silicon revisions.

The pinned Arduino builder passes no revision flags to elf2image. Re-run that
same conversion with the SDK's bounds for both images, preserving its flash
settings and ELF input. No device is accessed. Record resolved build inputs for
the release packager instead of inferring SDK selection from an environment name.
"""
import hashlib
import json
from pathlib import Path
import re
import struct
import subprocess

Import("env")


board = env.BoardConfig()
variant = board.get("build.chip_variant", "")
if board.get("build.mcu") != "esp32p4" or variant not in ("esp32p4", "esp32p4_es"):
    raise RuntimeError("EtherMesh revision capture requires an explicit P4 chip_variant")

platform = env.PioPlatform()
sdk_root = Path(platform.get_package_dir("framework-arduinoespressif32-libs"))
memory = board.get("build.arduino.memory_type", board.get("build.flash_mode", "dio") + "_qspi")
sdk_path = sdk_root / variant / memory / "include" / "sdkconfig.h"
include_paths = {Path(env.subst(str(p))).resolve() for p in env.get("CPPPATH", [])}
if sdk_path.parent.resolve() not in include_paths:
    raise RuntimeError("Selected P4 SDK configuration is absent from compiler include paths")
sdk_bytes = sdk_path.read_bytes()
defines = dict(re.findall(r"^#define\s+(\w+)\s+(\d+)\s*$", sdk_bytes.decode(), re.MULTILINE))
cpu_frequency_hz = int(env.subst("$BOARD_F_CPU").strip().rstrip("uUlL"), 0)
sdk_cpu_frequency_hz = int(defines["CONFIG_ESP_DEFAULT_CPU_FREQ_MHZ"]) * 1000000
if cpu_frequency_hz != sdk_cpu_frequency_hz:
    raise RuntimeError(
        f"{env['PIOENV']}: CPU frequency {cpu_frequency_hz} Hz does not match "
        f"selected {variant} SDK requirement {sdk_cpu_frequency_hz} Hz")
minimum = int(defines["CONFIG_ESP32P4_REV_MIN_FULL"])
maximum = int(defines["CONFIG_ESP32P4_REV_MAX_FULL"])
is_es = defines.get("CONFIG_ESP32P4_SELECTS_REV_LESS_V3") == "1"
if is_es != (variant == "esp32p4_es") or not (
        (is_es and 1 <= minimum <= maximum <= 199)
        or (not is_es and 301 <= minimum <= maximum <= 399)):
    raise RuntimeError("Selected P4 SDK has incompatible silicon revision settings")

build_dir = Path(env.subst("$BUILD_DIR"))
boot_elf = sdk_root / variant / "bin" / env.subst(
    "bootloader_${__get_board_boot_mode(__env__)}_${__get_board_f_boot(__env__)}.elf")
flash_images = [{"offset": int(str(offset), 0), "path": env.subst(str(path))}
                for offset, path in env.get("FLASH_EXTRA_IMAGES", [])]
evidence = {
    "target": env["PIOENV"], "board": env.subst("$BOARD"), "chip_variant": variant,
    "cpu_frequency_hz": cpu_frequency_hz,
    "sdk": {"path": str(sdk_path), "sha256": hashlib.sha256(sdk_bytes).hexdigest(),
            "revision_min": minimum, "revision_max": maximum, "selects_rev_less_v3": is_es,
            "cpu_frequency_hz": sdk_cpu_frequency_hz},
    "bootloader_elf": str(boot_elf),
    "bootloader_elf_sha256": hashlib.sha256(boot_elf.read_bytes()).hexdigest(),
    "flash_images": flash_images,
    "merge_flash_mode": board.get("build.flash_mode", "dio"),
    "merge_flash_freq": env.subst("${__get_board_f_flash(__env__)}"),
    "merge_flash_size": board.get("upload.flash_size", "4MB"),
}


def constrain_image(source, target, env):
    source_path = Path(source[0].get_abspath())
    output_path = Path(target[0].get_abspath())
    if output_path.name == "bootloader.bin" and source_path.resolve() != boot_elf.resolve():
        raise RuntimeError("Bootloader ELF does not belong to selected P4 SDK")
    # These are the pinned platform's original elf2image arguments, with only the
    # two revision bounds added. App and bootloader use the same flash encoding.
    command = [env.subst("$PYTHONEXE"), env.subst("$OBJCOPY"), "--chip", "esp32p4",
               "elf2image", "--flash-mode", env.subst("${__get_board_flash_mode(__env__)}"),
               "--flash-freq", env.subst("${__get_board_f_image(__env__)}"),
               "--flash-size", board.get("upload.flash_size", "4MB"),
               "--min-rev-full", str(minimum), "--max-rev-full", str(maximum)]
    if output_path.name != "bootloader.bin":
        # Arduino adds this to the application builder after creating it.
        command += ["--elf-sha256-offset", "0xb0"]
    command += ["-o", str(output_path), str(source_path)]
    subprocess.run(command, check=True)
    if output_path.name == "bootloader.bin":
        return
    # Bootloader conversion runs before the platform's size action finalizes
    # ESP32_APP_OFFSET. Use the actual generated partition table after the app
    # links, independently checking the first application partition's offset.
    partition_data = (build_dir / "partitions.bin").read_bytes()
    application_offsets = []
    for position in range(0, len(partition_data) - 31, 32):
        magic, part_type, _subtype, offset = struct.unpack_from("<HBBI", partition_data, position)
        if magic == 0x50AA and part_type == 0:
            application_offsets.append(offset)
    if not application_offsets:
        raise RuntimeError("Generated partition table has no application partition")
    evidence["app_offset"] = min(application_offsets)
    build_dir.mkdir(parents=True, exist_ok=True)
    (build_dir / "p4-build.json").write_text(json.dumps(evidence, indent=2) + "\n", encoding="utf-8")


for filename in ("bootloader.bin", "${PROGNAME}.bin"):
    node = env.subst("$BUILD_DIR/" + filename)
    env.AddPostAction(node, constrain_image)
    # Changing either the SDK or this script must regenerate even cached images.
    env.Depends(node, str(sdk_path))
    env.Depends(node, env.subst("$PROJECT_DIR/variants/meshsmith/capture_p4_build.py"))
