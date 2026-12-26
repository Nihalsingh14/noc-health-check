"""Dummy CLI outputs for offline testing (--mock). All names and IPs are fictional.

Built-in faults:
  CISCO-R2   : BGP neighbor Idle, CPU 91%, one interface down
  NOKIA-PE2  : IS-IS adjacency Down, one port down
  LAB-DOWN   : simulated unreachable host
--after-change adds maintenance damage on NOKIA-PE1 (BGP Active, adjacency lost).
"""

# ---------------------------------------------------------------- Cisco IOS
CISCO_BGP = """BGP router identifier 10.0.0.1, local AS number 65001
BGP table version is 10, main routing table version 10

Neighbor        V           AS MsgRcvd MsgSent   TblVer  InQ OutQ Up/Down  State/PfxRcd
10.0.0.2        4        65002     100     101       10    0    0 01:02:03        5
10.0.0.3        4        65003     230     229       10    0    0 2d04h          12
"""

CISCO_OSPF = """Neighbor ID     Pri   State           Dead Time   Address         Interface
10.0.0.2          1   FULL/DR         00:00:35    192.168.12.2    GigabitEthernet0/0
10.0.0.3          0   FULL/  -        00:00:31    192.168.13.3    Serial0/0/0
10.0.0.4          1   2WAY/DROTHER    00:00:33    192.168.12.4    GigabitEthernet0/0
"""

CISCO_CPU = """CPU utilization for five seconds: {cpu}%/0%; one minute: {cpu}%; five minutes: {cpu}%
 PID Runtime(ms)     Invoked      uSecs   5Sec   1Min   5Min TTY Process
"""

CISCO_INTF = """Interface                  IP-Address      OK? Method Status                Protocol
GigabitEthernet0/0         192.168.12.1    YES NVRAM  up                    up
GigabitEthernet0/1         192.168.13.1    YES NVRAM  {g01:<21} {p01}
GigabitEthernet0/2         unassigned      YES NVRAM  administratively down down
Loopback0                  10.0.0.1        YES NVRAM  up                    up
"""

# ---------------------------------------------------------------- Nokia SR-OS
SROS_BGP = """===============================================================================
 BGP Router ID:10.10.10.1        AS:65000       Local AS:65000
===============================================================================
BGP Summary
===============================================================================
Legend : D - Dynamic Neighbor
===============================================================================
Neighbor
Description
                   AS PktRcvd InQ  Up/Down   State|Rcv/Act/Sent (Addr Family)
                      PktSent OutQ
-------------------------------------------------------------------------------
10.10.10.101
RR-PRIMARY
                65000   15234    0 05d02h11m 120/118/45 (VpnIPv4)
                        15110    0
                                             10/10/4 (L2VPN)
10.10.10.102
RR-SECONDARY
                65000   {rr2}
                        15098    0
-------------------------------------------------------------------------------
"""
RR2_UP = "15201    0 05d02h09m 120/0/45 (VpnIPv4)"
RR2_DOWN = "    0    0 00h04m12s Active"

SROS_ISIS = """===============================================================================
Rtr Base ISIS Instance 0 Adjacency
===============================================================================
System ID                Usage State Hold Interface                     MT-ID
-------------------------------------------------------------------------------
{rows}
-------------------------------------------------------------------------------
Adjacencies : {count}
===============================================================================
"""

SROS_CPU = """===============================================================================
CPU Utilization (Sample period: 1 second)
===============================================================================
Name                                   CPU Time       CPU Usage        Capacity
                                         (uSec)                           Usage
-------------------------------------------------------------------------------
Total                                 4,000,000         100.00%
   Idle                               {idle_us:,}          {idle:.2f}%
   Busy                               {busy_us:,}          {busy:.2f}%
===============================================================================
"""

SROS_PORT = """===============================================================================
Ports on Slot 1
===============================================================================
Port          Admin Link Port    Cfg  Oper LAG/ Port Port Port   C/QS/S/XFP/
Id            State      State   MTU  MTU  Bndl Mode Encp Type   MDIMDX
-------------------------------------------------------------------------------
1/1/1         Up    Yes  Up      9212 9212    - netw null xgige  10GBASE-LR
{port2}
1/1/3         Down  No   Down    1514 1514    - accs qinq xgige
===============================================================================
"""
PORT_UP = "1/1/2         Up    Yes  Up      9212 9212    - netw null xgige  10GBASE-LR"
PORT_DOWN = "1/1/2         Up    No   Down    9212 9212    - netw null xgige  10GBASE-LR"


def _cisco(cpu=12, bgp=CISCO_BGP, g01="up", p01="up"):
    return {
        "show ip bgp summary": bgp,
        "show ip ospf neighbor": CISCO_OSPF,
        "show processes cpu": CISCO_CPU.format(cpu=cpu),
        "show ip interface brief": CISCO_INTF.format(g01=g01, p01=p01),
    }


def _sros(busy, rr2, adjacencies, port2):
    rows = "\n".join(
        f"{name:<24} L2    {state:<5} 24   {intf:<29} 0" for name, state, intf in adjacencies
    )
    return {
        "show router bgp summary": SROS_BGP.format(rr2=rr2),
        "show router isis adjacency": SROS_ISIS.format(rows=rows, count=len(adjacencies)),
        "show system cpu": SROS_CPU.format(
            idle=100 - busy, busy=busy,
            idle_us=int((100 - busy) * 40000), busy_us=int(busy * 40000),
        ),
        "show port": SROS_PORT.format(port2=port2),
    }


def get_mock_outputs(hostname, device_type, after_change=False):
    """Return {command: output} for one device. Raises TimeoutError for LAB-DOWN."""
    if hostname == "LAB-DOWN":
        raise TimeoutError("Simulated: host unreachable")

    if device_type == "cisco_ios":
        if hostname == "CISCO-R2":
            bad_bgp = CISCO_BGP.replace("2d04h          12", "never    Idle (Admin)")
            return _cisco(cpu=91, bgp=bad_bgp, g01="down", p01="down")
        return _cisco()

    adj = [("P1-CORE", "Up", "to-P1"), ("P2-CORE", "Up", "to-P2")]
    if hostname == "NOKIA-PE2":
        adj[1] = ("P2-CORE", "Down", "to-P2")
        return _sros(18, RR2_UP, adj, PORT_DOWN)
    if after_change and hostname == "NOKIA-PE1":
        return _sros(34, RR2_DOWN, adj[:1], PORT_UP)
    return _sros(10, RR2_UP, adj, PORT_UP)
