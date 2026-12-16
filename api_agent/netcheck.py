"""Private/internal network check, shared by the request path and the launcher.

Dependency-free on purpose: ``ratatoskr-multi`` imports it without loading
settings or the MCP stack.
"""

import ipaddress

PRIVATE_NETWORKS = (
    ipaddress.ip_network("10.0.0.0/8"),
    ipaddress.ip_network("172.16.0.0/12"),
    ipaddress.ip_network("192.168.0.0/16"),
    ipaddress.ip_network("127.0.0.0/8"),
    ipaddress.ip_network("169.254.0.0/16"),
    ipaddress.ip_network("::1/128"),
    ipaddress.ip_network("fc00::/7"),
    ipaddress.ip_network("fe80::/10"),
)


def is_private_ip(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    """True if *ip* (IPv4-mapped IPv6 unwrapped) is in a private/internal network."""
    check_ip = getattr(ip, "ipv4_mapped", None) or ip
    return any(check_ip.version == net.version and check_ip in net for net in PRIVATE_NETWORKS)
