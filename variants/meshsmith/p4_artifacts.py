"""Offline validation of EtherMesh P4 images and silicon-selection metadata."""
import hashlib
import json
from pathlib import Path
import struct


SCHEMA_VERSION = 2
TARGETS = {
    "EtherMesh_1W_companion_radio_ethernet": ("esp32-p4-evboard", "esp32p4_es"),
    "EtherMesh_1W_repeater": ("esp32-p4-evboard", "esp32p4_es"),
    "EtherMesh_1W_r3_companion_radio_ethernet": ("esp32-p4_r3-evboard", "esp32p4"),
    "EtherMesh_1W_r3_repeater": ("esp32-p4_r3-evboard", "esp32p4"),
}
OFFSETS = {"bootloader": 0x2000, "partitions": 0x8000, "boot_app0": 0xE000,
           "application": 0x10000}


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def merged_bootloader(data, evidence):
    """Apply only esptool merge-bin's documented flash-header/digest rewrite."""
    info = image_info(data, "bootloader source")
    result = bytearray(data)
    result[2] = {"qio": 0, "qout": 1, "dio": 2, "dout": 3}[evidence["merge_flash_mode"]]
    size = {"4MB": 2, "8MB": 3, "16MB": 4}[evidence["merge_flash_size"]]
    freq = {"40m": 0, "26m": 1, "20m": 2, "80m": 15}[evidence["merge_flash_freq"]]
    result[3] = (size << 4) | freq
    digest_offset = info["image_bytes"] - 32
    result[digest_offset:digest_offset + 32] = hashlib.sha256(result[:digest_offset]).digest()
    return bytes(result)


def image_info(data, label="image"):
    """Read and validate an ESP32 image, including segment checksum and SHA256."""
    if len(data) < 24 or data[0] != 0xE9 or not 1 <= data[1] <= 16:
        raise RuntimeError(f"{label}: invalid ESP image header")
    chip_id = struct.unpack_from("<H", data, 12)[0]
    minimum, maximum = struct.unpack_from("<HH", data, 15)
    if chip_id != 18:
        raise RuntimeError(f"{label}: chip ID {chip_id} is not ESP32-P4 (18)")
    if data[23] != 1:
        raise RuntimeError(f"{label}: SHA256 image digest required")
    if not 0 < minimum <= maximum < 65535:
        raise RuntimeError(f"{label}: explicit bounded full revision range required")
    cursor = 24
    checksum = 0xEF
    for _ in range(data[1]):
        if cursor + 8 > len(data):
            raise RuntimeError(f"{label}: truncated segment header")
        length = struct.unpack_from("<I", data, cursor + 4)[0]
        cursor += 8
        if cursor + length > len(data):
            raise RuntimeError(f"{label}: truncated image segment")
        for value in data[cursor:cursor + length]:
            checksum ^= value
        cursor += length
    checksum_offset = cursor | 15
    digest_offset = checksum_offset + 1
    if digest_offset + 32 > len(data):
        raise RuntimeError(f"{label}: truncated checksum/digest")
    if data[checksum_offset] != checksum:
        raise RuntimeError(f"{label}: invalid segment checksum")
    if hashlib.sha256(data[:digest_offset]).digest() != data[digest_offset:digest_offset + 32]:
        raise RuntimeError(f"{label}: invalid image SHA256 digest")
    return {"chip_id": chip_id, "revision_min": minimum, "revision_max": maximum,
            "image_bytes": digest_offset + 32, "sha256_valid": True, "checksum_valid": True}


def hardware_info(target, application, bootloader):
    if target not in TARGETS:
        raise RuntimeError(f"Unknown EtherMesh target: {target}")
    board, variant = TARGETS[target]
    app = image_info(application, "application")
    boot = image_info(bootloader, "bootloader")
    bounds = (app["revision_min"], app["revision_max"])
    if bounds != (boot["revision_min"], boot["revision_max"]):
        raise RuntimeError("Application and bootloader revision ranges differ")
    # These ranges are the supported families, not a guess that every >=300 chip
    # is supported. The exact selected SDK bounds are recorded in both images.
    if variant == "esp32p4_es":
        valid = 1 <= bounds[0] <= bounds[1] <= 199
    else:
        valid = 301 <= bounds[0] <= bounds[1] <= 399
    if not valid:
        raise RuntimeError(f"{target}: incompatible {variant} image revision range {bounds}")
    return {"chip": "esp32p4", "chip_variant": variant, "board": board,
            "revision_min": bounds[0], "revision_max": bounds[1],
            "revision_encoding": "major * 100 + minor",
            "merged_flash_offset": 0, "app_flash_offset": OFFSETS["application"]}, app, boot


def package_metadata(target, build_dir):
    """Verify generated components against merged bytes and captured SDK inputs."""
    build_dir = Path(build_dir)
    evidence = json.loads((build_dir / "p4-build.json").read_text(encoding="utf-8"))
    board, variant = TARGETS[target]
    if (evidence.get("target"), evidence.get("board"), evidence.get("chip_variant")) != (target, board, variant):
        raise RuntimeError("P4 build evidence does not match selected target")
    if evidence["app_offset"] != OFFSETS["application"]:
        raise RuntimeError("Unexpected EtherMesh application offset")
    merged = (build_dir / "firmware-merged.bin").read_bytes()
    app = (build_dir / "firmware.bin").read_bytes()
    components = {}
    paths = {Path(item["path"]).name: item for item in evidence["flash_images"]}
    if set(paths) != {"bootloader.bin", "partitions.bin", "boot_app0.bin"}:
        raise RuntimeError("Unexpected or missing EtherMesh flash components")
    for role in ("bootloader", "partitions", "boot_app0"):
        item = paths[role + ".bin"]
        if item["offset"] != OFFSETS[role]:
            raise RuntimeError(f"Unexpected {role} flash offset")
        data = Path(item["path"]).read_bytes()
        if role == "bootloader":
            data = merged_bootloader(data, evidence)
        if not data or merged[item["offset"]:item["offset"] + len(data)] != data:
            raise RuntimeError(f"Merged image does not contain exact {role} build output")
        components[role] = {"offset": item["offset"], "bytes": len(data), "sha256": sha256(data)}
    offset = OFFSETS["application"]
    if merged[offset:offset + len(app)] != app or len(merged) != offset + len(app):
        raise RuntimeError("Merged application does not match application binary")
    components["application"] = {"offset": offset, "bytes": len(app), "sha256": sha256(app)}
    boot = merged[OFFSETS["bootloader"]:OFFSETS["partitions"]]
    hardware, app_header, boot_header = hardware_info(target, app, boot)
    sdk = evidence["sdk"]
    if (sdk["revision_min"], sdk["revision_max"]) != (hardware["revision_min"], hardware["revision_max"]):
        raise RuntimeError("Image revision bounds do not match selected SDK")
    if bool(sdk["selects_rev_less_v3"]) != (variant == "esp32p4_es"):
        raise RuntimeError("Selected SDK has the wrong P4 silicon implementation")
    result = {"hardware": hardware, "images": {"application": app_header, "bootloader": boot_header},
              "merged_components": components,
              "build_inputs": {"sdkconfig_sha256": sdk["sha256"],
                               "bootloader_elf_sha256": evidence["bootloader_elf_sha256"]}}
    verify_metadata(target, {"schema_version": SCHEMA_VERSION, **result}, app, merged)
    return result


def verify_metadata(target, manifest, application, merged):
    """Recheck an exported package without needing the original SDK/build cache."""
    if manifest.get("schema_version") != SCHEMA_VERSION:
        raise RuntimeError("EtherMesh manifest schema version is missing or unsupported")
    hardware, app_header, boot_header = hardware_info(
        target, application, merged[OFFSETS["bootloader"]:OFFSETS["partitions"]])
    if manifest.get("hardware") != hardware:
        raise RuntimeError("EtherMesh hardware metadata does not match image revision constraints")
    if manifest.get("images") != {"application": app_header, "bootloader": boot_header}:
        raise RuntimeError("EtherMesh image metadata does not match image headers")
    components = manifest.get("merged_components", {})
    if set(components) != set(OFFSETS):
        raise RuntimeError("EtherMesh merged component metadata is incomplete")
    for role, offset in OFFSETS.items():
        component = components[role]
        length = component.get("bytes", 0)
        required = {"bootloader": boot_header["image_bytes"], "partitions": 0xC00,
                    "boot_app0": 0x2000, "application": len(application)}[role]
        if length != required:
            raise RuntimeError(f"Incomplete {role} component length")
        end = offset + length
        limit = {"bootloader": 0x8000, "partitions": 0x9000,
                 "boot_app0": 0x10000, "application": len(merged)}[role]
        if component.get("offset") != offset or not isinstance(length, int) or length <= 0 or end > limit:
            raise RuntimeError(f"Invalid {role} component range")
        if sha256(merged[offset:end]) != component.get("sha256"):
            raise RuntimeError(f"Merged {role} component checksum mismatch")
    app_component = components["application"]
    if (app_component["bytes"] != len(application)
            or merged[OFFSETS["application"]:] != application
            or app_component["sha256"] != sha256(application)):
        raise RuntimeError("Merged application does not match application binary")
