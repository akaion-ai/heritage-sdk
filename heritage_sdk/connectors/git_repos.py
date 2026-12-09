"""Un repo di procedure su GitHub o GitLab: ogni file .md o .txt è un `document`. Sola lettura.

È il documentale di chi scrive le procedure accanto al codice. `ref` è il percorso del file, quindi un file rinominato
è un documento nuovo. Il cursore è l'ultimo commit visto: al giro dopo escono solo i file toccati da allora (se il
confronto non riesce, o tocca troppi file, si rilegge tutto: l'ingresso è idempotente). Un file tolto dal repo resta
in Heritage: lì non si cancella niente da fuori.

GitHub — variabili: GITHUB_REPO (proprietario/nome); facoltative GITHUB_TOKEN (serve per i repo privati: un token
«fine-grained» con Contents in sola lettura), GITHUB_BRANCH, GITHUB_PATH (solo sotto questa cartella), GITHUB_URL
(GitHub Enterprise: https://host/api/v3).

GitLab — variabili: GITLAB_PROJECT (gruppo/progetto o id); facoltative GITLAB_TOKEN (scope read_repository o
read_api), GITLAB_BRANCH, GITLAB_PATH, GITLAB_URL (un GitLab in casa).
"""

from collections.abc import AsyncIterator
from urllib.parse import quote

import httpx

from heritage_sdk.connector import Checkpoint, Connector, env
from heritage_sdk.connectors._api import Api, folder_of, is_doc, title_of
from heritage_sdk.facts import Document, Fact

MAX_DIFF = 300  # oltre, GitHub tronca l'elenco dei file cambiati: si rilegge tutto


class _Repo(Connector):
    def __init__(self, api: Api, repo: str, branch: str = "", path: str = ""):
        self.api, self.repo, self.branch, self.path = api, repo, branch, path.strip("/") + "/" if path.strip("/") else ""

    async def close(self) -> None:
        await self.api.close()

    # ogni sito dice a modo suo: (ramo, indirizzo web), (commit, data), file cambiati o None, tutti i file, il testo
    async def _info(self) -> tuple[str, str]: raise NotImplementedError
    async def _head(self, branch: str) -> tuple[str, str]: raise NotImplementedError
    async def _changed(self, old: str, new: str) -> list[str] | None: raise NotImplementedError
    async def _all(self, sha: str) -> list[str]: raise NotImplementedError
    async def _read(self, path: str, sha: str) -> str: raise NotImplementedError

    async def pull(self, cursor: str | None) -> AsyncIterator[Fact | Checkpoint]:
        default, web = await self._info()
        branch = self.branch or default
        sha, when = await self._head(branch)
        if sha == cursor:
            return
        paths = None
        if cursor:
            try:
                paths = await self._changed(cursor, sha)
            except httpx.HTTPStatusError:  # il commit di prima non c'è più (storia riscritta): si rilegge tutto
                paths = None
        if paths is None:
            paths = await self._all(sha)
        for p in sorted(p for p in paths if is_doc(p, self.path)):
            text = (await self._read(p, sha)).strip()
            if text:
                yield Document(ref=p, title=title_of(text, p.rsplit("/", 1)[-1].rsplit(".", 1)[0]), text=text,
                               folder=folder_of(p), url=f"{web}/blob/{branch}/{p}", updated_at=when)
        yield Checkpoint(sha)


class GitHub(_Repo):
    source, name = "github", "GitHub · procedure"

    @classmethod
    def from_env(cls, e: dict | None = None):
        token = env("GITHUB_TOKEN", "", e)
        headers = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28",
                   "User-Agent": "heritage-sdk"} | ({"Authorization": f"Bearer {token}"} if token else {})
        return cls(Api(env("GITHUB_URL", "https://api.github.com", e), headers), env("GITHUB_REPO", source=e),
                   env("GITHUB_BRANCH", "", e), env("GITHUB_PATH", "", e))

    async def _info(self):
        r = await self.api.get(f"/repos/{self.repo}")
        return r["default_branch"], r["html_url"]

    async def _head(self, branch):
        c = await self.api.get(f"/repos/{self.repo}/commits/{quote(branch, safe='')}")
        return c["sha"], c["commit"]["committer"]["date"]

    async def _changed(self, old, new):
        files = (await self.api.get(f"/repos/{self.repo}/compare/{old}...{new}")).get("files") or []
        return None if len(files) >= MAX_DIFF else [f["filename"] for f in files if f.get("status") != "removed"]

    async def _all(self, sha):
        t = await self.api.get(f"/repos/{self.repo}/git/trees/{sha}", recursive="1")
        return [x["path"] for x in t.get("tree") or [] if x.get("type") == "blob"]

    async def _read(self, path, sha):
        return await self.api.text(f"/repos/{self.repo}/contents/{quote(path)}", {"Accept": "application/vnd.github.raw+json"}, ref=sha)


class GitLab(_Repo):
    source, name = "gitlab", "GitLab · procedure"

    @classmethod
    def from_env(cls, e: dict | None = None):
        token = env("GITLAB_TOKEN", "", e)
        return cls(Api(env("GITLAB_URL", "https://gitlab.com", e), {"PRIVATE-TOKEN": token} if token else {}),
                   env("GITLAB_PROJECT", source=e), env("GITLAB_BRANCH", "", e), env("GITLAB_PATH", "", e))

    @property
    def _p(self) -> str:
        return f"/api/v4/projects/{quote(self.repo, safe='')}"

    async def _info(self):
        r = await self.api.get(self._p)
        return r["default_branch"], r["web_url"] + "/-"

    async def _head(self, branch):
        c = await self.api.get(f"{self._p}/repository/commits/{quote(branch, safe='')}")
        return c["id"], c["committed_date"]

    async def _changed(self, old, new):
        d = await self.api.get(f"{self._p}/repository/compare", **{"from": old, "to": new})
        diffs = d.get("diffs") or []
        if d.get("compare_timeout") or len(diffs) >= MAX_DIFF:
            return None
        return [x["new_path"] for x in diffs if not x.get("deleted_file")]

    async def _all(self, sha):
        out, page = [], 1
        while True:
            rows = await self.api.get(f"{self._p}/repository/tree", ref=sha, recursive="true", per_page=100, page=page,
                                      path=self.path.rstrip("/") or None)
            out += [x["path"] for x in rows if x.get("type") == "blob"]
            if len(rows) < 100:
                return out
            page += 1

    async def _read(self, path, sha):
        return await self.api.text(f"{self._p}/repository/files/{quote(path, safe='')}/raw", ref=sha)
