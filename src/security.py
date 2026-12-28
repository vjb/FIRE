"""
Security policy helpers for outbound FHIR requests, token forwarding, CORS, and MCP transport.
"""
from __future__ import annotations

import ipaddress
import os
import socket
from urllib.parse import urlsplit

DEFAULT_PUBLIC_FHIR_URL = "https://hapi.fhir.org/baseR4"
PUBLIC_UNAUTHENTICATED_FHIR_HOSTS: frozenset[str] = frozenset({"hapi.fhir.org"})

DEFAULT_ALLOWED_ORIGINS: tuple[str, ...] = (
    "http://localhost:3000",
    "http://127.0.0.1:3000",
    "http://localhost:8000",
    "http://127.0.0.1:8000",
)

DEFAULT_MCP_ALLOWED_HOSTS: tuple[str, ...] = (
    "localhost",
    "localhost:*",
    "127.0.0.1",
    "127.0.0.1:*",
)

DEFAULT_MCP_ALLOWED_ORIGINS: tuple[str, ...] = (
    "http://localhost",
    "http://localhost:*",
    "http://127.0.0.1",
    "http://127.0.0.1:*",
)

_BLOCKED_HOSTNAMES: frozenset[str] = frozenset({
    "localhost",
    "localhost.localdomain",
    "metadata.google.internal",
    "metadata",
    "instance-data",
})


def _parse_host_set(env_value: str | None, default: set[str]) -> set[str]:
    if env_value is None or not env_value.strip():
        return set(default)
    return {
        item.strip().lower()
        for item in env_value.split(",")
        if item.strip()
    }


def get_allowed_fhir_hosts() -> set[str]:
    """Hostnames permitted as outbound FHIR R4 targets."""
    return _parse_host_set(os.getenv("FIRE_ALLOWED_FHIR_HOSTS"), {"hapi.fhir.org"})


def get_authenticated_fhir_hosts() -> set[str]:
    """
    Non-public FHIR hostnames explicitly permitted to receive a caller bearer token.
    Public sandbox hosts (such as hapi.fhir.org) are unconditionally excluded.
    """
    configured = _parse_host_set(os.getenv("FIRE_AUTHENTICATED_FHIR_HOSTS"), set())
    return configured - PUBLIC_UNAUTHENTICATED_FHIR_HOSTS


def is_disallowed_ip(ip_str: str) -> bool:
    """
    Return True if ip_str is loopback, private, link-local (including 169.254.169.254),
    multicast, unspecified, reserved, or Carrier-Grade NAT (100.64.0.0/10).
    """
    addr = ipaddress.ip_address(ip_str.strip("[]"))
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
        addr = addr.ipv4_mapped

    if (
        addr.is_loopback
        or addr.is_private
        or addr.is_link_local
        or addr.is_multicast
        or addr.is_unspecified
        or addr.is_reserved
    ):
        return True

    if isinstance(addr, ipaddress.IPv4Address):
        if addr in ipaddress.IPv4Network("100.64.0.0/10"):
            return True
        if addr in ipaddress.IPv4Network("169.254.0.0/16"):
            return True

    return False


def validate_fhir_base_url(
    raw_url: str,
    *,
    allowed_hosts: set[str] | None = None,
    check_dns: bool = False,
) -> str:
    """
    Validate an outbound FHIR base or resource URL against SSRF rules.

    Enforces:
      - https:// scheme only
      - No embedded credentials, query string, or fragment on base URLs
      - No localhost, .local, .internal, or private/loopback/link-local/metadata IPs
      - Exact hostname match in ALLOWED_FHIR_HOSTS
    """
    if not raw_url or not raw_url.strip():
        raise ValueError("FHIR server URL must not be empty.")

    parsed = urlsplit(raw_url.strip())
    if parsed.scheme.lower() != "https":
        raise ValueError(f"FHIR server URL must use https:// (got {parsed.scheme!r}).")

    if parsed.username or parsed.password:
        raise ValueError("FHIR server URL must not contain embedded credentials.")

    if parsed.query or parsed.fragment:
        raise ValueError("FHIR base URL must not include query parameters or fragments.")

    hostname = (parsed.hostname or "").strip().lower()
    if not hostname:
        raise ValueError("FHIR server URL is missing a hostname.")

    if hostname in _BLOCKED_HOSTNAMES or hostname.endswith((".local", ".internal", ".localhost")):
        raise ValueError(f"FHIR host {hostname!r} is blocked (local/internal address).")

    # Reject all raw IP literals (and specifically private/loopback/link-local/metadata ranges)
    try:
        if is_disallowed_ip(hostname):
            raise ValueError(f"FHIR host {hostname!r} is in a blocked private/internal IP range.")
        raise ValueError(f"FHIR host {hostname!r} must be an allowlisted DNS hostname, not an IP literal.")
    except ValueError as exc:
        # Re-raise our explicit policy errors; ignore ip_address() parse failure for normal hostnames
        if "FHIR host" in str(exc):
            raise

    effective_allowed = (
        {h.lower() for h in allowed_hosts}
        if allowed_hosts is not None
        else get_allowed_fhir_hosts()
    )
    if hostname not in effective_allowed:
        raise ValueError(
            f"FHIR host {hostname!r} is not in ALLOWED_FHIR_HOSTS ({sorted(effective_allowed)})."
        )

    if check_dns:
        try:
            infos = socket.getaddrinfo(hostname, parsed.port or 443, proto=socket.IPPROTO_TCP)
        except socket.gaierror as exc:
            raise ValueError(f"Unable to resolve FHIR host {hostname!r}: {exc}") from exc
        for info in infos:
            resolved_ip = info[4][0]
            if is_disallowed_ip(resolved_ip):
                raise ValueError(
                    f"FHIR host {hostname!r} resolved to blocked private/internal IP {resolved_ip}."
                )

    clean_path = parsed.path.rstrip("/")
    netloc = f"{hostname}:{parsed.port}" if parsed.port else hostname
    return f"https://{netloc}{clean_path}"


def validate_same_host_fhir_resource_url(
    resource_url: str,
    validated_base_url: str,
    *,
    allowed_hosts: set[str] | None = None,
) -> str:
    """
    Validate an attachment/resource URL from a FHIR payload so untrusted FHIR
    records cannot redirect outbound requests to internal metadata or third-party hosts.
    """
    parsed_res = urlsplit(resource_url.strip())
    parsed_base = urlsplit(validated_base_url)

    if parsed_res.scheme.lower() != "https":
        raise ValueError("FHIR attachment URL must use https://.")
    if parsed_res.username or parsed_res.password:
        raise ValueError("FHIR attachment URL must not contain embedded credentials.")

    res_host = (parsed_res.hostname or "").strip().lower()
    base_host = (parsed_base.hostname or "").strip().lower()
    if not res_host or res_host != base_host:
        raise ValueError(
            f"FHIR attachment host {res_host!r} does not match validated FHIR host {base_host!r}."
        )

    # Confirm base host itself passes allowlist validation
    validate_fhir_base_url(f"https://{res_host}", allowed_hosts=allowed_hosts)
    return resource_url.strip()


def should_forward_fhir_token(
    fhir_url: str,
    *,
    allowed_hosts: set[str] | None = None,
    authenticated_hosts: set[str] | None = None,
) -> bool:
    """
    Return True ONLY when fhir_url targets an allowlisted, non-public host that
    is explicitly configured in AUTHENTICATED_FHIR_HOSTS.
    Never forwards tokens to hapi.fhir.org.
    """
    parsed = urlsplit(fhir_url.strip())
    if parsed.scheme.lower() != "https":
        return False
    hostname = (parsed.hostname or "").strip().lower()
    if not hostname or hostname in PUBLIC_UNAUTHENTICATED_FHIR_HOSTS:
        return False

    eff_allowed = (
        {h.lower() for h in allowed_hosts}
        if allowed_hosts is not None
        else get_allowed_fhir_hosts()
    )
    eff_auth = (
        ({h.lower() for h in authenticated_hosts} - PUBLIC_UNAUTHENTICATED_FHIR_HOSTS)
        if authenticated_hosts is not None
        else get_authenticated_fhir_hosts()
    )
    return hostname in eff_allowed and hostname in eff_auth


def get_allowed_cors_origins() -> list[str]:
    """Return explicit CORS origins (wildcard '*' is forbidden)."""
    raw = os.getenv("FIRE_ALLOWED_ORIGINS")
    if not raw or not raw.strip():
        return list(DEFAULT_ALLOWED_ORIGINS)
    origins = [o.strip() for o in raw.split(",") if o.strip()]
    if "*" in origins:
        raise ValueError("Wildcard '*' is not permitted in FIRE_ALLOWED_ORIGINS.")
    return origins


def get_allowed_mcp_hosts() -> list[str]:
    raw = os.getenv("FIRE_MCP_ALLOWED_HOSTS")
    if not raw or not raw.strip():
        return list(DEFAULT_MCP_ALLOWED_HOSTS)
    hosts = [h.strip() for h in raw.split(",") if h.strip()]
    if "*" in hosts:
        raise ValueError("Wildcard '*' is not permitted in FIRE_MCP_ALLOWED_HOSTS.")
    return hosts


def get_allowed_mcp_origins() -> list[str]:
    raw = os.getenv("FIRE_MCP_ALLOWED_ORIGINS")
    if not raw or not raw.strip():
        return list(DEFAULT_MCP_ALLOWED_ORIGINS)
    origins = [o.strip() for o in raw.split(",") if o.strip()]
    if "*" in origins:
        raise ValueError("Wildcard '*' is not permitted in FIRE_MCP_ALLOWED_ORIGINS.")
    return origins
