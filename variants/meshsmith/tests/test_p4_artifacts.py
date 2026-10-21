"""Regression checks for P4 image/revision selection and exported packages."""
import copy
import hashlib
import json
from pathlib import Path
import struct
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import build
from p4_artifacts import (OFFSETS, SCHEMA_VERSION, hardware_info, image_info,
                          merged_bootloader, package_metadata, sha256, verify_metadata)

OLD = "EtherMesh_1W_repeater"
NEW = "EtherMesh_1W_r3_repeater"


def make_image(minimum=301, maximum=399, chip_id=18, payload=b"valid firmware"):
    header = bytearray(24)
    header[0:4] = bytes([0xE9, 1, 2, 0x4F])
    struct.pack_into("<H", header, 12, chip_id)
    struct.pack_into("<HH", header, 15, minimum, maximum)
    header[23] = 1
    data = header + struct.pack("<II", 0x4FF00000, len(payload)) + payload
    checksum = 0xEF
    for value in payload:
        checksum ^= value
    data.extend(b"\0" * ((len(data) | 15) - len(data)))
    data.append(checksum)
    return bytes(data + hashlib.sha256(data).digest())


def fixture(directory, target=NEW):
    es = target == OLD
    minimum, maximum = (1, 199) if es else (301, 399)
    app = make_image(minimum, maximum, payload=b"app")
    boot = make_image(minimum, maximum, payload=b"bootloader")
    parts = b"partition table".ljust(0xC00, b"\xff")
    boot_app = b"initial OTA selection".ljust(0x2000, b"\xff")
    evidence = {
        "target": target,
        "board": "esp32-p4-evboard" if es else "esp32-p4_r3-evboard",
        "chip_variant": "esp32p4_es" if es else "esp32p4",
        "sdk": {"revision_min": minimum, "revision_max": maximum,
                "selects_rev_less_v3": es, "sha256": "0" * 64},
        "bootloader_elf_sha256": "1" * 64,
        "app_offset": 0x10000,
        "merge_flash_mode": "qio", "merge_flash_freq": "80m", "merge_flash_size": "16MB",
        "flash_images": [],
    }
    merged = bytearray(b"\xff" * (0x10000 + len(app)))
    for role, data in (("bootloader", boot), ("partitions", parts), ("boot_app0", boot_app)):
        path = directory / (role + ".bin")
        path.write_bytes(data)
        offset = OFFSETS[role]
        evidence["flash_images"].append({"path": str(path), "offset": offset})
        merged_data = merged_bootloader(data, evidence) if role == "bootloader" else data
        merged[offset:offset + len(merged_data)] = merged_data
    merged[0x10000:] = app
    (directory / "firmware.bin").write_bytes(app)
    (directory / "firmware-merged.bin").write_bytes(merged)
    (directory / "p4-build.json").write_text(json.dumps(evidence), encoding="utf-8")
    return app, bytes(merged)


class ImageValidationTests(unittest.TestCase):
    def test_exact_supported_ranges(self):
        for target, minimum, maximum in ((OLD, 1, 199), (NEW, 301, 399)):
            image = make_image(minimum, maximum)
            hardware, _, _ = hardware_info(target, image, image)
            self.assertEqual((hardware["revision_min"], hardware["revision_max"]), (minimum, maximum))
            self.assertEqual(hardware["app_flash_offset"], 0x10000)

    def test_wrong_chip_broad_headers_and_unsupported_family_fail(self):
        for data in (make_image(chip_id=13), make_image(0, 65535), make_image(399, 301)):
            with self.assertRaises(RuntimeError):
                image_info(data)
        for target, data in ((NEW, make_image(1, 199)), (OLD, make_image()),
                             (NEW, make_image(300, 399))):
            with self.assertRaises(RuntimeError):
                hardware_info(target, data, data)

    def test_mixed_bootloader_rejected(self):
        with self.assertRaisesRegex(RuntimeError, "ranges differ"):
            hardware_info(NEW, make_image(), make_image(1, 199))

    def test_corruption_and_truncation_rejected(self):
        valid = make_image()
        bad_segment = bytearray(valid)
        bad_segment[32] ^= 1
        bad_digest = bytearray(valid)
        bad_digest[-1] ^= 1
        for data in (valid[:10], valid[:-1], bad_segment, bad_digest):
            with self.assertRaises(RuntimeError):
                image_info(data)


class PackageValidationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.directory = Path(self.temp.name)
        self.app, self.merged = fixture(self.directory)
        self.metadata = {"schema_version": SCHEMA_VERSION, **package_metadata(NEW, self.directory)}

    def tearDown(self):
        self.temp.cleanup()

    def test_valid_package_and_documented_qio_patch(self):
        verify_metadata(NEW, self.metadata, self.app, self.merged)
        self.assertEqual(self.merged[0x2002], 0)  # merger's QIO ROM header
        self.assertEqual((self.directory / "bootloader.bin").read_bytes()[2], 2)  # original DIO

    def test_sdk_selection_or_component_mismatch_rejected(self):
        evidence_path = self.directory / "p4-build.json"
        evidence = json.loads(evidence_path.read_text())
        evidence["sdk"]["revision_min"] = 300
        evidence_path.write_text(json.dumps(evidence))
        with self.assertRaisesRegex(RuntimeError, "SDK"):
            package_metadata(NEW, self.directory)
        fixture(self.directory)
        (self.directory / "boot_app0.bin").write_bytes(b"wrong component")
        with self.assertRaisesRegex(RuntimeError, "boot_app0"):
            package_metadata(NEW, self.directory)

    def test_manifest_revision_tamper_rejected(self):
        tampered = copy.deepcopy(self.metadata)
        tampered["hardware"]["revision_min"] = 300
        with self.assertRaisesRegex(RuntimeError, "hardware metadata"):
            verify_metadata(NEW, tampered, self.app, self.merged)

    def test_component_tamper_rejected(self):
        tampered = bytearray(self.merged)
        tampered[0x8000] ^= 1
        with self.assertRaisesRegex(RuntimeError, "partitions"):
            verify_metadata(NEW, self.metadata, self.app, tampered)

    def test_shortened_component_claims_rejected(self):
        for role in ("bootloader", "partitions", "boot_app0"):
            tampered = copy.deepcopy(self.metadata)
            offset = OFFSETS[role]
            tampered["merged_components"][role].update(bytes=1, sha256=sha256(self.merged[offset:offset + 1]))
            with self.assertRaisesRegex(RuntimeError, f"Incomplete {role}"):
                verify_metadata(NEW, tampered, self.app, self.merged)

    def test_check_artifacts_rejects_manifest_metadata_tamper_even_with_valid_file_hashes(self):
        target_directory = self.directory / NEW
        target_directory.mkdir()
        version = "v1.18.0"
        files = []
        for suffix, data in ((".bin", self.app), ("-merged.bin", self.merged)):
            name = f"{NEW}-{version}{suffix}"
            (target_directory / name).write_bytes(data)
            files.append({"name": name, "bytes": len(data), "sha256": sha256(data)})
        manifest = {**self.metadata, "version": version, "target": NEW, "platform": "esp32",
                    "upstream_commit": "upstream", "source_commit": "source",
                    "source_dirty": False, "files": files}
        def write_manifests():
            text = json.dumps(manifest)
            (target_directory / "manifest.json").write_text(text)
            (target_directory / f"{NEW}-{version}-manifest.json").write_text(text)

        write_manifests()
        config = {"version": version, "upstream_commit": "upstream"}
        with patch.object(build, "git", side_effect=lambda *args: "" if args[0] == "status" else "source"):
            build.verify_artifacts(config, [(NEW, "esp32")], self.directory)
            manifest["hardware"]["revision_max"] = 65535
            write_manifests()
            with self.assertRaisesRegex(RuntimeError, "hardware metadata"):
                build.verify_artifacts(config, [(NEW, "esp32")], self.directory)
            (target_directory / f"{NEW}-{version}-manifest.json").write_text("{}")
            with self.assertRaisesRegex(RuntimeError, "named manifest"):
                build.verify_artifacts(config, [(NEW, "esp32")], self.directory)

    def test_check_artifacts_rejects_uncommitted_source_edits(self):
        with patch.object(build, "git", return_value=" M variants/ethermesh_1w/platformio.ini"):
            with self.assertRaisesRegex(RuntimeError, "clean source tree"):
                build.verify_artifacts({}, [], self.directory)


if __name__ == "__main__":
    unittest.main()
