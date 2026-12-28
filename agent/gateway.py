"""Calls to outside services through the Sprites connector gateway.

The gateway knows which Sprite is calling and attaches the stored credential,
so nothing here reads, holds or sends an API key.
"""
import logging
import os
import time
from urllib.parse import urlsplit

import requests

log = logging.getLogger("lecturedeck.gateway")

# Sprites 2 first, then Sprites 1. Each address works only from its own kind of Sprite.
GATEWAYS = ("http://sprite.internal/v1/gateway", "https://api.sprites.dev/v1/gateway")
RETRY_STATUS = {429, 500, 502, 503, 504}


class GatewayError(RuntimeError):
    def __init__(self, message, status=0):
        super().__init__(message)
        self.status = status


def provider_of(connection):
    """The provider is the path segment after /gateway/ in the connection's URL."""
    parts = urlsplit(connection.get("gateway_base_url") or "").path.strip("/").split("/")
    if "gateway" in parts and parts.index("gateway") + 1 < len(parts):
        return parts[parts.index("gateway") + 1]
    return connection.get("provider") or ""


class Gateway:
    def __init__(self, base=None, session=None, sleep=time.sleep):
        self.session = session or requests.Session()
        self.sleep = sleep
        self._bases = [base] if base else [os.environ.get("GATEWAY")] if os.environ.get("GATEWAY") else GATEWAYS
        self._connections = None

    def listing(self):
        errors = []
        for base in self._bases:
            try:
                r = self.session.get(f"{base}/list", timeout=15)
                if r.ok:
                    return r.json()
                errors.append(f"{base}: HTTP {r.status_code}")
            except (requests.RequestException, ValueError) as e:
                errors.append(f"{base}: {type(e).__name__}")
        raise GatewayError("No Sprites gateway answered. Is this running inside a Sprite? " + "; ".join(errors))

    def connections(self, refresh=False):
        if self._connections is None or refresh:
            self._connections = self.listing().get("connections") or []
        return self._connections

    def base_url(self, provider):
        found = [c for c in self.connections() if provider in provider_of(c)]
        if not found:
            found = [c for c in self.connections(refresh=True) if provider in provider_of(c)]
        if not found:
            have = ", ".join(sorted({provider_of(c) for c in self.connections()})) or "none"
            raise GatewayError(f"No usable '{provider}' connector for this Sprite (usable: {have}). "
                               "Add it in the Fly.io dashboard and grant this Sprite access.")
        return found[0]["gateway_base_url"].rstrip("/")

    def request(self, method, provider, path, *, retries=3, ok=(), timeout=130, **kw):
        """Send one request. Raises GatewayError unless the status is 2xx or listed in `ok`."""
        url = self.base_url(provider) + path
        for attempt in range(retries + 1):
            last = attempt == retries
            try:
                r = self.session.request(method, url, timeout=timeout, **kw)
            except requests.RequestException as e:
                if last:
                    raise GatewayError(f"{provider} {method} {path}: {type(e).__name__}") from e
                wait, why = 2 ** (attempt + 1), type(e).__name__
            else:
                if r.ok or r.status_code in ok:
                    return r
                if last or r.status_code not in RETRY_STATUS:
                    raise GatewayError(f"{provider} {method} {path}: HTTP {r.status_code}: {r.text[:300]}",
                                       r.status_code)
                after = r.headers.get("Retry-After", "")
                why = f"HTTP {r.status_code}"
                wait = min(int(after), 60) if after.isdigit() else 4 * 2 ** attempt
            log.warning("%s call failed (%s), trying again in %ss", provider, why, wait)
            self.sleep(wait)
