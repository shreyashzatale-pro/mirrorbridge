# MirrorBridge — direct Mac / Android screen bridge

Recovered original source snapshot and versioned installers for bidirectional screen viewing and permitted pointer/keyboard control. Direct networking uses compatible IPv6 or local network routes; USB is useful for setup. No guaranteed carrier reachability or unattended access.

- `v4.1/`: readable source extracted and checksum-verified from the 4.1 updater.
- `app/` and `mirrorbridge_mac.py`: earlier recovered project snapshot.
- `updates/`: original update scripts, including subsequent two-finger gesture and Mac keyboard fixes. These are **in-place upgrades** for the matching installed project and are not a standalone fresh installation.

Run `python3 updates/mirrorbridge_final_v41.py --check` to validate embedded payloads without installing. For deployment, consult the source and the updater's expected directory layout. Android SDK/Gradle, Python with Tk, and the appropriate macOS and Android permissions are required. Build infrastructure from the original machine may need recreating; the source snapshot alone is not a complete turnkey package.

Use only personally owned or explicitly authorized devices. Pairing credentials and certificates are generated locally and should remain private. Screen capture and Accessibility are explicit permission-based operations. Prior device experiments encountered connectivity, capture and gesture issues; no claim of fully working cross-network deployment.

Original source: All Rights Reserved. Third-party dependencies, including ZXing and AndroidX, retain their own licenses.
