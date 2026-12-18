"""Cross-platform Wi-Fi / LAN access control, discovery, and PIN pairing for Frogger."""

from __future__ import annotations

import hashlib
import hmac
import importlib
import ipaddress
import json
import platform
import secrets
import shutil
import socket
import subprocess
from typing import Any

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.types import ASGIApp

from frogger_backend.core.config import FroggerConfig
from frogger_backend.core.logging import get_logger

logger = get_logger("frogger.lan")

LAN_COOKIE_NAME = "frogger_lan_session"
VALID_VPN_PROVIDERS: frozenset[str] = frozenset({"auto", "tailscale", "wireguard"})
_TAILSCALE_CGNAT = ipaddress.IPv4Network("100.64.0.0/10")


def _parse_client_ip(host: str | None) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    if not host:
        return None
    clean = host.strip().lower()
    if clean in {"localhost", "testclient"}:
        return None
    if clean.startswith("::ffff:"):
        clean = clean[7:]
    if "%" in clean:
        clean = clean.split("%", 1)[0]
    try:
        return ipaddress.ip_address(clean)
    except ValueError:
        return None


def is_loopback_host(host: str | None) -> bool:
    """Return True if the peer IP is loopback (127.0.0.0/8, ::1, localhost, or testclient)."""
    if not host:
        return True
    clean = host.strip().lower()
    if clean in {"localhost", "testclient"}:
        return True
    addr = _parse_client_ip(host)
    return bool(addr.is_loopback) if addr is not None else False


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
        psutil: Any = importlib.import_module("psutil")

        for addrs in psutil.net_if_addrs().values():
            for snic in addrs:
                if snic.family == socket.AF_INET and snic.address:
                    _add(snic.address)
    except Exception:
        pass

    # 3. Hostname resolution fallback
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            _add(str(info[4][0]))
    except OSError:
        pass

    return found


def _is_wireguard_ifname(ifname: str) -> bool:
    lower = ifname.strip().lower()
    return lower.startswith("wg") or "wireguard" in lower


def _is_tailscale_ifname(ifname: str) -> bool:
    lower = ifname.strip().lower()
    return "tailscale" in lower


def _get_wireguard_networks() -> list[ipaddress.IPv4Network]:
    """Return active IPv4 subnets bound to WireGuard (wg*) interfaces via psutil."""
    networks: list[ipaddress.IPv4Network] = []
    try:
        psutil: Any = importlib.import_module("psutil")

        for ifname, addrs in psutil.net_if_addrs().items():
            if not _is_wireguard_ifname(ifname):
                continue
            for snic in addrs:
                if snic.family != socket.AF_INET or not snic.address:
                    continue
                try:
                    addr = ipaddress.IPv4Address(snic.address)
                    if addr.is_loopback or addr.is_link_local or addr.is_unspecified:
                        continue
                    mask = snic.netmask or "255.255.255.0"
                    net = ipaddress.IPv4Network(f"{addr}/{mask}", strict=False)
                    if net not in networks:
                        networks.append(net)
                except ValueError:
                    continue
    except Exception:
        pass
    return networks


def get_vpn_addresses() -> dict[str, Any]:
    """Detect Tailscale (100.64.0.0/10 CGNAT / tailscale0 / MagicDNS) and WireGuard (wg*) addresses."""
    tailscale_ips: list[str] = []
    wg_ips: list[str] = []
    wg_interfaces: list[str] = []
    wg_subnets: list[str] = []
    magic_dns: str | None = None

    def _append_unique(target: list[str], ip_str: str) -> None:
        if ip_str and ip_str not in target:
            target.append(ip_str)

    try:
        psutil: Any = importlib.import_module("psutil")

        for ifname, addrs in psutil.net_if_addrs().items():
            is_ts_if = _is_tailscale_ifname(ifname)
            is_wg_if = _is_wireguard_ifname(ifname)
            for snic in addrs:
                if snic.family != socket.AF_INET or not snic.address:
                    continue
                try:
                    addr = ipaddress.IPv4Address(snic.address)
                except ValueError:
                    continue
                if addr.is_loopback or addr.is_link_local or addr.is_unspecified:
                    continue
                ip_str = str(addr)
                if is_ts_if or addr in _TAILSCALE_CGNAT:
                    _append_unique(tailscale_ips, ip_str)
                if is_wg_if:
                    _append_unique(wg_ips, ip_str)
                    if ifname not in wg_interfaces:
                        wg_interfaces.append(ifname)
                    try:
                        mask = snic.netmask or "255.255.255.0"
                        net_str = str(ipaddress.IPv4Network(f"{addr}/{mask}", strict=False))
                        if net_str not in wg_subnets:
                            wg_subnets.append(net_str)
                    except ValueError:
                        pass
    except Exception:
        pass

    tailscale_bin = shutil.which("tailscale")
    if tailscale_bin:
        try:
            proc = subprocess.run(
                [tailscale_bin, "status", "--json"],
                capture_output=True,
                text=True,
                timeout=1.5,
                check=False,
            )
            if proc.returncode == 0 and proc.stdout.strip():
                status_data = json.loads(proc.stdout)
                self_node = status_data.get("Self")
                if isinstance(self_node, dict):
                    raw_dns = str(self_node.get("DNSName") or "").strip().rstrip(".")
                    if raw_dns:
                        magic_dns = raw_dns
                    for raw_ip in self_node.get("TailscaleIPs") or []:
                        try:
                            ip_obj = ipaddress.ip_address(str(raw_ip).strip())
                            if ip_obj.version == 4 and not ip_obj.is_loopback:
                                _append_unique(tailscale_ips, str(ip_obj))
                        except ValueError:
                            continue
        except Exception:
            pass

    wg_bin = shutil.which("wg")
    all_ips = list(dict.fromkeys([*tailscale_ips, *wg_ips]))
    if tailscale_ips and wg_ips:
        detected = "both"
    elif tailscale_ips:
        detected = "tailscale"
    elif wg_ips:
        detected = "wireguard"
    else:
        detected = "none"

    return {
        "tailscale": {
            "available": bool(tailscale_bin or tailscale_ips or magic_dns),
            "connected": bool(tailscale_ips),
            "ips": tailscale_ips,
            "magic_dns": magic_dns,
        },
        "wireguard": {
            "available": bool(wg_bin or wg_ips or wg_interfaces),
            "connected": bool(wg_ips),
            "ips": wg_ips,
            "interfaces": wg_interfaces,
            "subnets": wg_subnets,
        },
        "ips": all_ips,
        "provider_detected": detected,
    }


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
        if self._store.get_setting("vpn_continuity_enabled", None) is None:
            self._store.set_setting("vpn_continuity_enabled", False)
        if self._store.get_setting("vpn_provider", None) is None:
            self._store.set_setting("vpn_provider", "auto")
        if self._store.get_setting("vpn_require_pin", None) is None:
            self._store.set_setting("vpn_require_pin", True)

    @staticmethod
    def _generate_pin() -> str:
        return f"{secrets.randbelow(1_000_000):06d}"

    def is_lan_enabled(self) -> bool:
        if self._config.allow_lan:
            return True
        return bool(self._store.get_setting("lan_enabled", False))

    def require_pin(self) -> bool:
        return bool(self._store.get_setting("lan_require_pin", True))

    def is_vpn_enabled(self) -> bool:
        return bool(self._store.get_setting("vpn_continuity_enabled", False))

    def get_vpn_provider(self) -> str:
        raw = str(self._store.get_setting("vpn_provider", "auto") or "auto").strip().lower()
        return raw if raw in VALID_VPN_PROVIDERS else "auto"

    def vpn_require_pin(self) -> bool:
        return bool(self._store.get_setting("vpn_require_pin", True))

    def get_vpn_addresses(self) -> dict[str, Any]:
        return get_vpn_addresses()

    def is_vpn_peer(self, client_host: str | None) -> bool:
        """Return True if client_host belongs to Tailscale CGNAT (100.64.0.0/10) or an active WireGuard subnet."""
        addr = _parse_client_ip(client_host)
        if addr is None or addr.is_loopback or addr.version != 4:
            return False
        if addr in _TAILSCALE_CGNAT:
            return True
        return any(addr in net for net in _get_wireguard_networks())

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

    def configure_vpn(
        self,
        *,
        enabled: bool | None = None,
        provider: str | None = None,
        require_pin: bool | None = None,
    ) -> dict[str, Any]:
        if enabled is not None:
            self._store.set_setting("vpn_continuity_enabled", bool(enabled))
        if provider is not None:
            clean_provider = str(provider).strip().lower()
            if clean_provider not in VALID_VPN_PROVIDERS:
                raise ValueError(f"Unsupported VPN provider '{provider}'. Expected one of {sorted(VALID_VPN_PROVIDERS)}.")
            self._store.set_setting("vpn_provider", clean_provider)
        if require_pin is not None:
            self._store.set_setting("vpn_require_pin", bool(require_pin))
        return self.get_vpn_status()

    def _endpoint_suffix(self) -> str:
        port = self._active_port
        scheme = self._active_scheme
        return "" if (scheme == "http" and port == 80) or (scheme == "https" and port == 443) else f":{port}"

    def get_vpn_urls(self, vpn_info: dict[str, Any] | None = None) -> list[str]:
        info = vpn_info if vpn_info is not None else self.get_vpn_addresses()
        provider = self.get_vpn_provider()
        scheme = self._active_scheme
        suffix = self._endpoint_suffix()
        urls: list[str] = []

        def _add_url(host: str | None) -> None:
            if not host:
                return
            u = f"{scheme}://{host}{suffix}"
            if u not in urls:
                urls.append(u)

        ts = info.get("tailscale") or {}
        wg = info.get("wireguard") or {}
        if provider in {"auto", "tailscale"}:
            _add_url(ts.get("magic_dns"))
            for ip in ts.get("ips") or []:
                _add_url(ip)
        if provider in {"auto", "wireguard"}:
            for ip in wg.get("ips") or []:
                _add_url(ip)
        return urls

    def get_vpn_status(self) -> dict[str, Any]:
        info = self.get_vpn_addresses()
        urls = self.get_vpn_urls(info)
        return {
            "enabled": self.is_vpn_enabled(),
            "vpn_continuity_enabled": self.is_vpn_enabled(),
            "provider": self.get_vpn_provider(),
            "vpn_provider": self.get_vpn_provider(),
            "require_pin": self.vpn_require_pin(),
            "vpn_require_pin": self.vpn_require_pin(),
            "urls": urls,
            "primary_url": urls[0] if urls else None,
            **info,
        }

    def get_urls(self) -> list[str]:
        scheme = self._active_scheme
        suffix = self._endpoint_suffix()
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
        vpn_status = self.get_vpn_status()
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
            "vpn": vpn_status,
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
            zc_mod: Any = importlib.import_module("zeroconf")
            ServiceInfo = zc_mod.ServiceInfo
            Zeroconf = zc_mod.Zeroconf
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
        if self.is_vpn_peer(client_host):
            if not self.is_vpn_enabled():
                return False, 403, "VPN / Tailscale continuity is disabled on this Frogger host."
            if not self.vpn_require_pin():
                return True, 200, "vpn_open"
            if self.verify_session_token(cookie_token) or self.verify_session_token(bearer):
                return True, 200, "vpn_paired"
            return False, 401, "Pairing PIN required to access Frogger over VPN."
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
        if self._lan.is_vpn_peer(client_host):
            if not self._lan.is_vpn_enabled():
                if path.startswith("/api/"):
                    return JSONResponse(
                        status_code=403,
                        content={"detail": "VPN / Tailscale continuity is disabled on this Frogger host.", "vpn_disabled": True},
                    )
                return Response(
                    content="Frogger VPN / Tailscale continuity is disabled on this host. Enable it in Settings -> Wi-Fi & Devices.",
                    status_code=403,
                    media_type="text/plain",
                )
        elif not self._lan.is_lan_enabled():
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
