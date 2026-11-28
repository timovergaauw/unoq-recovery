# Arduino UNO Q Recovery

## v0.3.0-beta — Graphical Recovery edition

Linux graphical and command-line recovery utility for
Arduino UNO Q with 4 GB RAM and 32 GB eMMC.

This edition preserves the existing raw eMMC backup and
restore engines while acquiring the required original
Firehose programmer locally on the user's computer.

## Firmware distribution policy

No original Arduino firmware archive or proprietary
Firehose programmer is included.

The application downloads a pinned official Arduino image,
verifies its SHA-256 checksum and extracts the required
programmer, licence and manifest locally.

The original licence is presented for user acceptance.
Acceptance is recorded locally and is not automatic.

Type ACCEPT to authorize use of the locally extracted
programmer, or DECLINE to explicitly refuse acceptance.

Explicit refusal removes the active extracted firmware
cache while retaining the verified official archive.
Previously preserved incomplete caches and user-supplied
archives are not automatically deleted.

Missing terminal access, invalid responses and invalid
acceptance records prevent programmer authorization.
They do not automatically delete cached materials.

All retained original materials remain subject to their
applicable original licence terms.

Firmware version: 20261109-806

Local firmware storage:
~/.local/share/unoq-recovery/

## Ubuntu dependencies

Install the required system packages:

sudo apt install build-essential meson ninja-build \
    pkg-config git python3 zstd libusb-1.0-0-dev \
    libxml2-dev libzip-dev libudev-dev nbdkit \
    nbdkit-plugin-dev libnbd-bin

Optional development packages:
help2man libcmocka-dev

## Graphical interface

The Python Tkinter interface provides access to the existing
recovery engines without replacing their safety mechanisms.

Install the additional desktop packages:

    sudo apt install python3-tk gnome-terminal util-linux xdg-utils

Launch the graphical application as a normal user:

    python3 -B unoq_gui.py

To install the application menu launcher and icon:

    python3 -B install-desktop.py

Open UNO Q Recovery from the desktop application menu.

The launcher is installed for the current user only.
Run the desktop installer again if the application directory
is moved.

### Graphical controls

The interface provides five tabs:

- Device and setup: EDL detection, USB monitoring, serial
  configuration, permission checks and dependency installation.
- Firmware: official firmware acquisition, local archive
  selection, cache information and licence information.
- Backup: backup preflight, raw backup, backup inventory
  and device verification.
- Restore: automatic backup image discovery, image selection,
  SHA-256 validation, dry runs, live preflight, verification
  and destructive restore.
- Help and information: existing command-line help.

Backup images are collected from the application's
edl-backups directory.

Only supported image filenames, exact-size regular image
files and corresponding SHA-256 manifests are listed.

A listed image is not automatically checksum-verified.
Use Validate selected image to verify its contents locally.

Restore requires explicit confirmation and retains the
existing command-line engine's destructive-operation checks.

Interactive operations use a separate terminal.
The operation console displays captured output, completion
status and elapsed operation time.

Progress indication is indeterminate and does not represent
a measured percentage of transferred data.

Console logs can be saved locally. They may contain device
identifiers, filenames and echoed terminal input.
Review logs before sharing them.

USB monitoring uses a separate terminal.

## Build dependencies

Run as a normal user:

    bash install-dependencies.sh

The installer builds the preserved QDL revision and
the modified no-reset, serial-targeted NBD plugin.

Running the installer again validates and reuses a
complete current installation.

Incomplete, outdated or unverified dependency trees
are preserved in private .dependency-preserved-*
directories before rebuilding.

The installer verifies complete application of the
no-reset safety patch before compilation, including when
running inside a Git repository.

An installation fingerprint is published only after
successful compilation and binary validation.

Existing locally built dependencies can be verified
and registered without recompilation:

    bash install-dependencies.sh --verify-existing

This checks the installed source patch and binary behaviour.
It does not independently establish binary build provenance.

The installer shares the backup/restore operation lock.
Do not run external QDL tools during installation.

Preserved dependency directories consume disk space.
They may be removed manually after confirming that
the replacement installation works.

QDL revision:
c72e7d152acd605de19b64ad4a605ae5b58a7cda

The QDL licence is included under dependencies/.

## Firmware acquisition

Automatic official download and local extraction:

    python3 -B unoq_acquire.py

Alternatively, supply an existing verified official archive:

    python3 -B unoq_acquire.py --archive /path/to/archive.tar.zst

An existing valid cache takes precedence.

## Device configuration

Device-specific configuration is not distributed.

Connect exactly one known Arduino UNO Q in EDL mode.

Inspect the detected USB candidates:

    python3 -B unoq_edl.py

Create the private device configuration:

    python3 -B unoq_edl.py --configure

Confirm the displayed serial only if the connected device
is your original Arduino UNO Q.

The generic Qualcomm EDL USB identifier does not authenticate
the board model.

An existing valid configuration is preserved.
The configuration must be owned by the current user and
must not grant group or other users access.

Check the configured serial:

    python3 -B unoq_edl.py --serial

Check installation readiness:

    python3 -B unoq_edl.py --check-dependencies
    bash unoq_backup.sh --status

These checks do not download firmware or communicate
with the Arduino.

Backup and restore hardware operations require a verified
dependency installation. Run install-dependencies.sh if
the installation fingerprint is missing or invalid.

## USB permission setup

Check access to detected EDL USB device nodes:

    python3 -B unoq_edl.py --usb-permissions

If access is denied, review the generated upstream QDL
udev rules:

    cat vendor/qdl/build/70-qdl.rules

On a supported Ubuntu desktop, install these rules if
appropriate for your system:

    sudo install -m 0644 vendor/qdl/build/70-qdl.rules /etc/udev/rules.d/70-qdl.rules
    sudo udevadm control --reload-rules

Reconnect the device in EDL mode and repeat the USB
permission check.

The upstream rules cover Qualcomm EDL/crashdump devices,
not exclusively Arduino UNO Q. Desktop uaccess permissions
may depend on an active local login session.

Do not run backup, restore or firmware acquisition as root.
Do not use unrestricted USB device permissions.

The restore helper must use its own installation directory.
External RECOVERY_DIR overrides are not supported.

## Scope and safety

The application supports only Arduino UNO Q with
4 GB RAM and 32 GB eMMC.

The supported eMMC user-area geometry is exactly
31268536320 bytes.

This is a raw eMMC user-area backup, not a complete backup
of every hardware storage region.

It excludes separate eMMC hardware boot areas, RPMB,
hardware fuses and STM32 firmware.

Do not use on other Qualcomm devices or unsupported
storage geometries.

Restore overwrites the target eMMC user area.
Use only verified backups from the original device.

Backups and device configuration must remain private.

## Validation status

Existing backup functionality has previously been tested
against actual eMMC data and an older backup.

The restore mechanism has undergone prior verification,
but the final physical restore has not been performed.

The local acquisition modules and dependency installer
have passed their initial integration and build checks.

Fresh automatic network acquisition testing passed
during the Local Firmware Acquisition implementation.

This is a beta source distribution, not a certified
production release.

## Local Firmware Acquisition validation

Completed on 2026-11-26.

All eight Local Firmware Acquisition implementation stages passed.

Verified functionality:

- Automatic download from the official Arduino server.
- Official archive size and SHA-256 verification.
- Selective local extraction of the original Firehose programmer.
- Byte-for-byte comparison against the previously used programmer.
- Presentation of the original Qualcomm licence.
- Explicit local licence acceptance.
- Private local firmware cache and subsequent reuse.
- Rejection of a corrupted programmer.
- Rejection of an invalid licence acceptance record.
- Integration with the existing backup and restore scripts.
- Local compilation of QDL and the modified no-reset plugin.
- Clean source distribution without proprietary firmware.

## Beta stabilization

Completed on 2026-11-28.

The following stabilization corrections are included:

- Explicit restore image selection and checksum validation.
- Shared exclusive backup, restore and installation locking.
- Serial-targeted read-only eMMC capacity queries.
- Supported storage geometry enforcement.
- Atomic firmware cache publication and incomplete cache recovery.
- Explicit licence refusal handling.
- Recoverable dependency installation.
- Dependency fingerprint validation before binary execution.
- Guided private device configuration.
- Installation readiness enforcement before firmware acquisition.
- Passive USB permission diagnostics.

## Graphical interface validation

The graphical interface has undergone implementation,
offline safety and integration testing.

Verified functionality includes:

- Desktop application launcher and icon.
- Passive EDL detection and guided serial configuration.
- Serial extraction from supported USB product descriptors.
- Automatic display of the configured device serial.
- Discovery of an existing full-size backup image.
- Local image checksum validation logic.
- Restore command routing and confirmation safeguards.
- Firmware cache and licence information.
- Operation locking and duplicate-operation prevention.
- Live terminal output capture and private log saving.
- Dependency installation through the graphical interface.
- Corrected dependency patch application inside Git repositories.
- Mandatory serial protection in the rebuilt NBD plugin.
- Existing dependency verification without recompilation.
- Visual inspection of the setup and restore interfaces.

No additional physical backup or destructive restore was
performed during graphical interface development.

## Quick start

After installing the Ubuntu system dependencies:

    bash install-dependencies.sh
    python3 -B unoq_edl.py --configure
    bash unoq_backup.sh --status

Display available commands:

    bash unoq_backup.sh --help
    bash unoq_restore.sh --help

Run a read-only backup preflight:

    bash unoq_backup.sh --preflight

Create a raw eMMC user-area backup:

    bash unoq_backup.sh --backup

List available restore images:

    bash unoq_restore.sh --list-backups

Restore requires explicit image selection.
Review the restore help and safety warnings before use.

## Known limitations

- Only the measured 32 GB eMMC geometry of 31268536320 bytes
  is currently enabled.
- The 16 GB eMMC model is unsupported.
- The revised serial-targeted capacity query has passed offline
  validation but has not undergone live hardware validation.
- The existing backup engine was previously validated against
  actual eMMC data and an older backup.
- Restore logic and safety checks were previously tested.
  A final physical destructive restore has not been performed.
- USB permission diagnostics have been tested with simulated access.
  Passive EDL detection and serial configuration have also been
  exercised with an actual connected device.
- The graphical interface requires a compatible Linux desktop,
  Tkinter and GNOME Terminal.
- The graphical console does not provide a cancellation control
  for active recovery operations.
- Captured terminal output may contain terminal control sequences.
- The configured serial display is not proof of live device identity.
- SHA-256 manifests verify integrity, not backup authenticity.
- Optional upstream C unit tests require cmocka.
- Verified archives and preserved incomplete caches may remain
  after licence refusal.
- Dependency fingerprints detect local installation changes but
  do not authenticate against a malicious local user.
- Operation locking applies within one installation and does
  not control external QDL tools.
- Interrupted downloads restart rather than resume.
- Other Qualcomm devices are unsupported.

The tool backs up the accessible eMMC user area, not the
separate STM32 microcontroller, RPMB, hardware boot areas
or hardware fuses.

## Licensing

The original application source is licensed under the MIT
License. See LICENSE.

QDL and its modified source remain subject to the original
BSD-3-Clause licence in dependencies/QDL-LICENSE.

Original Arduino and Qualcomm firmware materials are not
distributed with this repository and are not covered by
the application's MIT licence.

Required original firmware is acquired locally from the
official Arduino download server and remains subject to
its applicable original licence terms.

## Independence

This is an independent recovery utility.

It is not an official Arduino or Qualcomm product and
does not claim endorsement by either company.

## v0.3.1-beta - Live operation progress

### New functionality

- Graphical progress indicators.
- Live operation phase and elapsed time.
- Backup and readback verification progress.
- Completed data volume and chunk counts.
- Average transfer speed and estimated phase ETA.
- Native QDL USB transfer progress during restoration.
- Separate write acknowledgement and verification phases.
- Consistent success and failure reporting.

### Dependency upgrade

Existing installations must run:

    bash install-dependencies.sh
    python3 -B unoq_edl.py --check-dependencies

The installer applies the native transfer reporting patch
to standalone QDL while retaining the separate no-reset
plugin safety patch.

Previous dependency installations are preserved.
Verified installations are reused without rebuilding.

### Progress interpretation

Percentages refer to the current operation phase.
Native write progress measures completed USB transfers,
not confirmed durable eMMC writes.

Successful restoration still requires final Firehose
acknowledgement and complete readback verification.

Transfer speeds and remaining times are estimates.

### Validation status

GUI progress, native reporting code and dependency
installation have been tested offline.

Fresh installation, dependency upgrade and automatic
reuse have been verified.

The original backup and restore engines remain unchanged
from v0.3.0-beta.

Native transfer reporting has not yet been validated
during a physical Arduino restore.

This remains a beta release for Arduino UNO Q
4 GB RAM / 32 GB eMMC.

## v0.3.2-beta - GUI usability improvements

- Actual byte-based SHA-256 validation progress.
- Processed data volume, average speed and phase ETA.
- Descriptive operation names.
- Final elapsed time retained after completion.
- Expandable operation console.
- Improved subprocess output handling.

Local validation of the full 31,268,536,320-byte
backup image completed successfully in 26 seconds
on the development computer.

Existing recovery engines and dependencies are unchanged.
No dependency rebuild is required when upgrading from
v0.3.1-beta with verified dependencies.

Native restore transfer reporting remains physically
untested. The release retains its beta designation.

## v1.0.0 - Stable release

Released November 28, 2026.

This stable release promotes the physically validated
v0.3.2-beta application without functional changes
to the recovery engines or bundled dependencies.

### Supported hardware

Arduino UNO Q with 4 GB RAM and 32 GB eMMC.

Supported eMMC user area:
- 31,268,536,320 bytes
- 61,071,360 sectors of 512 bytes

### Validated functionality

- Full raw eMMC user-area backup.
- Full physical restoration.
- Complete readback comparison.
- SHA-256 image validation.
- Automatic official firmware acquisition.
- Local dependency installation.
- Device identity and capacity checks.
- Protected independent restore source snapshot.
- Graphical operation progress, speed and ETA.
- Native physical write transfer reporting.
- Expandable operation console.

### Final physical acceptance results

- Total restoration duration: 37 minutes 47 seconds.
- Physical write duration: 10 minutes 30 seconds.
- Average physical write speed: 47.3 MiB/s.
- All 61,071,360 sectors transferred.
- All 466 readback chunks passed.
- Final restoration success confirmed.
- Normal boot and application access confirmed by tester.

### Scope and limitations

Only the specified Arduino UNO Q configuration has
been physically validated.

Restoration covers the eMMC user area, not boot0,
boot1, RPMB, OTP, fuses, external storage or separate
microcontroller firmware.

Transfer progress measures completed USB transfers.
Successful restoration requires final write
acknowledgement and complete readback verification.

Local checksum validation has determinate progress.
Some internal restore preparation phases remain
indeterminate.

The final GUI operation label may retain its initial
preparation wording. The image status may continue
to show an unverified manifest after the restore
engine has independently verified the image.

These display limitations do not change the
recovery engine's verification requirements.

Optional upstream cmocka tests were not executed
because cmocka was unavailable on the test system.

No proprietary firmware, personal backup images,
device configuration or private logs are distributed.
