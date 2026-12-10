"""I connettori che escono con l'SDK. Uno nuovo si aggiunge qui, o si lancia con `modulo:Classe` senza toccare niente."""

from heritage_sdk.connectors.folder import Folder
from heritage_sdk.connectors.git_repos import GitHub, GitLab
from heritage_sdk.connectors.hubspot import HubSpot
from heritage_sdk.connectors.itglue import ItGlue
from heritage_sdk.connectors.metrics import Metrics
from heritage_sdk.connectors.obsidian import Obsidian
from heritage_sdk.connectors.odoo import OdooCrm, OdooErp
from heritage_sdk.connectors.sibill import Sibill
from heritage_sdk.connectors.wikis import Confluence, Notion

REGISTRY = {c.source: c for c in (OdooErp, OdooCrm, HubSpot, ItGlue, GitHub, GitLab, Confluence, Notion, Folder,
                                      Obsidian, Metrics, Sibill)}
