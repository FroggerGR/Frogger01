"""Cross-platform Wi-Fi / LAN access control, discovery, and PIN pairing for Frogger."""

from __future__ import annotations

import hashlib
import hmac
import ipaddress
import platform
import secrets
import socket
from typing import Any

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.types import ASGIApp

from frogger_backend.core.config import FroggerConfig
from frogger_backend.core.logging import get_logger

logger = get_logger("frogger.lan")

LAN_COOKIE_NAME = "frogger_lan_session"


def is_loopback_host(host: str | None) -> bool:
    """Return True if the peer IP is loopback (127.0.0.0/8, ::1, localhost, or testclient)."""
    if not host:
        return True
    clean = host.strip().lower()
    if clean in {"localhost", "testclient"}:
        return True
    # Strip IPv6 zone ID or IPv4-mapped prefix
    if clean.startswith("::ffff:"):
        clean = clean[7:]
    if "%" in clean:
        clean = clean.split("%", 1)[0]
    try:
        return ipaddress.ip_address(clean).is_loopback
    except ValueError:
        return False


def get_lan_ipv4_addresses() -> list[str]:
    """Enumerate active non-loopback IPv4 addresses on this machine, primary route first."""
    found: list[str] = []

    def _add(ip: str) -> None:
        try:
            addr = ipaddress.ip_address(ip)
        except ValueError:
            return
        if addr.version != 4 or addr.is_loopback or addr.is_link_local or addr.is_unspecified:
            return
        s = str(addr)
        if s not in found:
            found.append(s)

    # 1. Primary outbound interface via UDP connect (no packets actually sent)
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.settimeout(0.2)
            sock.connect(("8.8.8.8", 80))
            _add(sock.getsockname()[0])
    except OSError:
        pass

    # 2. All active network interfaces via psutil when available
    try:
        import psutil

        for addrs in psutil.net_if_addrs().values():
            for snic in addrs:
                if snic.family == socket.AF_INET and snic.address:
                    _add(snic.address)
    except Exception:
        pass

    # 3. Hostname resolution fallback
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            _add(info[4][0])
    except OSError:
        pass

    return found


class LanAccessManager:
    """Manages opt-in Wi-Fi/LAN access, 6-digit PIN pairing, and optional mDNS advertisement."""

    def __init__(self, store: Any, config: FroggerConfig) -> None:
        self._store = store
        self._config = config
        self._zeroconf: Any = None
        self._service_info: Any = None
        self._active_port: int = config.port
        self._active_scheme: str = "http"

        # Ensure PIN and HMAC secret exist in SQLite settings
        if not str(self._store.get_setting("lan_pin", "") or "").strip():
            self._store.set_setting("lan_pin", self._generate_pin())
        if not str(self._store.get_setting("lan_session_secret", "") or "").strip():
            self._store.set_setting("lan_session_secret", secrets.token_hex(32))

        # On Orange Pi appliance (is_sbc=True), LAN access is enabled by default;
        # on PC desktop, default is OFF unless FROGGER_ALLOW_LAN=1 or user enables it.
        if self._store.get_setting("lan_enabled", None) is None:
            default_lan = bool(config.allow_lan or config.is_sbc)
            self._store.set_setting("lan_enabled", default_lan)
        if self._store.get_setting("lan_require_pin", None) is None:
            self._store.set_setting("lan_require_pin", not config.is_sbc)

    @staticmethod
    def _generate_pin() -> str:
        return f"{secrets.randbelow(1_000_000):06d}"

    def is_lan_enabled(self) -> bool:
        if self._config.allow_lan:
            return True
        return bool(self._store.get_setting("lan_enabled", False))

    def require_pin(self) -> bool:
        return bool(self._store.get_setting("lan_require_pin", True))

    def get_pin(self) -> str:
        pin = str(self._store.get_setting("lan_pin", "") or "").strip()
        if not pin:
            pin = self._generate_pin()
            self._store.set_setting("lan_pin", pin)
        return pin

    def _get_secret(self) -> bytes:
        sec = str(self._store.get_setting("lan_session_secret", "") or "").strip()
        if not sec:
            sec = secrets.token_hex(32)
            self._store.set_setting("lan_session_secret", sec)
        return sec.encode("utf-8")

    def issue_session_token(self) -> str:
        pin_digest = hashlib.sha256(self.get_pin().encode("utf-8")).hexdigest()[:16]
        sig = hmac.new(self._get_secret(), pin_digest.encode("utf-8"), hashlib.sha256).hexdigest()
        return f"{pin_digest}.{sig}"

    def verify_session_token(self, token: str | None) -> bool:
        if not token or "." not in token:
            return False
        expected = self.issue_session_token()
        return hmac.compare_digest(token.strip(), expected)

    def verify_pin(self, candidate: str) -> bool:
        clean = "".join(ch for ch in str(candidate or "") if ch.isdigit())
        if not clean:
            return False
        return hmac.compare_digest(clean, self.get_pin())

    def set_runtime_endpoint(self, *, port: int, scheme: str = "http") -> None:
        self._active_port = int(port)
        self._active_scheme = scheme

    def configure(
        self,
        *,
        lan_enabled: bool | None = None,
        require_pin: bool | None = None,
        regenerate_pin: bool = False,
    ) -> dict[str, Any]:
        if lan_enabled is not None:
            self._store.set_setting("lan_enabled", bool(lan_enabled))
        if require_pin is not None:
            self._store.set_setting("lan_require_pin", bool(require_pin))
        if regenerate_pin:
            self._store.set_setting("lan_pin", self._generate_pin())
            self._store.set_setting("lan_session_secret", secrets.token_hex(32))

        if self.is_lan_enabled():
            self.start_mdns()
        else:
            self.stop_mdns()
        return self.get_status(include_pin=True)

    def get_urls(self) -> list[str]:
        port = self._active_port
        scheme = self._active_scheme
        suffix = "" if (scheme == "http" and port == 80) or (scheme == "https" and port == 443) else f":{port}"
        urls = [f"{scheme}://{ip}{suffix}" for ip in get_lan_ipv4_addresses()]
        host = (platform.node() or "frogger").split(".")[0].lower()
        if host:
            mdns_url = f"{scheme}://{host}.local{suffix}"
            if mdns_url not in urls:
                urls.append(mdns_url)
        return urls

    def get_status(self, *, include_pin: bool = False) -> dict[str, Any]:
        ips = get_lan_ipv4_addresses()
        urls = self.get_urls()
        data: dict[str, Any] = {
            "lan_enabled": self.is_lan_enabled(),
            "require_pin": self.require_pin(),
            "bind_host": self._config.bind_host,
            "port": self._active_port,
            "scheme": self._active_scheme,
            "ips": ips,
            "urls": urls,
            "primary_url": urls[0] if urls else f"http://127.0.0.1:{self._active_port}",
            "mdns_active": self._zeroconf is not None,
            "desktop_mode": self._config.desktop_mode,
        }
        if include_pin:
            data["pin"] = self.get_pin()
        return data

    def start_mdns(self) -> bool:
        """Optionally advertise Frogger on the local Wi-Fi/LAN via Zeroconf if installed."""
        if self._zeroconf is not None:
            return True
        ips = get_lan_ipv4_addresses()
        if not ips:
            return False
        try:
            from zeroconf import ServiceInfo, Zeroconf  # type: ignore[import-not-found]
        except ImportError:
            return False

        try:
            host_label = (platform.node() or "frogger").split(".")[0].lower()
            svc_type = "_https._tcp.local." if self._active_scheme == "https" else "_http._tcp.local."
            info = ServiceInfo(
                svc_type,
                f"Frogger AI ({host_label}).{svc_type}",
                addresses=[socket.inet_aton(ip) for ip in ips],
                port=self._active_port,
                properties={"app": "frogger", "version": "0.6"},
                server=f"{host_label}.local.",
            )
            zc = Zeroconf()
            zc.register_service(info)
            self._zeroconf = zc
            self._service_info = info
            logger.info("mdns_registered", service=svc_type, port=self._active_port, ips=ips)
            return True
        except Exception as exc:
            logger.debug("mdns_register_skipped", error=str(exc))
            return False

    def stop_mdns(self) -> None:
        if self._zeroconf is not None:
            try:
                if self._service_info is not None:
                    self._zeroconf.unregister_service(self._service_info)
                self._zeroconf.close()
            except Exception:
                pass
            finally:
                self._zeroconf = None
                self._service_info = None

    def is_request_authorized(self, client_host: str | None, *, cookie_token: str | None, bearer: str | None) -> tuple[bool, int, str]:
        """Return (allowed, http_status, reason)."""
        if is_loopback_host(client_host):
            return True, 200, "loopback"
        if not self.is_lan_enabled():
            return False, 403, "Wi-Fi / LAN access is disabled on this Frogger host."
        if not self.require_pin():
            return True, 200, "lan_open"
        if self.verify_session_token(cookie_token) or self.verify_session_token(bearer):
            return True, 200, "paired"
        return False, 401, "Pairing PIN required to access Frogger over Wi-Fi."


_LAN_PUBLIC_PATHS = frozenset({
    "/",
    "/manifest.webmanifest",
    "/ca.crt",
    "/api/v1/health",
    "/api/v1/system/lan/status",
    "/api/v1/system/lan/pair",
})


class LanGateMiddleware(BaseHTTPMiddleware):
    """Protects non-loopback LAN clients with instant enable/disable + optional PIN pairing."""

    def __init__(self, app: ASGIApp, lan_manager: LanAccessManager) -> None:
        super().__init__(app)
        self._lan = lan_manager

    async def dispatch(self, request: Request, call_next: Any) -> Response:
        client_host = request.client.host if request.client else None
        if is_loopback_host(client_host):
            return await call_next(request)

        path = request.url.path
        if not self._lan.is_lan_enabled():
            if path.startswith("/api/"):
                return JSONResponse(
                    status_code=403,
                    content={"detail": "Wi-Fi / LAN access is disabled on this Frogger host.", "lan_disabled": True},
                )
            return Response(
                content="Frogger Wi-Fi / LAN access is disabled on this host. Enable it in Settings -> Wi-Fi & Devices.",
                status_code=403,
                media_type="text/plain",
            )

        if path in _LAN_PUBLIC_PATHS or path.startswith("/assets/"):
            return await call_next(request)

        cookie_tok = request.cookies.get(LAN_COOKIE_NAME)
        auth_hdr = request.headers.get("authorization", "")
        bearer = auth_hdr[7:].strip() if auth_hdr.lower().startswith("bearer ") else None
        allowed, status, reason = self._lan.is_request_authorized(
            client_host,
            cookie_token=cookie_tok,
            bearer=bearer,
        )
        if not allowed:
            return JSONResponse(
                status_code=status,
                content={"detail": reason, "lan_pairing_required": status == 401},
            )
        return await call_next(request)
