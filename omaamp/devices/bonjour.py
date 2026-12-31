"""mDNS speakers on a Mac, which has no Avahi: the same list and the same callbacks, from python-zeroconf."""

from __future__ import annotations

import logging
from concurrent.futures import ThreadPoolExecutor

from gi.repository import GLib

from .base import MdnsService

log = logging.getLogger(__name__)
RESOLVE_MS = 3000


def service(stype: str, full_name: str, info) -> MdnsService | None:
    """zeroconf's ServiceInfo -> MdnsService in the shape Avahi gives; None without an IPv4 address."""
    address = next((a for a in info.parsed_addresses() if ":" not in a), "")
    if not address:
        return None
    txt = {k.decode("utf-8", "replace"): (v or b"").decode("utf-8", "replace") for k, v in info.properties.items()}
    return MdnsService(name=full_name.removesuffix(f".{stype}.local."), type=stype,
                       host=(info.server or "").rstrip("."), address=address, port=int(info.port or 0), txt=txt)


class BonjourBrowser:
    def __init__(self, types, on_change=None, factory=None):
        self.types = tuple(types)
        self.on_change = on_change or (lambda: None)
        self._factory = factory
        self._zc = None
        self._pool: ThreadPoolExecutor | None = None
        self._found: dict[tuple[str, str], MdnsService] = {}

    @property
    def services(self) -> list[MdnsService]:
        return list(self._found.values())

    def start(self) -> None:
        try:
            import zeroconf

            self._zc = (self._factory or (lambda: zeroconf.Zeroconf(ip_version=zeroconf.IPVersion.V4Only)))()
            self._pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="omaamp-bonjour")
            zeroconf.ServiceBrowser(self._zc, [f"{t}.local." for t in self.types], handlers=[self._event])
        except Exception as exc:  # noqa: BLE001 - no network, or not allowed: Spotify Connect alone
            log.info("Bonjour unavailable: %s", exc)

    def _event(self, zeroconf, service_type, name, state_change) -> None:
        """On zeroconf's thread, where nothing may wait: look the service up on one of ours."""
        stype = service_type.removesuffix(".local.")
        if state_change.name == "Removed":
            GLib.idle_add(self._gone, stype, name)
            return
        try:
            self._pool.submit(self._resolve, zeroconf, service_type, stype, name)
        except RuntimeError:
            pass  # stopped meanwhile

    def _resolve(self, zeroconf, service_type, stype, name) -> None:
        try:
            info = zeroconf.get_service_info(service_type, name, timeout=RESOLVE_MS)
            found = service(stype, name, info) if info is not None else None
        except Exception as exc:  # noqa: BLE001 - one odd record must not end the search
            log.debug("Bonjour could not resolve %s: %s", name, exc)
            return
        if found is not None:
            GLib.idle_add(self._came, name, found)

    def _came(self, name: str, found: MdnsService) -> bool:
        if self._zc is not None and self._found.get((found.type, name)) != found:
            self._found[found.type, name] = found
            self.on_change()
        return GLib.SOURCE_REMOVE

    def _gone(self, stype: str, name: str) -> bool:
        if self._found.pop((stype, name), None) is not None:
            self.on_change()
        return GLib.SOURCE_REMOVE

    def stop(self) -> None:
        zc, self._zc = self._zc, None
        if self._pool is not None:
            self._pool.shutdown(wait=False, cancel_futures=True)
        if zc is not None:
            zc.close()
