# Changelog

All notable changes to **HiveOS Local GPU Manager (`hiveos-local`)** are documented in this file.

## [1.1.3] - 2026-12-16
### Added
- Lightweight unauthenticated `/health` endpoint on both the rig dashboard and Fleet Manager for Docker/uptime monitoring.
- Docker `HEALTHCHECK` and `fleet-manager/.dockerignore` to prevent local cache/data files from leaking into image layers.
- `.github/dependabot.yml` for weekly automated `pip` and `docker` dependency updates.
- GitHub Community Standards documentation (`CODE_OF_CONDUCT.md`, `CONTRIBUTING.md`, `ACCESSIBILITY.md`, Issue & PR templates) and `CHANGELOG.md`.

### Changed
- Upgraded Fleet Manager Docker base image to **`python:3.15-slim`** (verified `cp315` multi-arch `x86_64`/`arm64` wheels for all dependencies).
- Upgraded vendored offline frontend assets to **Bootstrap `5.3.9`** and **Bootstrap Icons `1.13.2`**.
- Raised minimum dependency floors in `fleet-manager/requirements.txt` to latest PyPI releases (`Flask 3.1.3`, `Werkzeug 3.1.9`, `waitress 3.0.2`, `requests 2.34.2`).
- Injected dashboard version dynamically from Flask (`{{ version }}`) into `templates/index.html`.

---

## [1.1.2] - 2026-12-12
### Fixed
- **Non-destructive config updates**: Added `update_shell_config_keys()` so editing `rig.conf`, `wallet.conf`, `nvidia-oc.conf`, or `amd-oc.conf` preserves comments and unrelated HiveOS keys (`CUSTOM_USER_CONFIG`, etc.).
- **Flight Sheet & Watchdog validators**: Allowed `stratum+tcp://` / `stratum+ssl://` pool URLs, `kaspa:`/`nexa:` addresses, `%WAL%.%WORKER_NAME%` templates, and strict decimal validation (`^\d+(?:\.\d+)?$`) for watchdog limits.
- **Stale hashrate protection**: Ignored `/run/hive/last_stat.json` snapshots older than `120s` when miners are stopped.
- **Brute-force lockout thread safety & reset**: Guarded `failed_login_attempts` with `auth_lock` and reset attempt counters cleanly after lockout expiry.
- **Fleet Manager Docker non-root volume permissions**: Upgraded to `python:3.12-slim`, pre-created `/app/data` (`0700`, `miner:miner` UID `10001`), and switched Compose to a named `fleet_data` volume.
- **Pre-auth polling noise**: Paused `/api/stats` polling while logged out on the main rig UI and added 15-second authenticated auto-refresh to Fleet Manager.

### Added
- SSRF private/LAN/VPN IP protection (`ALLOW_PUBLIC_RIG_IPS=0` default, cloud metadata `169.254.169.254` permanently blocked) and unit-normalized hashrate aggregation (`H/s`–`TH/s`) in Fleet Manager.
- `.gitattributes` enforcing Unix `LF` line endings across scripts and Python files.

---

## [1.1.1] - 2026-12-12
### Security
- Resolved all 17 GitHub CodeQL `py/path-injection` alerts (`0` open alerts) using `werkzeug.utils.secure_filename()`, `os.listdir()` allowlist resolution for presets, and inline `os.path.normpath(os.path.realpath(...))` + `startswith()` containment guards.

---

## [1.1.0] - 2026-12-09
### Added
- **Separate NVIDIA Locked Core Clock & Core Clock Offset (Closes #1)**: Simultaneous `nvtool --setclocks` + `--setcoreoffset` support removing HiveOS's `+499 MHz` offset cap for RTX 40/50-series undervolting, plus live effective V/F undervolt preview, separate Locked Memory Clock & Memory Offset, raised ranges (`3600 MHz` core / `6000 MHz` mem / `1000 W` PL), and opt-in boot persistence (`/hive-config/hiveos-local-oc.json`).
- **100% Offline-Ready UI**: Bundled Bootstrap 5 and Bootstrap Icons locally under `static/vendor/` and fixed the broken Bootstrap CSS URL in `templates/index.html`.
- **Live Per-GPU Hashrates & Crash-Safe `nvidia-smi`**: Parsed `/run/hive/last_stat.json` by PCI bus ID and guarded against `[N/A]`/`[Not Supported]` outputs.
- **Multi-GPU Apply Target Scope**: Apply overclocks to one GPU, all same-model GPUs, or all GPUs of a brand.
- **Intel Arc Power Cap Modal**: Added `sysfs` `power1_cap` tuning support and clean read-only feedback.
- **OC-Bundled Flight Sheet Presets** & **Fleet Manager Remote GPU Overclocking Modal**.
- **Security Hardening**: Switched main rig PIN generation to `secrets.randbelow`, stopped logging plaintext PINs, enforced `HttpOnly`/`SameSite=Lax` cookies, eliminated `shell=True` subprocess calls, added `escapeHTML()` DOM sanitization, and added automated unit test suite (`tests/test_hiveos_local.py`).

---

## [1.0.0] - [1.0.6] - 2026-07-12 to 2026-07-14
- Initial production release of HiveOS Local GPU Manager (port `1337`) and Dockerized Fleet Manager (port `8080`).
- Added PIN authentication, miner/power/watchdog/autofan/service controls, live miner logs, local network & `dmesg` diagnostics, Emergency Flight Sheet editor, Stock Clock Reset, Fleet Manager PIN/CSRF/XSS hardening, non-root Docker isolation, installer `--upgrade` / `--uninstall`, and Intel Arc GPU telemetry detection.
