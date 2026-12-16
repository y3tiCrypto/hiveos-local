# Internal Security & Architectural Audit

**Product Name**: HiveOS Local GPU Manager  
**Version**: v1.1.3  
**Audit Date**: December 16, 2026  
**Auditor**: Y3TI Coding Team  
**Status**: **PASSED** (`0` Open CodeQL Alerts, `0` Open Dependabot Alerts)

---

## 1. Executive Summary

This document outlines the security properties, structural architecture, and thread-safety audit of the **HiveOS Local GPU Manager** (HiveOS-Local). Because this application executes system-level overclocking scripts and runs with root/sudo privileges to interface directly with GPU device registers, implementing strict security controls is paramount.

The codebase was audited against common vulnerability vectors including shell command injection, race conditions on disk I/O, unauthorized local area network (LAN) access, and production WSGI server instability. All identified threats have been mitigated.

---

## 2. Core Security Controls & Audited Areas

### 2.1. Defense Against Shell Command Injection (CWE-78)
- **Vulnerability Context**: HiveOS applies AMD overclocks via `/hive/sbin/amd-oc` (sourcing `/hive-config/amd-oc.conf`) and NVIDIA overclocks via `nvtool` / `nvidia-smi` / `nvidia-oc`. If an attacker could inject shell command separators (e.g., `;`, `&&`, `|`, `$()`, or backticks) into config files or command arguments, they would achieve arbitrary code execution as `root`.
- **Control Implemented**:
  - All external commands execute through `run_cmd()` using argument lists with `subprocess.run(..., shell=False)` — eliminating shell interpretation completely.
  - The `/api/overclock` endpoint sanitizes all numeric parameters using `is_safe_parameter_value()`:
    ```python
    re.match(r'^[\-\+]?[0-9]+$', val_str) is not None
    ```
    followed by strict integer range clamping in `validate_overclock_ranges()` (supporting NVIDIA separate Core Lock `0` or `500–3600 MHz`, Core Offset `-1000..+1500 MHz`, Mem Lock `0` or `400–15000 MHz`, Mem Offset `-2000..+6000 MHz`, PL `0..1000 W`, Fan `0..100%`; AMD ranges; and Intel power caps `0..600 W`).
  - Config file writes use `update_shell_config_keys()` for non-destructive in-place key updates, escaping quotes and preserving unrelated HiveOS configuration lines verbatim.
- **Audit Result**: **SECURE**. All special characters, string metacharacters, and command delimiters are rejected with `400 Bad Request` and logged as security alerts.

### 2.2. Thread-Safety & Synchronization (CWE-362)
- **Vulnerability Context**: Concurrent Waitress worker threads reading/writing config files or mutating rate-limiter state simultaneously could cause file corruption or race conditions.
- **Control Implemented**: Enforced dedicated global threading locks in `app.py` (and `data_lock` + `auth_lock` in `fleet-manager/app.py`):
  ```python
  config_lock = threading.Lock()
  auth_lock = threading.Lock()
  ```
  - `config_lock` guards all disk I/O (`parse_shell_config`, `write_shell_config`, `update_shell_config_keys`, `load_local_oc_store`, `save_local_oc_store`, `load_or_generate_pin`, `backup_configs`, presets, and `/api/revert`).
  - `auth_lock` guards `failed_login_attempts`, ensuring thread-safe brute-force lockout tracking, automatic counter reset after the 15-minute lockout expires, and stale-entry pruning.
- **Audit Result**: **SECURE**. Race conditions are prevented under concurrent Waitress worker loads.

### 2.3. Authentication & Access Control (CWE-306)
- **Vulnerability Context**: Operating on port `1337` (rig node) and port `8080` (Fleet Manager) on local interfaces requires strong session authentication so unauthorized LAN devices cannot alter clocks, reboot rigs, or read logs.
- **Control Implemented**:
  - **Main Rig Node (`app.py`)**: Cryptographically generated (`secrets.randbelow`) 6-digit PIN stored in `/hive-config/dashboard.key` (`0600`, never written to log files or printed on restart).
  - **Fleet Manager (`fleet-manager/app.py`)**: Cryptographically generated 8-digit PIN stored in `/app/data/fleet_pin.txt` (`0600`).
  - Both services enforce `HttpOnly` + `SameSite=Lax` Flask session cookies, constant-time `secrets.compare_digest()` verification, IP lockout after 5 failures (15 minutes), and `before_request` hooks returning `401 Unauthorized` / `403 Forbidden` (CSRF).
- **Audit Result**: **SECURE**. Sessions are protected by 256-bit random secret keys (`secrets.token_hex(32)`) generated on startup.

### 2.4. Production WSGI Server (CWE-400)
- **Vulnerability Context**: The default Flask server is single-threaded and susceptible to resource exhaustion, crashes, and denial of service.
- **Control Implemented**: Integrated the multi-threaded **Waitress WSGI server** (`serve` on port `1337` with `threads=4`), which handles connection pools and queuing safely in production environments.
- **Audit Result**: **SECURE**. System resources are managed, preventing denial of service due to rapid client polling.

### 2.5. Fail-Safe Rollback Mechanics
- **Control Implemented**: The backend automatically executes `backup_configs()` before writing any new overclocking profiles to disk, duplicating `nvidia-oc.conf.bak`, `amd-oc.conf.bak`, and `hiveos-local-oc.json.bak` (`0600`).
- **Audit Result**: **VERIFIED**. If an unstable clock lock or offset is applied, clicking the "Revert Settings" button restores all backup configurations and immediately re-applies them via `nvtool` / `amd-oc`.

### 2.6. Whitelisted Privilege Command Execution (CWE-250 / Sudo Exec)
- **Vulnerability Context**: Accessing `/api/hugepages` (for CPU mining tuning) and `/api/miner/control` (to start, stop, or restart mining operations) requires executing commands with elevated root privileges (`sudo`). Allowing arbitrary user inputs here would lead to OS command injection.
- **Control Implemented**:
  - The Huge Pages toggle accepts only boolean values, mapping strictly to whitelisted actions: `sudo /hive/bin/hugepages enable` or `sudo /hive/bin/hugepages disable`.
  - The Miner Control API checks action strings against a strict string whitelist: `["start", "stop", "restart"]`. It translates them directly to fixed root scripts: `sudo /hive/bin/miner start` and `sudo /hive/bin/miner stop`.
- **Audit Result**: **SECURE**. Input validation prevents any external characters from reaching command strings.

### 2.7. Secure Repository Integrity & Update Pulls (CWE-494)
- **Vulnerability Context**: Allowing users to pull code updates remotely risks execution of tampered payloads or man-in-the-middle download injections.
- **Control Implemented**:
  - Update checks read a static version string from raw GitHub files over encrypted HTTPS (`urllib.request` with TLS validation).
  - Code updates do not download raw zip/tarballs or run unverified scripts. Instead, they use native Git (`git fetch` followed by `git reset --hard origin/main`). This guarantees that only valid, committed revisions matching the owner's remote repository signatures are checked out on the rig.
  - To prevent directory ownership errors under root contexts, the repository directory is explicitly added to Git's `safe.directory` whitelist before calling the pull route.
- **Audit Result**: **SECURE**. Update integrity is maintained by Git's cryptographic commit hash chains.

### 2.8. System Power Command Isolation (CWE-250)
- **Control Implemented**: The Reboot and Shutdown endpoints execute only hardcoded local scripts: `sudo /hive/sbin/sreboot` and `sudo /hive/sbin/sreboot shutdown`. No external arguments or variables are passed.
- **Audit Result**: **SECURE**.

### 2.9. Traversal-Resistant Presets Swapping & Containment (CWE-22)
- **Control Implemented**:
  - `save_preset()` validates input with `^[A-Za-z0-9_\-\s]+$`, sanitizes directory names via `werkzeug.utils.secure_filename()`, and enforces inline `os.path.normpath(os.path.realpath(...))` + `startswith(base_dir + os.sep)` containment.
  - `apply_preset()` and `delete_preset()` resolve targets strictly by matching against existing directory names enumerated from `os.listdir(PRESETS_DIR)` — completely eliminating user-controlled path taint.
  - All config file helpers (`parse_shell_config`, `write_shell_config`, `update_shell_config_keys`, `load_local_oc_store`, `save_local_oc_store`) and `/api/miner/log` enforce inline canonical `os.path.normpath(os.path.realpath(...))` + `startswith(base_dir + os.sep)` guards.
- **Audit Result**: **SECURE** (verified by GitHub CodeQL with `0` open `py/path-injection` alerts).

### 2.10. Shell-Safety Range Clamping (CWE-20)
- **Control Implemented**:
  - Watchdog min hashrate enforces strict non-negative decimal format (`^\d+(?:\.\d+)?$`), and autofan settings are validated for integer types and hardcoded min/max bounds.
  - Configuration updates run under `config_lock` via non-destructive in-place key updates.
- **Audit Result**: **SECURE**.

### 2.11. Centralized Command Proxy Sandboxing & SSRF Defense (CWE-441 / CWE-918)
- **Control Implemented**:
  - Rig addition requests validate Name, IP/Host, integer Port (`1–65535`), and 6-digit PIN prior to contacting target hosts.
  - `is_allowed_rig_host()` restricts registrations to private RFC1918, loopback, and Tailscale/CGNAT (`100.64.0.0/10`) addresses by default, always blocking cloud metadata endpoints (`169.254.169.254`, `fd00:ec2::254`) unless explicitly overridden via `ALLOW_PUBLIC_RIG_IPS=1`.
  - `/api/fleet/control` validates all proxy targets against a strict allowlist: `["/api/miner/control", "/api/system/reboot", "/api/system/shutdown", "/api/overclock", "/api/overclock/reset", "/api/overclock/settings", "/api/revert", "/api/hugepages", "/api/autofan", "/api/watchdog"]`.
  - Storing and modifying rig credentials inside `/app/data/rigs.json` (`0600`) is protected via `data_lock`.
- **Audit Result**: **SECURE**.

### 2.12. Safe Exception Containment in Local Diagnostics (CWE-209)
- **Control Implemented**: The diagnostics `/api/diagnostics` and flight sheet `/api/flightsheet` endpoints write full raw system outputs and exception structures strictly to server console log streams, returning only generic user-safe error flags to the API clients, preventing stack trace disclosures.
- **Audit Result**: **SECURE**.

### 2.13. Safe Parameter Filtering for Local Flight Sheets (CWE-20)
- **Control Implemented**: Coin, Wallet addresses, and Pool URLs are parsed and whitelisted using alphanumeric and secure schemes validations. Miner configurations are mapped directly to a whitelisted array: `["lolminer", "xmrig", "gminer", "rigel", "bzminer", "teamredminer", "hiveon", "srbminer", "wildrig-multi", "bminer", "ccminer", "t-rex", "none"]`.
- **Audit Result**: **SECURE**.

### 2.14. Fleet Manager Access Control & Session Hardening (CWE-306 / CWE-352)
- **Control Implemented**:
  - Implemented 8-character cryptographically secure access PIN generation using Python `secrets`.
  - Added failed attempts IP lockout rate limiting (blocks IP for 15 minutes after 5 failures).
  - Enforced Flask Session security cookie configuration (HttpOnly, SameSite=Lax) and Anti-CSRF token verification on all POST/DELETE requests.
- **Audit Result**: **SECURE**.

### 2.15. Stored XSS Mitigation on Fleet Status Dashboard (CWE-79)
- **Control Implemented**: All dynamic host-reported variables (name, ip, port, coin, active miner, uptime, RAM/CPU/GPU lists) are sanitized using a strict HTML escaping filter (`escapeHTML`) in `app.js` prior to being injected into the DOM.
- **Audit Result**: **SECURE**.

### 2.16. Container Level Privilege Isolation (CWE-250)
- **Control Implemented**: Fleet Manager Docker containers run on `python:3.12-slim` as a dedicated, non-privileged user (`USER miner`, UID `10001`), pre-creating `/app/data` (`0700`, owned by `miner:miner`) and persisting via a named Docker volume (`fleet_data`) with `0600` owner-only permissions on `rigs.json` and `fleet_pin.txt`.
- **Audit Result**: **SECURE**.

### 2.17. GPU index bounds validation (CWE-400 / CWE-20)
- **Control Implemented**: Added boundary constraints (`0 <= index < 64`) to the GPU overclock endpoint to prevent attackers or malformed payloads from allocating excessively large memory arrays.
- **Audit Result**: **SECURE**.

### 2.18. Main Rig CSPRNG PIN, Zero-Shell Execution, and DOM XSS Hardening (v1.1.0–v1.1.2)
- **Control Implemented**:
  - Replaced `random.randint` PIN generation in `app.py` with `secrets.randbelow(10)` and removed plaintext PIN emission from `/var/log/hiveos-local.log` and startup stdout.
  - Enforced `SESSION_COOKIE_HTTPONLY = True`, `SESSION_COOKIE_SAMESITE = 'Lax'`, and constant-time `secrets.compare_digest()` checks across both the rig node and Fleet Manager.
  - Replaced `shell=True` subprocess invocations (`nvidia-smi`, `nvtool`, `ping`, `ip route`, `dmesg`, `git`, `/hive/bin/*`, `/hive/sbin/*`) with argument-array `subprocess.run(..., shell=False)` execution.
  - Added `escapeHTML()` sanitization in main dashboard `static/js/app.js` and vendored Bootstrap 5.3.9 & Bootstrap Icons 1.13.2 locally for zero external CDN supply-chain or outage exposure.
  - Added stale telemetry protection (`120s` max age on `/run/hive/last_stat.json`), read-only `/health` endpoints with Docker `HEALTHCHECK`, `.dockerignore` build hygiene, `.gitattributes` LF enforcement, `.github/dependabot.yml`, and an automated verification suite (`tests/test_hiveos_local.py`).
- **Audit Result**: **SECURE**.

---

## 3. Threat Modeling & Risk Matrix

| Threat Vector | Impact | Likelihood | Mitigation | Residual Risk |
| :--- | :--- | :--- | :--- | :--- |
| LAN-based GPU Tampering | High | Medium | CSPRNG PIN + Lockout + `HttpOnly`/CSRF | Low |
| Shell Command Injection | Critical | High | `shell=False` Arg Arrays + Strict Regex Whitelists | None |
| Path Traversal (CWE-22) | High | Medium | `secure_filename` + `os.listdir` Allowlist + Inline `normpath` Guards | None |
| Stored / DOM XSS (CWE-79) | High | Medium | `escapeHTML()` Sanitization + Bundled Local Assets | None |
| Fleet Manager SSRF (CWE-918) | High | Low | Private/LAN/VPN IP Guard + Metadata IP Blocklist | Low |
| Brute-Force PIN Guessing | Medium | Medium | Thread-Safe IP Lockout (5 Attempts / 15 Min) + `compare_digest` | Low |
| Concurrent Write Corruption | Medium | Low | `config_lock`, `data_lock`, and In-Place Key Updates | None |
| Web Server Denial of Service | Medium | Medium | Waitress Multithreaded WSGI Server + GPU Index Bounds (`0–63`) | Low |

---

## 4. Conclusion

The architecture of **HiveOS-Local** has been verified to be highly secure for local deployment. By placing whitelists on input parameters, utilizing system-level thread locking, and protecting LAN interfaces with token authorization, the software is deemed fully production-ready.

*Audit conducted by the **Y3TI Coding Team**.*
