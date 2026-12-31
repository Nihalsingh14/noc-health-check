# Automated Multi-Router Health Check & Pre/Post Maintenance Validator

Parallel, read-only health checks for Cisco IOS/IOS XE and Nokia SR-OS (classic CLI), with a
colour-coded Excel report and pre/post maintenance comparison.

**Use only on lab devices, or devices you are explicitly authorised to access.**

## Structure
    noc-health-check/
    ├── health_check.py    main script
    ├── mock_data.py       dummy CLI outputs for offline testing
    ├── devices.csv        sample inventory (documentation IPs, fake passwords)
    ├── requirements.txt
    ├── .gitignore
    ├── reports/           created on first run
    └── snapshots/         created on first run

## Install (Python 3.9+)
    python -m venv .venv
    source .venv/bin/activate          # Windows: .venv\Scripts\activate
    pip install -r requirements.txt

## 1. Offline test (no router needed)
    python health_check.py --mock --label pre
    python health_check.py --mock --after-change --label post --baseline snapshots/pre_<timestamp>.json

The sample data has deliberate faults, so ALERTs are expected.

## Public mock demo
The `site/` directory is a static, read-only dashboard using fictional mock results only. It does
not accept router addresses or credentials and cannot open SSH connections.

To publish it on Render, connect this repository in the Render dashboard and create a Static Site
from the included `render.yaml` Blueprint. The deployed page is a demonstration; use the CLI above
from a trusted machine on the network to check real devices.

## 2. Cisco DevNet Always-On Sandbox
1. Sign in at https://devnetsandbox.cisco.com with a free Cisco account.
2. Launch the Catalyst 8000 Always-On sandbox.
3. Copy the host, username and password shown for your session. Credentials are unique and time-limited.
4. Create `devices.local.csv` (ignored by git):

       hostname,ip,device_type,username,password
       DEVNET-C8K,devnetsandboxiosxec8k.cisco.com,cisco_ios,,

5. Keep credentials out of files:

       export NET_USERNAME='your_user'     # PowerShell: $env:NET_USERNAME='your_user'
       export NET_PASSWORD='your_pass'     # PowerShell: $env:NET_PASSWORD='your_pass'
       python health_check.py -i devices.local.csv

A single sandbox router may not run BGP or OSPF, so "Not configured" or "No data parsed" rows are
normal there. It is a shared device: do not change its configuration.

## 3. GNS3 / EVE-NG
Put the virtual routers' management IPs in `devices.local.csv`, enable SSH, then run:

    python health_check.py -i devices.local.csv --label pre
    # make a lab change, e.g. shut an interface
    python health_check.py -i devices.local.csv --label post --baseline snapshots/pre_<timestamp>.json

## Options
    -i FILE        inventory (default devices.csv); optional 'port' column supported
    --mock         offline mode
    --after-change mock a bad maintenance
    --label NAME   snapshot name prefix
    --baseline F   compare with an earlier snapshot
    -w N           parallel workers (default 10)
    -t SEC         SSH connect timeout (default 15)

Exit codes: 0 healthy / no new issues, 1 alerts / regressions, 2 input error.
With --baseline the exit code reflects only regressions.

## Health rules
| Check | PASS | Otherwise |
|---|---|---|
| BGP | Established | ALERT |
| OSPF | FULL, or 2WAY/DROTHER (normal on broadcast segments) | ALERT |
| IS-IS | Up | ALERT |
| CPU | <= 80% (Cisco 5-min average, SR-OS total busy sample) | ALERT |
| Interface/Port | up, admin-down shown as INFO | ALERT |
| No parsable data | never PASS | ALERT |

## Known limitations
- Default VRF / Base router instance only.
- SR-OS MD-CLI and other software releases may format output differently; verify parsers on your version.
- A second report in the same minute gets a `_2` suffix.
- SSH host keys are not strictly verified (netmiko default); acceptable for a lab.
