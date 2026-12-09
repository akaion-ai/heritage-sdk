"""Confluence e Notion: le pagine scritte diventano `document`. Sola lettura.

Tutti e due elencano le pagine dalla più recente: appena si arriva a una pagina già vista, il giro è finito. Il cursore
è il momento in cui è partito l'ultimo giro andato fino in fondo.

Confluence Cloud (API v2) — variabili: CONFLUENCE_URL (https://azienda.atlassian.net), CONFLUENCE_USER (email),
CONFLUENCE_TOKEN (token API dell'utente); facoltativa CONFLUENCE_SPACES (chiavi degli spazi, separate da virgola).

Notion — variabili: NOTION_TOKEN (il segreto di un'integrazione interna). Escono solo le pagine che qualcuno ha
condiviso con l'integrazione: è così che in Notion si sceglie cosa far leggere.

Scritti sulla documentazione pubblica delle due API e provati contro sistemi simulati, non ancora contro uno vero.
"""

from collections.abc import AsyncIterator
from datetime import UTC, datetime

from heritage_sdk.connector import Checkpoint, Connector, env
from heritage_sdk.connectors._api import Api
from heritage_sdk.connectors.itglue import html_text
from heritage_sdk.facts import Document, Fact


def _now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S.000Z")


class Confluence(Connector):
    source, name = "confluence", "Confluence"

    def __init__(self, api: Api, spaces: list[str] | None = None):
        self.api, self.spaces = api, spaces or []

    @classmethod
    def from_env(cls, e: dict | None = None):
        api = Api(env("CONFLUENCE_URL", source=e), auth=(env("CONFLUENCE_USER", source=e), env("CONFLUENCE_TOKEN", source=e)))
        return cls(api, [s.strip() for s in env("CONFLUENCE_SPACES", "", e).split(",") if s.strip()])

    async def close(self) -> None:
        await self.api.close()

    async def pull(self, cursor: str | None) -> AsyncIterator[Fact | Checkpoint]:
        since, started = cursor or "", _now()
        space_ids = None
        if self.spaces:
            found = await self.api.get("/wiki/api/v2/spaces", keys=",".join(self.spaces), limit=250)
            space_ids = ",".join(str(s["id"]) for s in found.get("results") or [])
            if not space_ids:
                return
        page = await self.api.get("/wiki/api/v2/pages", **{"body-format": "storage", "sort": "-modified-date",
                                                           "status": "current", "limit": 100, "space-id": space_ids})
        while True:
            for p in page.get("results") or []:
                modified = (p.get("version") or {}).get("createdAt") or ""
                if since and modified <= since:
                    yield Checkpoint(started)
                    return
                text = html_text(((p.get("body") or {}).get("storage") or {}).get("value") or "")
                if text:
                    yield Document(ref=f"pages:{p['id']}", title=p.get("title") or f"Pagina {p['id']}", text=text,
                                   url=self.api.url + "/wiki" + ((p.get("_links") or {}).get("webui") or ""),
                                   folder=str(p.get("spaceId") or ""), updated_at=modified)
            nxt = (page.get("_links") or {}).get("next")
            if not nxt:
                break
            page = (await self.api.request("GET", nxt)).json()
        yield Checkpoint(started)


def _plain(rich: list[dict]) -> str:
    return "".join(x.get("plain_text", "") for x in rich or [])


_PREFIX = {"heading_1": "# ", "heading_2": "## ", "heading_3": "### ", "bulleted_list_item": "- ",
           "numbered_list_item": "1. ", "to_do": "- ", "quote": "> "}


class Notion(Connector):
    source, name = "notion", "Notion"

    def __init__(self, api: Api):
        self.api = api

    @classmethod
    def from_env(cls, e: dict | None = None):
        return cls(Api("https://api.notion.com", {"Authorization": f"Bearer {env('NOTION_TOKEN', source=e)}",
                                                  "Notion-Version": "2022-06-28"}))

    async def close(self) -> None:
        await self.api.close()

    async def _blocks(self, block_id: str, depth: int = 0) -> list[str]:
        lines, cursor = [], None
        while True:
            r = await self.api.get(f"/v1/blocks/{block_id}/children", page_size=100, start_cursor=cursor)
            for b in r.get("results") or []:
                kind = b.get("type") or ""
                text = _plain((b.get(kind) or {}).get("rich_text"))
                if text:
                    lines.append("  " * depth + _PREFIX.get(kind, "") + text)
                if b.get("has_children") and depth < 3 and kind != "child_page":  # una sottopagina esce per conto suo
                    lines += await self._blocks(b["id"], depth + 1)
            if not r.get("has_more"):
                return lines
            cursor = r.get("next_cursor")

    async def pull(self, cursor: str | None) -> AsyncIterator[Fact | Checkpoint]:
        since, started, after = cursor or "", _now(), None
        while True:
            body = {"filter": {"property": "object", "value": "page"}, "page_size": 100,
                    "sort": {"direction": "descending", "timestamp": "last_edited_time"}}
            r = await self.api.post("/v1/search", body | ({"start_cursor": after} if after else {}))
            for p in r.get("results") or []:
                edited = p.get("last_edited_time") or ""
                if since and edited <= since:
                    yield Checkpoint(started)
                    return
                if p.get("archived") or p.get("in_trash"):
                    continue
                title = next((_plain(v.get("title")) for v in (p.get("properties") or {}).values() if v.get("type") == "title"), "")
                text = "\n\n".join(await self._blocks(p["id"]))
                if text:
                    yield Document(ref=f"pages:{p['id']}", title=title or "Senza titolo", text=text, url=p.get("url") or "",
                                   updated_at=edited)
            if not r.get("has_more"):
                break
            after = r.get("next_cursor")
        yield Checkpoint(started)
