#!/usr/bin/env python3
"""Automated Multi-Router Health Check & Pre/Post Maintenance Validator.

Read-only: only the 'show' commands listed in COMMANDS are ever sent.
Exit codes: 0 = all healthy, 1 = alerts or regressions found, 2 = input error.
"""
import argparse
import csv
import json
import logging
import os
import re
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path

import pandas as pd
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from mock_data import get_mock_outputs

PASS, ALERT, INFO = "PASS", "ALERT", "INFO"
CPU_THRESHOLD = 80.0
COLUMNS = ["Hostname", "IP", "Vendor", "Check", "Item", "Value", "Status"]

# Command map per platform. Keys are the check names used in the report.
COMMANDS = {
    "cisco_ios": {
        "BGP": "show ip bgp summary",
        "OSPF": "show ip ospf neighbor",
        "CPU": "show processes cpu",
        "Interface": "show ip interface brief",
    },
    "nokia_sros": {
        "BGP": "show router bgp summary",
        "ISIS": "show router isis adjacency",
        "CPU": "show system cpu",
        "Interface": "show port",
    },
}

# Output text that means "command rejected" vs "protocol not configured"
CLI_ERROR = re.compile(r"% (Invalid|Incomplete|Ambiguous|Authorization)|^Error:|Bad command", re.M)
NOT_CONFIGURED = re.compile(r"BGP not active|(BGP|ISIS|OSPF)\b.*not configured", re.I)

IPV4_OR_V6 = r"(?:\d{1,3}(?:\.\d{1,3}){3}|[0-9a-fA-F]*:[0-9a-fA-F:]+)"


# ====================================================================== Parsers
# Each parser returns a list of (item, value, status) tuples.

def parse_cisco_bgp(output):
    # Neighbor V AS MsgRcvd MsgSent TblVer InQ OutQ Up/Down State/PfxRcd
    # \s+ also spans newlines, which covers wrapped IPv6 neighbor lines.
    pattern = re.compile(
        rf"^({IPV4_OR_V6})\s+4\s+\d+(?:\s+\d+){{5}}\s+\S+\s+(.+?)\s*$", re.M
    )
    results = []
    for neighbor, state in pattern.findall(output):
        if state.isdigit():  # a prefix count means the session is Established
            results.append((neighbor, f"Established ({state} prefixes)", PASS))
        else:
            results.append((neighbor, state, ALERT))
    return results


def parse_cisco_ospf(output):
    pattern = re.compile(r"^(\d+(?:\.\d+){3})\s+\d+\s+([A-Z0-9]+)(?:/\s*(\S+))?\s.*?(\S+)\s*$", re.M)
    results = []
    for neighbor, state, role, intf in pattern.findall(output):
        # 2WAY/DROTHER is the normal steady state between two non-DR routers
        healthy = state == "FULL" or (state == "2WAY" and role == "DROTHER")
        value = f"{state}/{role}" if role else state
        results.append((f"{neighbor} via {intf}", value, PASS if healthy else ALERT))
    return results


def parse_cisco_cpu(output):
    match = re.search(r"CPU utilization for five seconds:.*?five minutes:\s*(\d+)%", output)
    if not match:
        return []
    cpu = float(match.group(1))
    return [("5-min average", f"{cpu:.0f}%", ALERT if cpu > CPU_THRESHOLD else PASS)]


def parse_cisco_interfaces(output):
    pattern = re.compile(
        r"^(\S+)\s+(?:unassigned|\d+(?:\.\d+){3})\s+\S+\s+\S+\s+"
        r"(administratively down|up|down|deleted)\s+(up|down)\s*$", re.M
    )
    results = []
    for name, status, protocol in pattern.findall(output):
        if status == "administratively down":
            results.append((name, "admin down", INFO))
        else:
            ok = status == "up" and protocol == "up"
            results.append((name, f"{status}/{protocol}", PASS if ok else ALERT))
    return results


def parse_sros_bgp(output):
    """SR-OS prints each neighbor over several lines, so parse line by line."""
    results, neighbor = [], None
    neighbor_line = re.compile(rf"^({IPV4_OR_V6})(?:\(\S+\))?\s*$")
    # <AS> <PktRcvd> <InQ> <Up/Down> <State | Rcv/Act/Sent (family)>
    data_line = re.compile(r"^\s+\d+\s+\d+\s+\d+\s+\S+\s+(.+?)\s*$")
    for line in output.splitlines():
        if m := neighbor_line.match(line):
            neighbor = m.group(1)
        elif neighbor and (m := data_line.match(line)):
            state = m.group(1)
            if re.match(r"\d+/\d+/\d+", state):
                results.append((neighbor, f"Established {state}", PASS))
            else:
                results.append((neighbor, state, ALERT))
            neighbor = None
    return results


def parse_sros_isis(output):
    pattern = re.compile(r"^(\S+)\s+(?:L1L2|L1/2|L1|L2)\s+(\S+)\s+\d+\s+(\S+)", re.M)
    return [
        (f"{system} via {intf}", state, PASS if state == "Up" else ALERT)
        for system, state, intf in pattern.findall(output)
    ]


def parse_sros_cpu(output):
    match = re.search(r"^\s*Busy\s+[\d,]+\s+~?([\d.]+)%", output, re.M)
    if not match:
        return []
    cpu = float(match.group(1))
    return [("Total busy", f"{cpu:.2f}%", ALERT if cpu > CPU_THRESHOLD else PASS)]


def parse_sros_ports(output):
    # Port  AdminState  Link  PortState
    pattern = re.compile(
        r"^((?:[A-Z]/)?\d+(?:/[\w.-]+)+|[A-D]/\d+)\s+(Up|Down)\s+(Yes|No)\s+(Link Up|Up|Down|Ghost)",
        re.M,
    )
    results = []
    for port, admin, link, state in pattern.findall(output):
        if admin == "Down":
            results.append((port, "admin down", INFO))
        else:
            ok = link == "Yes" and state == "Up"
            results.append((port, f"link={link}, state={state}", PASS if ok else ALERT))
    return results


PARSERS = {
    "cisco_ios": {"BGP": parse_cisco_bgp, "OSPF": parse_cisco_ospf,
                  "CPU": parse_cisco_cpu, "Interface": parse_cisco_interfaces},
    "nokia_sros": {"BGP": parse_sros_bgp, "ISIS": parse_sros_isis,
                   "CPU": parse_sros_cpu, "Interface": parse_sros_ports},
}


def evaluate(device_type, check, output):
    """Parse one command output. 'No data' is never silently treated as PASS."""
    if CLI_ERROR.search(output):
        return [("-", "Command rejected by device", ALERT)]
    if NOT_CONFIGURED.search(output):
        return [("-", "Not configured", INFO)]
    return PARSERS[device_type][check](output) or [("-", "No data parsed - verify manually", ALERT)]


# =================================================================== Collection
def collect_live(device, timeout):
    """SSH to one device and return {command: output}."""
    # Imported here so that --mock works even where netmiko is not installed
    from netmiko import ConnectHandler

    params = {
        "device_type": device["device_type"],
        "host": device["ip"],
        "username": device["username"],
        "password": device["password"],
        "port": int(device.get("port") or 22),
        "conn_timeout": timeout,
    }
    outputs = {}
    with ConnectHandler(**params) as conn:  # disconnects automatically
        for command in COMMANDS[device["device_type"]].values():
            outputs[command] = conn.send_command(command, read_timeout=60)
    return outputs


def describe_error(exc):
    """Short, readable reason. Matches by class name so netmiko stays optional."""
    name = type(exc).__name__
    if "Authentication" in name:
        return "Authentication failed"
    if "Timeout" in name:  # NetmikoTimeoutException, ReadTimeout, TimeoutError
        return f"Timeout / unreachable ({name})"
    first_line = str(exc).strip().splitlines()[0] if str(exc).strip() else ""
    return f"{name}: {first_line}"[:200]


def check_device(device, args):
    """Run all checks for one device. Never raises: failures become ALERT rows."""
    base = {"Hostname": device["hostname"], "IP": device["ip"], "Vendor": device["device_type"]}
    try:
        if args.mock:
            outputs = get_mock_outputs(device["hostname"], device["device_type"], args.after_change)
        else:
            outputs = collect_live(device, args.timeout)

        rows = []
        for check, command in COMMANDS[device["device_type"]].items():
            for item, value, status in evaluate(device["device_type"], check, outputs[command]):
                rows.append({**base, "Check": check, "Item": item, "Value": value, "Status": status})
        return rows
    except Exception as exc:  # one bad router must not stop the whole run
        reason = describe_error(exc)
        logging.error("%s (%s): %s", device["hostname"], device["ip"], reason)
        return [{**base, "Check": "Connectivity", "Item": "SSH", "Value": reason, "Status": ALERT}]


# ==================================================================== Inventory
def load_inventory(path):
    """Read and validate devices.csv. Blank credentials fall back to env variables."""
    required = {"hostname", "ip", "device_type", "username", "password"}
    with open(path, newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        missing = required - set(reader.fieldnames or [])
        if missing:
            raise ValueError(f"Missing CSV columns: {', '.join(sorted(missing))}")
        devices, seen = [], set()
        for line_no, row in enumerate(reader, start=2):
            device = {k: (v or "").strip() for k, v in row.items() if k}
            if not device["hostname"] or not device["ip"]:
                raise ValueError(f"Line {line_no}: hostname and ip are required")
            if device["device_type"] not in COMMANDS:
                raise ValueError(f"Line {line_no}: unsupported device_type '{device['device_type']}'")
            if device["hostname"] in seen:
                raise ValueError(f"Line {line_no}: duplicate hostname '{device['hostname']}'")
            seen.add(device["hostname"])
            device["username"] = device["username"] or os.getenv("NET_USERNAME", "")
            device["password"] = device["password"] or os.getenv("NET_PASSWORD", "")
            devices.append(device)
    if not devices:
        raise ValueError("Inventory is empty")
    return devices


# =================================================================== Comparison
def compare(baseline_rows, current_rows):
    """Pre vs Post. Only differences are returned."""
    key = lambda r: (r["Hostname"], r["Check"], r["Item"])
    before = {key(r): r for r in baseline_rows}
    after = {key(r): r for r in current_rows}
    changes = []
    for k in sorted(before.keys() | after.keys()):
        old, new = before.get(k), after.get(k)
        if old is None:
            change, status = "NEW ITEM", ALERT if new["Status"] == ALERT else INFO
        elif new is None:
            change, status = "MISSING AFTER CHANGE", ALERT if old["Status"] != ALERT else INFO
        elif old["Status"] != new["Status"]:
            if new["Status"] == ALERT:
                change, status = "NEW ISSUE", ALERT
            elif new["Status"] == PASS:
                change, status = "RECOVERED", PASS
            else:  # moved to INFO, e.g. someone shut an interface
                change, status = "STATE CHANGED", ALERT
        else:
            continue
        changes.append({
            "Hostname": k[0], "Check": k[1], "Item": k[2],
            "Pre": old["Value"] if old else "-",
            "Post": new["Value"] if new else "-",
            "Change": change, "Status": status,
        })
    return changes


# ======================================================================= Report
FILLS = {
    PASS: PatternFill("solid", start_color="C6EFCE"),
    ALERT: PatternFill("solid", start_color="FFC7CE"),
    INFO: PatternFill("solid", start_color="EDEDED"),
}


def style_sheet(sheet):
    headers = [cell.value for cell in sheet[1]]
    for row in sheet.iter_rows():
        for cell in row:
            cell.font = Font(name="Arial", size=10, bold=cell.row == 1)
            cell.alignment = Alignment(vertical="top")
            # Device text must never be executed by Excel as a formula
            if isinstance(cell.value, str) and cell.value.startswith("="):
                cell.data_type = "s"
    status_col = headers.index("Status") + 1
    for row_no in range(2, sheet.max_row + 1):
        cell = sheet.cell(row_no, status_col)
        if cell.value in FILLS:
            cell.fill = FILLS[cell.value]
    for index, column in enumerate(sheet.columns, start=1):
        width = max(len(str(c.value or "")) for c in column)
        sheet.column_dimensions[get_column_letter(index)].width = min(width + 3, 60)
    sheet.freeze_panes = "A2"
    sheet.auto_filter.ref = sheet.dimensions


def build_summary(rows):
    summary = {}
    for r in rows:
        s = summary.setdefault(r["Hostname"], {
            "Hostname": r["Hostname"], "IP": r["IP"], "Vendor": r["Vendor"],
            "Alerts": 0, "Failed Checks": set(), "Status": PASS,
        })
        if r["Status"] == ALERT:
            s["Alerts"] += 1
            s["Failed Checks"].add(r["Check"])
            s["Status"] = ALERT
    for s in summary.values():
        s["Failed Checks"] = ", ".join(sorted(s["Failed Checks"])) or "-"
    return list(summary.values())


def write_report(path, rows, changes):
    with pd.ExcelWriter(path, engine="openpyxl") as writer:
        pd.DataFrame(build_summary(rows)).to_excel(writer, sheet_name="Summary", index=False)
        pd.DataFrame(rows, columns=COLUMNS).to_excel(writer, sheet_name="Details", index=False)
        if changes is not None:
            cols = ["Hostname", "Check", "Item", "Pre", "Post", "Change", "Status"]
            data = changes or [dict(zip(cols, ["-"] * 5 + ["NO CHANGE", PASS]))]
            pd.DataFrame(data, columns=cols).to_excel(writer, sheet_name="PrePost_Compare", index=False)
        for sheet in writer.sheets.values():
            style_sheet(sheet)


# ========================================================================= Main
def parse_args():
    p = argparse.ArgumentParser(description="Multi-router health check and pre/post validator")
    p.add_argument("-i", "--inventory", default="devices.csv")
    p.add_argument("--mock", action="store_true", help="offline test with dummy outputs")
    p.add_argument("--after-change", action="store_true",
                   help="with --mock: simulate a bad maintenance on NOKIA-PE1")
    p.add_argument("--label", default="check", help="snapshot label, e.g. pre or post")
    p.add_argument("--baseline", help="earlier snapshot JSON to compare against")
    p.add_argument("-w", "--workers", type=int, default=10, help="parallel SSH sessions")
    p.add_argument("-t", "--timeout", type=int, default=15, help="connect timeout (seconds)")
    args = p.parse_args()
    if args.workers < 1:
        p.error("--workers must be at least 1")
    if args.after_change and not args.mock:
        p.error("--after-change only works with --mock")
    if not re.fullmatch(r"[\w-]+", args.label):
        p.error("--label may contain only letters, digits, _ and -")
    return args


def main():
    args = parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

    try:
        devices = load_inventory(args.inventory)
        baseline = None
        if args.baseline:  # load early so a bad path fails before any SSH session
            baseline = json.loads(Path(args.baseline).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        logging.error("Input error: %s", exc)
        return 2

    logging.info("Checking %d device(s) [%s mode]", len(devices), "MOCK" if args.mock else "LIVE")
    rows = []
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        futures = [pool.submit(check_device, d, args) for d in devices]
        for future in as_completed(futures):
            result = future.result()
            rows.extend(result)
            alerts = sum(r["Status"] == ALERT for r in result)
            logging.info("%-12s done, alerts: %d", result[0]["Hostname"], alerts)

    # Stable order so reports are easy to compare by eye
    order = {d["hostname"]: i for i, d in enumerate(devices)}
    rows.sort(key=lambda r: order[r["Hostname"]])
    changes = compare(baseline, rows) if baseline is not None else None

    now = datetime.now()
    Path("reports").mkdir(exist_ok=True)
    Path("snapshots").mkdir(exist_ok=True)
    report = Path("reports") / f"NOC_Health_Report_{now:%Y%m%d_%H%M}.xlsx"
    counter = 2
    while report.exists():  # never overwrite an earlier report from the same minute
        report = Path("reports") / f"NOC_Health_Report_{now:%Y%m%d_%H%M}_{counter}.xlsx"
        counter += 1
    snapshot = Path("snapshots") / f"{args.label}_{now:%Y%m%d_%H%M%S}.json"

    snapshot.write_text(json.dumps(rows, indent=2), encoding="utf-8")
    try:
        write_report(report, rows, changes)
    except PermissionError:
        logging.error("Cannot write %s - close it in Excel and run again", report)
        return 2

    total = sum(r["Status"] == ALERT for r in rows)
    print(f"\nReport   : {report}\nSnapshot : {snapshot}\nAlerts   : {total}")
    if changes is None:
        return 1 if total else 0

    regressions = [c for c in changes if c["Status"] == ALERT]
    for c in regressions:
        print(f"  [{c['Change']}] {c['Hostname']} {c['Check']} {c['Item']}: {c['Pre']} -> {c['Post']}")
    print(f"Verdict  : {'FAIL - review before closing the window' if regressions else 'NO NEW ISSUES'}")
    return 1 if regressions else 0


if __name__ == "__main__":
    sys.exit(main())
