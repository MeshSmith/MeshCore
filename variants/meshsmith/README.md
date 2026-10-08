# MeshSmith firmware

One branch per official MeshCore release line, with all three boards together:

| Branch | Upstream release | Boards |
| --- | --- | --- |
| `codex/meshsmith-v1.15` | v1.15.0 | Photon C6, Photon nRF52, EtherMesh 1W |
| `codex/meshsmith-v1.16` | v1.16.0 | Photon C6, Photon nRF52, EtherMesh 1W |
| `codex/meshsmith-v1.17` | v1.17.1 | Photon C6, Photon nRF52, EtherMesh 1W |

Use **1.17** for current testing. The other lines retain the same board layout for
older-release comparisons. `release.json` pins the exact upstream commit for the
checked-out branch. PowerSaving fork changes are excluded. Old branches remain
available as historical references until the new firmware has passed device tests.

The Photon implementation comes from the July `photons` branch (`290fe095`), and
EtherMesh from `EtherMesh` (`4fe6f466`). These replace the older, differently named
Photon targets; their legacy E22 power settings, GPS baud overrides and shared-core
patches are not silently merged into the newer Photon definitions. Photon defaults
remain 18 dBm and 115200 GPS baud; EtherMesh retains its existing USA preset
(910.525 MHz, BW 62.5, SF7, CR5). Photon retains upstream radio defaults. Configure
both devices to the same local preset before interoperability tests.

## Build all three boards

Install Python 3.10+ and PlatformIO Core 6.1.19. From the repository root:

```text
python variants/meshsmith/build.py
```

This builds **ten targets**: BLE companion, repeater and KISS modem for each Photon;
external BLE/Wi-Fi antenna companion and repeater for Photon C6; Ethernet companion
and repeater for EtherMesh. It continues after a failed target and reports failure
if any target fails. It never flashes a device or publishes a release.

```text
python variants/meshsmith/build.py --board photon-c6
python variants/meshsmith/build.py --board photon-nrf52
python variants/meshsmith/build.py --board ethermesh
python variants/meshsmith/build.py --list
python variants/meshsmith/build.py --check
python variants/meshsmith/build.py --check-artifacts
python variants/meshsmith/build.py --zip
```

Use `--target <exact environment name>` to rebuild one target, or `--jobs 4` to
limit simultaneous compiler jobs. Files are under `out/meshsmith/<version>/<target>/`.
The build tool keeps C6 and P4 SDK packages in separate caches under
`~/.platformio/meshsmith-packages/` to avoid incompatible SDK replacement.
Each target includes SHA-256 checksums and a manifest identifying the upstream
release, source commit, dirty state, build date and files. Firmware version strings
contain the official version without an appended commit hash; the manifest retains
source traceability. A manifest is written only after every required output exists.
`--check-artifacts` checks the files, hashes and clean source commit without
rebuilding. `--zip` performs the same checks and bundles the existing files for
testing or a later release. Both can be limited with `--board`.

| Board | Fresh install | Update |
| --- | --- | --- |
| Photon C6 | `*-merged.bin`, flash at address 0 | application `.bin` with the appropriate serial uploader, or on-demand Wi-Fi OTA for repeaters |
| Photon nRF52 | `.uf2` via the board's UF2 bootloader | `.uf2` or Nordic DFU `.zip` |
| EtherMesh 1W | `*-merged.bin`, flash at address 0 | application `.bin` through the repeater's Ethernet OTA page |

The C6 `extant` builds select the XIAO **2.4 GHz antenna** for Bluetooth/Wi-Fi;
they do not select the LoRa antenna. Attach the external 2.4 GHz antenna when using
those builds. The nRF52 UF2 files assume a compatible existing bootloader/SoftDevice.

## Test before release

Build success is not hardware verification. Record the manifest's source commit
and checksums for the files tested, then check each board:

- Boot and reboot, verify the reported version and board name.
- Photon: BLE pairing, reconnect, messages, GPS fix/location, battery voltage and
  charge-rate telemetry, attached I2C sensors, and internal/external C6 BLE antenna.
- Photon nRF52: battery operation, charging, low-voltage shutdown/wakeup and DFU.
- EtherMesh companion: DHCP address, TCP port 5000, MeshCore client connection,
  messages, cable disconnect/reconnect and replacement of a connected client.
- EtherMesh repeater: LoRa traffic, admin access, start OTA with the normal `start ota`
  command, browse the returned Ethernet URL, upload the application `.bin`, reboot
  and verify the version. OTA starts on request, not automatically at boot.
- Photon C6 repeater: run `start ota`, join `MeshCore-OTA`, open the returned
  `/update` URL, and upload the application `.bin` (never the merged image).
  Confirm HTTP success, automatic reboot, version, and preserved settings.
  Wi-Fi OTA runs only after the command and stops at reboot. The standard C6
  uses its onboard 2.4 GHz antenna; extant requires an attached external antenna.
  Repeater builds pin Arduino 3.3.8 / IDF 5.5.4 for bounded I2C bus recovery;
  companion and KISS builds retain the upstream SDK.
- All repeaters: advertisements, forwarding, stored settings and power cycle.
- KISS modems: host connection and transmit/receive framing.

Select the correct regional radio settings and verify the board's actual RF output
before release, especially when comparing older E22-amplified Photon firmware.

## GitHub builds and releases

`Build MeshSmith test firmware` builds all three boards on pushes to these version
branches or a manual run, using GitHub-hosted Linux runners. Download all three
artifacts from the same successful run. A failed board fails the run. The workflow
has read-only repository permissions and does not create tags or releases.

After device verification, create a draft release from the **same source commit and
the exact tested files**. Use a distinct tag such as `meshsmith-v1.17.1-r1`, attach
the binaries and manifests/checksums (or zip each target directory), and document
the boards/roles verified. Publish the draft when ready. Do not rebuild between
verification and publication. Test packages whose manifest says `source_dirty: true`
must be rebuilt from a committed tree and reverified before release.

## Keeping upstream clean

Shared source, examples, root build scripts, root PlatformIO settings and other
boards are byte-for-byte upstream. The only addition outside the four MeshSmith
variant/tool directories is `.github/workflows/build-meshsmith.yml`.
`build.py --check` enforces this against the pinned release, including uncommitted
and untracked files. The original Photon workflow/build-script edits are not
required; their version-naming behavior is handled by the variant build tool.

EtherMesh uses a board override for Ethernet OTA and a small companion entry-point
adapter that includes upstream `main.cpp` unchanged. On 1.17 it registers an
Ethernet transport with `MultiSerialInterface`; on 1.15/1.16 it selects that transport
through `MyMesh::startInterface`. No shared Ethernet or Wi-Fi implementation is patched.

For a new release, start from its official tag, copy only these variant directories
and the new workflow, update `release.json`, run the isolation check and all builds,
then repeat device testing. Do not merge the historical whole-tree Photon/EtherMesh
branches back into the release line.
