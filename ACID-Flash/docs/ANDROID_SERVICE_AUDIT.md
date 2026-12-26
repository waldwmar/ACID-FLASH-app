# Android Service Audit: BusyBox and Device Policy

ACID FLASH provides two read-only diagnostics under **Správa zařízení → BusyBox / Správa politik**. (Originally added in 0.47.0, lost during the 0.47.1 source reconstruction, restored after 0.56.0.)

## BusyBox

- Checks `command -v busybox` in the normal ADB shell and, where permitted, through `su`.
- Reads the BusyBox help/version banner and attempts to list applets.
- Does not download, install, replace, or execute an installer.
- A root authorization prompt may be shown by the device's existing root manager.
- If the device returns an unusual executable path, ACID FLASH refuses to invoke it.

If BusyBox is absent, install it only from a source you trust and compatible with the device ABI / Android version. This page is a diagnostic, not an installer.

## Device Owner / Profile Owner

- Reads `dumpsys device_policy` for Device Owner, Profile Owner and policy-controller indicators.
- Uses one explicitly selected ADB serial.
- Does not change management state, remove administrators, or reset the device.

### FRP limitation

Device Owner and Profile Owner are Android Enterprise management roles. Their presence or absence does not prove whether Google Factory Reset Protection is enabled. The report therefore labels FRP as unknown unless the dump contains a relevant textual indicator, and even then it does not claim that FRP is active or inactive. ACID FLASH does not bypass Google account verification or anti-theft controls.

## Validation

Automated tests cover command scoping, missing BusyBox, root-path checks, owner parsing, FRP uncertainty and ADB errors. Physical-device behavior depends on Android/OEM implementation and root-manager policy.
