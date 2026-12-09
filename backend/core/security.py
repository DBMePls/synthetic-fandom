from __future__ import annotations

import hashlib
import hmac
import ipaddress
import os
import secrets
import time
from collections.abc import Sequence
from dataclasses import dataclass

IPNetwork = ipaddress.IPv4Network | ipaddress.IPv6Network

LOOPBACK_HOSTS: frozenset[str] = frozenset({"127.0.0.1", "localhost", "::1"})


def is_loopback_host(host: str) -> bool:
    return host.strip().lower() in LOOPBACK_HOSTS


def parse_allowed_networks(raw: str) -> tuple[IPNetwork, ...]:
    """Parse comma-separated IP addresses or CIDR ranges into strict network objects."""
    cleaned = raw.strip()
    if not cleaned:
        return ()
    nets: list[IPNetwork] = []
    for part in cleaned.split(","):
        item = part.strip()
        if not item:
            continue
        try:
            nets.append(ipaddress.ip_network(item, strict=False))
        except ValueError as exc:
            raise ValueError(
                f"Invalid IP or CIDR entry in FANDOM_SIM_ALLOWED_IPS: {item!r}"
            ) from exc
    return tuple(nets)


def parse_cors_origins(raw: str) -> tuple[str, ...]:
    cleaned = raw.strip()
    if not cleaned:
        return ()
    return tuple(p.strip().rstrip("/") for p in cleaned.split(",") if p.strip())


@dataclass(frozen=True)
class AccessSecurityConfig:
    host: str = "127.0.0.1"
    port: int = 8000
    allowed_networks: tuple[IPNetwork, ...] = ()
    access_password: str = ""
    cors_origins: tuple[str, ...] = ()
    cookie_name: str = "fandom_sim_session"
    session_ttl_seconds: int = 14 * 24 * 3600
    session_secret_override: str = ""

    @classmethod
    def from_env(cls) -> AccessSecurityConfig:
        host = os.environ.get("FANDOM_SIM_HOST", "127.0.0.1").strip() or "127.0.0.1"
        raw_port = os.environ.get("FANDOM_SIM_PORT", "8000").strip()
        port = int(raw_port) if raw_port else 8000
        allowed_networks = parse_allowed_networks(
            os.environ.get("FANDOM_SIM_ALLOWED_IPS", "")
        )
        access_password = os.environ.get("FANDOM_SIM_ACCESS_PASSWORD", "").strip()
        cors_origins = parse_cors_origins(os.environ.get("FANDOM_SIM_CORS_ORIGINS", ""))
        session_secret_override = os.environ.get("FANDOM_SIM_SESSION_SECRET", "").strip()
        return cls(
            host=host,
            port=port,
            allowed_networks=allowed_networks,
            access_password=access_password,
            cors_origins=cors_origins,
            session_secret_override=session_secret_override,
        )

    @property
    def session_secret(self) -> bytes:
        material = self.session_secret_override or self.access_password
        return hmac.new(
            material.encode("utf-8"),
            b"fandom-sim-session-v1",
            hashlib.sha256,
        ).digest()


def validate_bind_security(config: AccessSecurityConfig) -> None:
    """Fail safe if binding beyond loopback with neither IP allowlist nor password protection."""
    if (
        not is_loopback_host(config.host)
        and not config.allowed_networks
        and not config.access_password
    ):
        raise RuntimeError(
            f"Refusing to bind to non-loopback host {config.host!r} without access protection. "
            "Set FANDOM_SIM_ALLOWED_IPS (CIDR allowlist) and/or FANDOM_SIM_ACCESS_PASSWORD "
            "before exposing the server beyond localhost."
        )


def is_ip_allowed(client_ip: str, allowed_networks: Sequence[IPNetwork]) -> bool:
    if not allowed_networks:
        return True
    cleaned = (client_ip or "").strip()
    if not cleaned:
        return False
    try:
        addr = ipaddress.ip_address(cleaned)
    except ValueError:
        return False
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
        addr = addr.ipv4_mapped
    return any(addr in net for net in allowed_networks)


def issue_session_token(
    config: AccessSecurityConfig,
    *,
    now: float | None = None,
) -> str:
    cur = time.time() if now is None else now
    exp = int(cur) + max(60, config.session_ttl_seconds)
    nonce = secrets.token_urlsafe(16)
    payload = f"{exp}.{nonce}"
    sig = hmac.new(
        config.session_secret, payload.encode("utf-8"), hashlib.sha256
    ).hexdigest()
    return f"{payload}.{sig}"


def verify_session_token(
    config: AccessSecurityConfig,
    token: str,
    *,
    now: float | None = None,
) -> bool:
    if not config.access_password or not token:
        return False
    parts = token.strip().split(".")
    if len(parts) != 3:
        return False
    exp_str, nonce, sig = parts
    try:
        exp = int(exp_str)
    except ValueError:
        return False
    cur = time.time() if now is None else now
    if exp <= cur:
        return False
    payload = f"{exp_str}.{nonce}"
    expected = hmac.new(
        config.session_secret, payload.encode("utf-8"), hashlib.sha256
    ).hexdigest()
    return hmac.compare_digest(sig, expected)


def verify_bearer_header(
    config: AccessSecurityConfig,
    auth_header: str,
    *,
    now: float | None = None,
) -> bool:
    if not config.access_password or not auth_header:
        return False
    raw = auth_header.strip()
    if not raw.lower().startswith("bearer "):
        return False
    token = raw[7:].strip()
    if not token:
        return False
    if hmac.compare_digest(token, config.access_password):
        return True
    return verify_session_token(config, token, now=now)
