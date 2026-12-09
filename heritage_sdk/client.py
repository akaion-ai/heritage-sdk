"""Il client della porta pubblica di Heritage (contratto 1): /api/v1/port, con una chiave `hrt_`."""

import asyncio
import hashlib
import hmac
import time

import httpx

from heritage_sdk.facts import Fact

MAX_FACTS = 500


class HeritageError(Exception):
    def __init__(self, status: int, detail: str):
        super().__init__(f"Heritage {status}: {detail}")
        self.status, self.detail = status, detail


class Heritage:
    """`async with Heritage(url, key) as h:` — `url` è l'indirizzo del server (cloud o in azienda), senza /api."""

    def __init__(self, url: str, key: str, *, transport: httpx.AsyncBaseTransport | None = None, timeout: float = 60,
                 retries: int = 4):
        self._http = httpx.AsyncClient(base_url=url.rstrip("/") + "/api/v1", transport=transport, timeout=timeout,
                                       headers={"Authorization": f"Bearer {key}", "User-Agent": "heritage-sdk/0.1"})
        self._retries = retries

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_):
        await self._http.aclose()

    async def _call(self, method: str, path: str, **kw):
        for attempt in range(self._retries + 1):
            try:
                r = await self._http.request(method, path, **kw)
            except httpx.TransportError:
                if attempt == self._retries:
                    raise
            else:
                # 429 e 5xx passano da soli; riprovare è sicuro perché l'ingresso è idempotente
                if r.status_code not in (429, 502, 503, 504) or attempt == self._retries:
                    if r.is_success:
                        return r.json()
                    try:
                        detail = r.json().get("detail", r.text)
                    except ValueError:
                        detail = r.text
                    raise HeritageError(r.status_code, str(detail))
            await asyncio.sleep(min(30, 2 ** attempt))

    async def whoami(self) -> dict:
        """L'azienda della chiave, il suo permesso, i fatti e gli eventi che questo server conosce."""
        return await self._call("GET", "/port")

    async def send(self, source: str, facts: list[Fact | dict], *, cursor: str | None = None, source_name: str = "",
                   read_documents: bool = False) -> dict:
        """Fa entrare un lotto (al massimo 500 fatti). Il cursore si salva insieme al lotto, o niente."""
        wire = [f.wire() if isinstance(f, Fact) else f for f in facts]
        return await self._call("POST", "/port/facts", json={
            "source": source, "source_name": source_name, "facts": wire, "cursor": cursor,
            "read_documents": read_documents})

    async def cursor(self, source: str) -> str | None:
        return (await self._call("GET", f"/port/sources/{source}"))["cursor"]

    async def map(self) -> dict:
        """La Mappa Heritage dell'azienda (luoghi, flussi, persone, saperi)."""
        return await self._call("GET", "/port/map")

    async def search(self, q: str) -> dict:
        return await self._call("GET", "/port/cards", params={"q": q})

    async def events(self, after: int = 0, limit: int = 100) -> list[dict]:
        """Gli eventi dopo `after`, in ordine: tieni l'ultimo `id` e riparti da lì."""
        return await self._call("GET", "/port/events", params={"after": after, "limit": limit})


def verify_signature(secret: str, header: str, body: bytes, tolerance: int = 300, now: float | None = None) -> bool:
    """Controlla `X-Heritage-Signature` di un webhook: firma giusta e non più vecchia di `tolerance` secondi."""
    try:
        parts = dict(p.split("=", 1) for p in header.split(","))
        ts = int(parts["t"])
    except (KeyError, ValueError):
        return False
    expected = hmac.new(secret.encode(), f"{ts}.".encode() + body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, parts.get("v1", "")) and abs((now or time.time()) - ts) <= tolerance
