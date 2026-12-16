# Security Policy & Guidelines

This document outlines the security policies, vulnerability reporting channels, and deployment guidelines for the **HiveOS Local GPU Manager** (HiveOS-Local), maintained by the **Y3TI Coding Team**.

---

## 1. Supported Versions

Only the latest release version on the `main` branch is actively supported and receive security updates.

| Version | Supported |
| :--- | :--- |
| **Latest (main)** |  Yes |
| All Legacy |  No |

---

## 2. Reporting a Vulnerability

The Y3TI Coding Team takes security seriously. If you find a vulnerability (e.g. bypass authentication, arbitrary execution, file access limits), please report it directly using the instructions below.

### 2.1. Vulnerability Reporting Channels
- **Reporting Contact**: Please open a confidential GitHub Security Advisory.
- **Required Details**:
  - A description of the issue and the potential impact.
  - Step-by-step reproduction instructions (PoC script, query payload, or settings input).
  - The configuration details (e.g., HiveOS version, Nvidia/AMD GPU count).

Please do not open public issues on GitHub for potential security bugs until they have been reviewed and mitigated by the team.

Please Note - your hardware is only as secure as your network and the end-user is responsible for maintaining good security practices. If your local network is compromised an actor can attempt to alter your configuration, mining settings, overclocks and more. 

### Fleet Manager Security Hardening
- **Access Authorization**: The Fleet Manager is protected by a cryptographically generated 8-digit PIN created on initial startup (`docker logs hiveos-fleet-manager`).
- **Brute-Force Rate Limiting**: Thread-safe IP lockout blocks an IP for 15 minutes after 5 failed logins and cleanly resets the counter once the lockout window expires.
- **Session Hardening & CSRF Protection**: Session cookies are configured with `HttpOnly` and `SameSite=Lax`, verified via constant-time `secrets.compare_digest()`, and modifying endpoints require a matching `X-CSRF-Token` header.
- **SSRF Protection**: Rig registrations are restricted to private LAN (RFC1918), loopback, and Tailscale/VPN (`100.64.0.0/10`) ranges by default while permanently blocking cloud metadata endpoints (`169.254.169.254`, `fd00:ec2::254`). Set `ALLOW_PUBLIC_RIG_IPS=1` only if you intentionally monitor rigs over public IPs.
- **Stored XSS Mitigation**: Dynamic values reported from monitored rigs are fully escaped (`escapeHTML`) before rendering, and Bootstrap assets are bundled locally with zero external CDN dependencies.
- **Privilege Separation**: Runs on `python:3.15-slim` as a non-privileged `miner` user (UID `10001`), persisting credentials (`rigs.json` and `fleet_pin.txt`, `0600`) inside a dedicated `/app/data` volume (`0700`).
- **Exposure Limits**: Run Fleet Manager strictly within a secured local subnet or encrypted VPN segment (or bind to `127.0.0.1:8080:8080` behind an HTTPS reverse proxy) rather than publishing it directly to the public internet.

---

## 3. Secure Deployment Guidelines

Because this software interfaces directly with hardware clocks and runs as `root` to execute Linux system-level configurations, please follow these guidelines to keep your rigs secure:

### 3.1. Network Isolation & Plaintext Cookies (LAN only)
- **Warning**: Do not expose port `1337` to the open internet. 
- **Plaintext Cookie Notice**: Because the dashboard is served over plain HTTP, the session cookie and CSRF tokens travel in cleartext across the local network segment. If you bridge VLANs or host untrusted devices on the same subnet, attackers could capture session traffic.
- **Guideline**: Secure the local network segment using dedicated mining VLANs. Ensure your local router has firewall rules blocking port `1337` from external ingress interfaces. If you need to access the dashboard remotely:
  - Connect to the local network using a secure VPN (such as WireGuard, OpenVPN, or Tailscale).
  - Access the server using the VPN-assigned IP address.

### 3.2. Access PIN Management
- **PIN Generation & Storage**: The 6-digit access PIN is generated using Python's cryptographically secure `secrets` module and stored inside `/hive-config/dashboard.key` (`chmod 600`). It is never written to `/var/log/hiveos-local.log` or printed to stdout on service restarts.
- **Cookie, Lockout & CSRF Hardening**: Both the main rig dashboard and Fleet Manager enforce `HttpOnly` and `SameSite=Lax` session cookies, thread-safe IP brute-force lockouts (5 attempts / 15 minutes with automatic counter reset after expiry), constant-time `secrets.compare_digest()` verification, and `X-CSRF-Token` validation on state-modifying API calls.
- **PIN Rotation**: If your PIN is compromised or you want to rotate it, run these commands inside the host terminal:
  ```bash
  # Delete the current key file
  sudo rm /hive-config/dashboard.key
  
  # Restart the service to generate a new PIN
  sudo systemctl restart hiveos-local.service
  
  # Read the newly generated PIN
  sudo cat /hive-config/dashboard.key
  ```

### 3.3. Restricting Sudo Privileges
- **Running context**: The background service `hiveos-local` runs as the `root` user by default. This is required because querying metrics (e.g., reading card stats from `sysfs` or running `nvidia-smi` to read power draw), toggling CPU hugepages, controlling miner states, and executing GPU settings (`nvidia-oc` and `amd-oc`) requires root-level hardware interface access.
- **Guideline**: Do not edit the systemd unit `ExecStart` parameters to run as a standard user unless you have specifically configured `sudoers` passwordless permissions for:
  - `/usr/bin/nvidia-smi`
  - `/hive/sbin/nvtool` (direct NVIDIA locked core + core offset application)
  - `/hive/sbin/nvidia-oc`
  - `/hive/sbin/amd-oc`
  - `/hive/bin/hugepages`
  - `/hive/bin/miner`
  - `/hive/bin/wd` (watchdog daemon command control)
  - `/hive/bin/autofan` (autofan controller restart command)
  - `/hive/sbin/sreboot` (graceful system reboots and shutdowns)
  - `/hive-config/` configuration files (presets storage, watchdog configs, autofan configs)

### 3.4. Fleet Manager Isolation
- **Credentials Persistence**: Stored PINs for monitored rigs are saved inside `/app/data/rigs.json` (`chmod 600`) so Fleet Manager can proxy requests automatically. By default, `docker-compose.yml` uses a named Docker volume (`fleet_data`) initialized with non-root `miner:miner` (UID `10001`, `chmod 700`) ownership. If you switch to a host bind mount (`./data:/app/data`), run `sudo chown -R 10001:10001 ./data && chmod 700 ./data`.
- **Container Security**: The Fleet Manager Docker container runs on `python:3.15-slim` as non-privileged user `miner` (`UID 10001`), mapping only the internal web port (`8080`) with SSRF private-network filtering enabled by default.
- **Port Visibility**: Minimize exposure of rig local dashboard port `1337` and Fleet Manager port `8080`. Limit connections using firewall rules (`ufw` / `iptables`) or a VPN (WireGuard / Tailscale).

---

## 4. Security Philosophy

We build software that respects owner privacy. This emergency utility does not report metrics to remote hosts and operates fully offline on your LAN boundaries, except for read-only version check requests sent to `raw.githubusercontent.com` over HTTPS when polling for dashboard code updates.

*Policy compiled by the **Y3TI Coding Team**.*
