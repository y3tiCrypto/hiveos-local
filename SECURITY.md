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
- **Access Authorization**: The Fleet Manager is protected by a secure 8-character cryptographic random PIN generated on initial startup and printed to the container logs.
- **Brute-Force Rate Limiting**: The system monitors failed auth attempts and locks out IPs for 15 minutes after 5 failed login operations.
- **Session Hardening & CSRF Protection**: Session cookies are configured with `HttpOnly` and `SameSite=Lax` properties, and modifying endpoints require an Anti-CSRF token header (`X-CSRF-Token`) matching the active session state.
- **Stored XSS Mitigation**: Dynamic values reported from monitored rigs are fully escaped before rendering.
- **Privilege Separation**: The container is configured to run as a non-privileged `miner` user, and credentials stored at rest (`rigs.json` and `fleet_pin.txt`) are created with restricted `0600` owner-only permissions.
- **Expose Limits**: It is highly recommended to run the Fleet Manager within a secured local subnet or encrypted VPN segment, rather than publishing it directly to public ingress interfaces.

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
- **Cookie & CSRF Hardening**: Both the main rig dashboard and Fleet Manager enforce `HttpOnly` and `SameSite=Lax` session cookies, constant-time `secrets.compare_digest()` verification, and `X-CSRF-Token` validation on state-modifying API calls.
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
- **Credentials Persistence**: Stored PINs for all monitored rigs are stored in plaintext inside `data/rigs.json` in the Fleet Manager environment. This is required to proxy requests automatically without repeatedly prompting the user. Ensure the Fleet Manager host system and the mapped `./data` volume have restricted file read/write permissions (`chmod 700` or `600`).
- **Container Security**: The Fleet Manager Docker container runs as a non-privileged user container mapping only the internal Flask web port. It does not have access to any host interfaces unless explicitly configured.
- **Port Visibility**: Minimize exposure of rig local dashboard port `1337` and fleet manager port `8080`. Limit connections using firewall constraints (e.g. `ufw` or iptables) to allow access only from authorized monitoring stations.

---

## 4. Security Philosophy

We build software that respects owner privacy. This emergency utility does not report metrics to remote hosts and operates fully offline on your LAN boundaries, except for read-only version check requests sent to `raw.githubusercontent.com` over HTTPS when polling for dashboard code updates.

*Policy compiled by the **Y3TI Coding Team**.*
