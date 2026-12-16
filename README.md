# HiveOS Local GPU Manager (HiveOS-Local)

[![GitHub Stars](https://img.shields.io/github/stars/y3tiCrypto/hiveos-local?style=flat-square&logo=github&color=yellow)](https://github.com/y3tiCrypto/hiveos-local/stargazers)
[![GitHub Release](https://img.shields.io/github/v/release/y3tiCrypto/hiveos-local?style=flat-square&color=blue)](https://github.com/y3tiCrypto/hiveos-local/releases)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg?style=flat-square)](./LICENSE)
[![Python 3.8+](https://img.shields.io/badge/Python-3.8%2B-3776AB?style=flat-square&logo=python&logoColor=white)](./requirements.txt)
[![Offline Ready](https://img.shields.io/badge/UI-100%25%20Offline--Ready-10b981?style=flat-square)](#production-grade-capabilities)

A lightweight, local, browser-based emergency diagnostics and GPU overclocking manager designed to run side-by-side on rigs powered by **HiveOS** (https://hiveon.com).

When Hiveon's remote API or central cloud servers experience outages, communication between your mining rig and the main HiveOS dashboard breaks, rendering remote management impossible. **HiveOS-Local** bypasses the cloud entirely, hosting a production-grade, secure, and user-friendly control interface directly from the mining rig's local IP address on port **`1337`**.

---

## Production-Grade Capabilities

This application is hardened for live environments with the following layers:

1. 🔒 **Hardened PIN-Protected Authentication**: To prevent unauthorized users on your local network (LAN) from accessing the dashboard and tampering with clock limits or GPU voltages, the API and web UI are secured with a cryptographically generated (`secrets`) 6-digit access PIN saved securely in `/hive-config/dashboard.key` (`0600`, never logged in plaintext), backed by `HttpOnly`/`SameSite=Lax` session cookies, constant-time token comparisons, and Anti-CSRF validation.
2. 🛡️ **Zero-Shell Execution & Strict Input Sanitization**: All system commands execute via argument lists (`shell=False`) and all overclock parameters are strictly integer-validated and bounds-checked to block command injection attacks.
3. 📡 **100% Offline-Ready Web UI**: Bootstrap 5 and Bootstrap Icons are bundled locally under `static/vendor/` with zero external CDN dependencies — so the local dashboard renders reliably even during a total WAN internet outage.
4. 🧵 **Thread-Safe File Syncing**: File writes are synchronized using Python's `threading.Lock()` to prevent file corruption during concurrent operations.
5. ⚙️ **Production WSGI Backend**: Runs on a multithreaded **Waitress WSGI** production server (handling up to 4 concurrent worker threads) instead of the single-threaded Flask development server.
6. 🔄 **Fail-safe Rollback**: Backup copies of `nvidia-oc.conf.bak`, `amd-oc.conf.bak`, and `hiveos-local-oc.json.bak` are created before any parameter updates are saved. Rigs can be instantly rolled back to their last-known stable configuration using the "Revert Settings" button.
7. 📝 **Structured Server Logging**: Critical operations, updates, and authorization failures are written with timestamped severity tags directly to `/var/log/hiveos-local.log` (never writing access PINs).
8. 🌐 **Fleet Manager Integration**: A centralized, PIN-authenticated Dockerized manager is included under the `fleet-manager/` subdirectory to aggregate statistics, monitor temperatures, check live speeds, view logs, and remotely tune GPU overclocks across all your local mining rig nodes.

---

## Quick Start Installation

Execute these commands inside your HiveOS shell (via SSH, Shellinabox, or local terminal) to install the service:

```bash
# 1. Clone the repository to your local rig
git clone https://github.com/y3tiCrypto/hiveos-local.git

# 2. Navigate to the directory
cd hiveos-local

# 3. Give execution permissions to the installer
chmod +x install.sh

# 4. Run the installer as root
sudo ./install.sh

# 5. Upgrading / Updating
# If you need to pull the latest updates from GitHub and reinstall:
sudo ./install.sh --upgrade

# 6. Uninstallation
# If you want to stop, disable, and clean up the dashboard service:
sudo ./install.sh --uninstall
```

During installation, the script will read dependencies from [requirements.txt](./requirements.txt) to check and install the Flask and Waitress packages, register a systemd daemon (`hiveos-local.service`), and start the server on port `1337`.

If you prefer to install packages manually or verify dependencies outside of the shell script, you can run:
```bash
pip3 install -r requirements.txt
```

Once complete, the installer will display the rig's active IP address and the **Access Authorization PIN**. Open any web browser on your local network and navigate to:
```
http://<rig-local-ip>:1337
```
Log in using the displayed 6-digit PIN.

---

## Beginner's Overclocking Guide

Overclocking optimizes the graphics card's hashrate (speed) and reduces power draw (heat). Use the following guidelines to configure settings inside the dashboard:

### NVIDIA GPU Overclocking (RTX 30 / 40 / 50-Series Ready)

1. **Separate Locked Core Clock & Core Clock Offset (True Linux Undervolting)**:
   - Unlike HiveOS's single core clock field (which caps offsets at `+499 MHz` and prevents combining a lock + offset), **HiveOS-Local** exposes **Locked Core Clock** (`0` or `500–3600 MHz`) and **Core Clock Offset** (`-1000` to `+1500 MHz`) as separate controls applied directly via HiveOS's bundled `nvtool` (with automatic `nvidia-smi` fallback).
   - **RTX 50-Series Undervolting Example**: Set **Locked Core Clock** to `2900` MHz and **Core Clock Offset** to `+600` MHz. The GPU runs locked at `2900 MHz` while drawing voltage from the `2900 - 600 = 2300 MHz` point on the V/F curve — dramatically reducing power draw and heat even on cards with high power limits. The modal also shows a live effective V/F preview as you type.
2. **Separate Memory Clock Offset & Locked Memory Clock**:
   - **Memory Clock Offset** (`-2000` to `+6000 MHz`): In Linux (HiveOS), memory offsets are **doubled** compared to Windows (Windows `+1000` = HiveOS `2000`). Extended range supports GDDR7 / RTX 50 cards.
   - **Locked Memory Clock** (`0` or `400–15000 MHz`): Optional static memory clock lock (e.g., `810` or `5001` MHz for core-heavy algorithms).
3. **Power Limit (Watts) & Fan Speed (%)**:
   - Power limits accept `0–1000 W` and automatically display your GPU's real hardware min–max range reported by `nvidia-smi`. Set to `0` for card defaults.
4. **Multi-GPU Target Scope & Boot Persistence**:
   - Apply settings to **Only this GPU**, **All same-model GPUs**, or **All NVIDIA GPUs** in one step.
   - Enable **"Auto-apply Local Overclocks on Boot"** in the dashboard to automatically re-apply saved extended `nvtool` profiles after a rig reboot (disabled by default so it won't override HiveOS Cloud unless desired).

### AMD GPU Overclocking

1. **Core Clock (MHz) & Core Voltage (mV)**:
   - Unlike Nvidia, AMD requires the absolute target core clock and the exact voltage (e.g. `1150` core clock at `800` mV). Setting the voltage lower reduces power and heat (known as *undervolting*). Modify in tiny steps (5-10 mV at a time).
2. **Memory Clock (MHz)**:
   - Set the absolute memory speed (e.g. `2000` or `2100` MHz).
3. **DPM State**:
   - Dynamic Power Management index (typically values `1` through `7`). Setting a locked state (usually `4` or `5`) forces GPU stability.
4. **MVDD / VDDCI**:
   - Advanced memory bus voltages. If you are unsure, set them to `0` to keep the card's factory default values.

### Intel Arc GPU Telemetry & Power Cap
1. **Automatic DRM Detection**:
   - Scans `/sys/class/drm` for PCI Vendor ID `0x8086` to report live temperatures, fan speeds, and power draw.
2. **Power Cap Tuning (`power1_cap`)**:
   - When exposed by the Linux kernel driver (`i915` / `xe`), allows setting a hardware Watt cap directly via `sysfs` `power1_cap` (clamped safely to the card's `power1_cap_min`–`power1_cap_max` range).

---

## File System Integration

HiveOS-Local interfaces directly with the native HiveOS configurations stored inside the `/hive-config/` directory using **non-destructive in-place key updates** (preserving comments and unrelated HiveOS keys):

- **/hive-config/rig.conf**: Parsed to display the rig's local designation (Rig ID, Active Miner, and HiveOS version) and updated in-place for Watchdog or Emergency Flight Sheet changes.
- **/hive-config/wallet.conf**: Parsed to extract the active mined coin symbol and updated in-place for Emergency Flight Sheets (supports `stratum+tcp://`, `stratum+ssl://`, `kaspa:`/`nexa:` addresses, and `%WAL%.%WORKER_NAME%` templates).
- **/hive-config/nvidia-oc.conf**: Read and written using native HiveOS keys (`CLOCK`, `MEM`, `PLIMIT`, `FAN`, with automatic migration from legacy keys).
- **/hive-config/hiveos-local-oc.json**: Stores extended per-GPU profiles (`core_lock`, `core_offset`, `mem_lock`, `mem_offset`, `pl`, `fan`, Intel power caps, and the `auto_apply_on_boot` preference) with `0600` permissions. Applied directly via `nvtool` (`--setclocks` + `--setcoreoffset`, bypassing HiveOS's `+499 MHz` cap without modifying `/hive/sbin/nvidia-oc`).
- **/hive-config/amd-oc.conf**: Read and written using native HiveOS keys (`CORE_CLOCK`, `MEM_CLOCK`, `CORE_VDDC`, `CORE_STATE`, `VDDCI`, `MVDD`, `FAN`, `PL`, `REF`). After writing, executes `sudo /hive/sbin/amd-oc`.
- **/run/hive/last_stat.json**: Read-only telemetry source used to display live per-GPU hashrates and dynamic units (`H/s`, `KH/s`, `MH/s`, `GH/s`, `Sol/s`), automatically ignoring snapshots older than `120s` when miners are stopped.
- **/hive-config/dashboard.key**: Stores the 6-digit CSPRNG PIN (`0600`) used for dashboard authorization.

---

## CPU Mining & Tuning Control

For rigs running CPU miners (e.g. **XMRig**), the dashboard provides real-time CPU diagnostics and control:
- **Processor Identification**: Automatically parses and displays the processor name from `/proc/cpuinfo`.
- **Core Temperatures**: Reads core temps from system-level hardware sensors inside `/sys/class/thermal`.
- **Huge Pages Optimization**: Displays VM Huge Pages status. Selecting **"Toggle Huge Pages"** invokes `sudo /hive/bin/hugepages enable|disable` immediately. Enabling Huge Pages is highly recommended for algorithms like RandomX (Monero) to prevent hashrate drop.
- **CPU Hashrate Logging**: Extracts live performance rates directly from the miner log output file at `/var/log/miner/xmrig/lastrun_noappend.log`.

---

## Miner & Rig Operations Management

The dashboard offers advanced local command options inside the dashboard:
- **Miner Actions**: Start, stop, or restart the mining daemon directly.
- **Rig Power Actions**: Gracefully reboot or shutdown the system hardware remotely using whitelisted calls to `/hive/sbin/sreboot`.
- **Live console log streaming**: Click "View Miner Log" to launch a scrollable terminal streaming your active miner log outputs updated in real-time.
- **Hashrate Watchdog & Autofan Tuning**: Configure low hashrate reboot conditions and GPU core/memory temperature fan ranges directly on the rig.
- **Profile Presets (Flight Sheets + Overclocks)**: Save your active coin, wallet, miner, *and* GPU overclock profiles (including NVIDIA Lock + Offset settings) as named presets and hot-swap everything locally in one click.
- **Emergency Flight Sheet Configurer**: Directly edit and apply Coin, Wallet Address, Pool server connections, and selected Miner variables without SSH.
- **Local Network & Hardware Diagnostics**: Check default gateway, DNS, WAN, and HiveOS cloud ping times, and parse tail outputs of kernel GPU driver error messages.
- **Emergency Overclock Reset to Stock**: Instantly blank all GPU overclocks to safe factory stock limits with one click to recover from instability or freezes.
- **Background Services Management**: Toggle active states of background services including the local watchdog daemon (`wd`), the autofan daemon (`autofan`), and the `hiveos-local` web server.

---

## Centralized Monitoring (Fleet Manager)

The codebase includes **Fleet Manager**, a centralized monitoring server designed to run inside a non-root Docker container (`python:3.15-slim`).
It allows you to:
- Monitor multiple mining rigs from a single unified, 100% offline-ready Bootstrap 5 dashboard with 15-second auto-refresh.
- View real-time unit-normalized speeds, temps, power draw, and active miner stats.
- Remotely tune GPU overclocks (including NVIDIA separate Lock + Offset undervolting), restart miners, stream logs, and reboot rigs safely.

To run the Fleet Manager:
1. Ensure Docker is installed on your local monitoring machine.
2. Navigate to `fleet-manager/` folder.
3. Launch the container: `docker-compose up -d --build`.
4. Read the generated 8-digit Fleet Access PIN: `docker logs hiveos-fleet-manager`.
5. Open `http://localhost:8080` and log in to access the Fleet Manager panel.

For more details, see the [Fleet Manager README](./fleet-manager/README.md).

---

## Security Best Practices

Because this dashboard executes shell scripts and controls hardware voltages:

1. **Firewall Boundaries**: Do not expose port `1337` directly to the open internet. Access the dashboard exclusively via local Wi-Fi / LAN, or use a secure VPN (like WireGuard or OpenVPN) if connecting remotely.
2. **Plaintext Cookie Warning**: The dashboard serves over plain HTTP on LAN port `1337`. Session cookies and CSRF tokens travel in plaintext. Ensure your local segment is secure (e.g. dedicated mining VLAN) to prevent local session capturing.
3. **Access Security & Lockout**: The 6-digit key PIN restricts admin features. Inputting 5 failed attempts will temporarily lock out the IP address for 15 minutes. To regenerate the PIN at any time, delete `/hive-config/dashboard.key` and restart the service.

---

## License
Distributed under the MIT License. Copyright (c) 2026 **Y3TI Coding Team**. See `LICENSE` for more information.

---

*Note: This software is completely scratch-built by AI, as a way to help HiveOS users at least manage their GPUs.*
