"""Il poco che i connettori HTTP hanno in comune: un client che aspetta e riprova quando il sistema dice «piano»."""

import asyncio
from pathlib import PurePosixPath

import httpx

DOC_SUFFIXES = {".md", ".markdown", ".txt"}


class Api:
    def __init__(self, url: str, headers: dict | None = None, transport: httpx.AsyncBaseTransport | None = None, **kw):
        self.url = url.rstrip("/")
        self._http = httpx.AsyncClient(base_url=self.url, timeout=60, transport=transport, headers=headers or {},
                                       follow_redirects=True, **kw)

    async def request(self, method: str, path: str, **kw) -> httpx.Response:
        for attempt in range(6):
            r = await self._http.request(method, path, **kw)
            if r.status_code != 429 and not (r.status_code == 403 and r.headers.get("x-ratelimit-remaining") == "0"):
                r.raise_for_status()
                return r
            await asyncio.sleep(min(60, float(r.headers.get("retry-after") or 5 * 2 ** attempt)))
        r.raise_for_status()
        return r

    async def get(self, path: str, /, **params):
        return (await self.request("GET", path, params={k: v for k, v in params.items() if v is not None})).json()

    async def text(self, path: str, headers: dict | None = None, /, **params) -> str:
        return (await self.request("GET", path, params=params, headers=headers)).text

    async def post(self, path: str, body: dict):
        return (await self.request("POST", path, json=body)).json()

    async def close(self) -> None:
        await self._http.aclose()


def is_doc(path: str, prefix: str = "") -> bool:
    p = PurePosixPath(path)
    return (p.suffix.lower() in DOC_SUFFIXES and path.startswith(prefix)
            and not any(part.startswith(".") for part in p.parts))


def title_of(text: str, fallback: str) -> str:
    """Il primo titolo markdown, o il nome del file."""
    return next((line.lstrip("# ").strip() for line in text.splitlines() if line.startswith("# ")), fallback)


def folder_of(path: str) -> str:
    return PurePosixPath(path).parent.as_posix().strip(".")
