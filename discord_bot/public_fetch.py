"""Fetching an address a member supplied: public internet only (2026-12-15).

/ask reads links and embedded images from messages. The fetch followed any
address, so a link could point the worker at itself, at Railway's private
network or at a cloud metadata service, directly, through a redirect, or
through a public name that resolves to a private address.

The check sits where the socket is made. Every connection goes through it
with the address really being dialled, so a redirect, a name that resolves
somewhere private and a name that changes its answer between check and use
are all the same case.
"""
from __future__ import annotations

import ipaddress
import socket

import aiohttp

# Global by the registry, but carrying an IPv4 address inside
_WRAPS_V4 = (ipaddress.ip_network("64:ff9b::/96"), ipaddress.ip_network("64:ff9b:1::/48"),
             ipaddress.ip_network("2002::/16"), ipaddress.ip_network("2001::/32"))


class NotPublic(OSError):
    """The address is not on the public internet."""


def is_public(address: str) -> bool:
    try:
        ip = ipaddress.ip_address(address.split("%", 1)[0])
    except ValueError:
        return False
    if ip.version == 6:
        if ip.ipv4_mapped is not None:
            ip = ip.ipv4_mapped
        elif any(ip in net for net in _WRAPS_V4):
            return False
    return ip.is_global and not ip.is_multicast and not ip.is_reserved


def _socket(addr_info) -> socket.socket:
    family, type_, proto, _, address = addr_info
    if not is_public(str(address[0])):
        raise NotPublic(f"refused: {address[0]} is not a public address")
    return socket.socket(family, type_, proto)


def session(**kw) -> aiohttp.ClientSession:
    """A client session that can only reach public addresses."""
    return aiohttp.ClientSession(connector=aiohttp.TCPConnector(socket_factory=_socket), trust_env=False, **kw)
