# HiveOS Fleet Manager (Experimental)

> [!WARNING]
> **EXPERIMENTAL RELEASE**: The Fleet Manager utility is currently in an experimental phase. It is built strictly for private local segments (LAN) or secure, encrypted VPN networks (e.g., WireGuard). Do not expose port `8080` to the public internet without proper proxy authentication and firewall boundaries.

Fleet Manager is a centralized monitoring and control dashboard built to aggregate metrics and controls across your entire mining fleet running standard `hiveos-local` emergency local dashboard nodes.

## Features

- **Concurrent Fleet Metrics Aggregation & Auto-Refresh**: Queries all registered rigs in parallel using a thread-pool executor and automatically refreshes every 15 seconds while authenticated.
- **Unit-Normalized Aggregated Counters**: Monitors fleet status (Online/Offline ratios), combined hashrates normalized cleanly across `H/s`–`TH/s` (both GPU + CPU), GPU thermal averages, and combined power draw.
- **Rig Hardware Metrics**: Tracks individual host configurations, active mining coins, current miner programs, card speeds, temperatures, fan duties, and RAM consumption.
- **Proxy Command Actions & Remote GPU Overclocking**: Directly trigger miner restarts, system reboots, live console logs, and full remote GPU overclocking (including NVIDIA separate Locked Core + Core Offset undervolting, AMD, Intel power caps, and multi-GPU scope) from a single central panel.
- **100% Offline-Ready, SSRF-Protected & PIN-Authenticated**: Bundles Bootstrap 5.3.9 and Icons 1.13.2 locally with no external CDN requirements; protected by an 8-digit cryptographic Access PIN (`docker logs hiveos-fleet-manager`), thread-safe IP lockout rate-limiting, `HttpOnly` cookies, Anti-CSRF verification, private/LAN/VPN SSRF host validation (`ALLOW_PUBLIC_RIG_IPS=0` by default), and a Docker `HEALTHCHECK` against `/health`.
- **Non-Root Persistent Storage**: Runs on `python:3.15-slim` as non-privileged user `miner` (UID `10001`), persisting `rigs.json` and `fleet_pin.txt` (`0600`) inside the named Docker volume `fleet_data:/app/data` (`0700`).

## Quick Start (Docker Compose)

### 1. Requirements

Ensure Docker and Docker Compose are installed on your host system.

### 2. Startup

Navigate to the `fleet-manager` directory and run:

```bash
docker-compose up -d --build
```

The Fleet Manager will spin up and listen on port `8080`.

### 3. Usage

1. Run `docker logs hiveos-fleet-manager` to obtain the generated 8-digit Fleet Manager Access PIN.
2. Open `http://<your-manager-ip>:8080` in your web browser and log in with the Fleet Access PIN.
3. Click **Add Rig**.
4. Input:
   - **Rig Label**: A custom nickname for the rig (e.g., `Rig-01`).
   - **IP Address / Host**: The private LAN or VPN IP address of your mining rig. *(Public IPs are blocked by default for SSRF protection; set `ALLOW_PUBLIC_RIG_IPS=1` in `docker-compose.yml` only if intentionally monitoring public hosts.)*
   - **Port**: The port where the rig's local dashboard is running (default `1337`).
   - **Access PIN**: The 6-digit dashboard key PIN configured on the rig.
5. Click **Verify & Register**. The manager will verify connectivity and credentials immediately before adding it to the dashboard.
6. Use the **Tune (sliders)** button next to any GPU row to adjust overclocks remotely.
