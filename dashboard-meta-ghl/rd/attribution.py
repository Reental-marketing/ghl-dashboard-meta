"""Resolución de origen de una persona y clasificación captación / cartera migrada.

Dónde vive la atribución en GHL (verificado contra la API, no está en custom fields):
  - opportunity.attributions[]  — array con isFirst/isLast
  - contact.attributionSource      (primer toque)
  - contact.lastAttributionSource  (último toque)

El fbclid existe en GHL pero la API de Insights de Meta no lo devuelve por lead, así que
no hay clave común: el cruce se hace con el id numérico que GHL guarda en utm_term/utm_id,
que es el ADSET_ID (verificado: 105 de 111 cruzan a nivel adset, 0 a nivel anuncio).
"""

import re
import urllib.parse

from .config import MANUAL_MEDIUMS, META_SOURCES, MIGRATION_CUTOVER, MIN_META_ID_DIGITS

META_ID_RE = re.compile(rf"^\d{{{MIN_META_ID_DIGITS},}}$")

# Meta sustituye {{campaign.name}}, {{adset.name}}, {{ad.name}} y {{site_source_name}}
# en la URL de destino, pero a veces la sustitución no ocurre y la macro llega literal.
# Cuando pasa: (a) el valor no sirve para cruzar nada, y (b) es prueba de que el tráfico
# viene de Meta, porque esas macros no existen en ningún otro sistema.
MACRO_RE = re.compile(r"\{\{.*?\}\}")

ATTR_FIELDS = ("utmSource", "utmMedium", "utmCampaign", "campaign", "utmContent",
               "utmTerm", "utmKeyword", "fbclid", "utmFbclid", "gclid", "fbc", "fbp",
               "referrer", "url", "pageUrl", "sessionSource", "medium", "mediumId")


def _url_params(url: str) -> dict:
    try:
        return {k: v[0] for k, v in
                urllib.parse.parse_qs(urllib.parse.urlparse(url).query).items()}
    except Exception:
        return {}


def _sources(contact: dict) -> list[dict]:
    """Objetos de atribución del contacto, primer toque primero.

    Se usa el PRIMER toque para decidir el origen (quién trajo a esta persona); el
    último solo rellena huecos. La versión anterior los mezclaba en el mismo dict y
    producía registros que no correspondían a ningún toque real.
    """
    out = []
    for key in ("attributionSource", "lastAttributionSource"):
        v = contact.get(key)
        if isinstance(v, dict) and v:
            out.append(v)
    return out


def extract_origin(contact: dict) -> dict:
    """Campos de atribución consolidados de una persona.

    Las macros de Meta sin renderizar se descartan como valor (no sirven para cruzar)
    pero se recuerdan en `meta_macro`, porque delatan el origen.
    """
    out = {k: None for k in ("utm_source", "utm_medium", "utm_campaign", "meta_id",
                             "session_source", "medium", "referrer", "url", "fbclid")}
    out["meta_macro"] = False
    for a in _sources(contact):
        for v in a.values():
            if isinstance(v, str) and MACRO_RE.search(v):
                out["meta_macro"] = True
                break
        for dst, keys in (("utm_source", ("utmSource",)),
                          ("utm_medium", ("utmMedium",)),
                          ("utm_campaign", ("utmCampaign", "campaign")),
                          ("session_source", ("sessionSource",)),
                          ("medium", ("medium",)),
                          ("referrer", ("referrer",)),
                          ("url", ("url", "pageUrl")),
                          ("fbclid", ("fbclid", "utmFbclid"))):
            for k in keys:
                v = a.get(k)
                if not out[dst] and v and not MACRO_RE.search(str(v)):
                    out[dst] = str(v)
        for k in ("utmTerm", "utmKeyword"):
            v = str(a.get(k) or "")
            if META_ID_RE.match(v) and not out["meta_id"]:
                out["meta_id"] = v
        for uk in ("url", "pageUrl"):
            p = _url_params(a.get(uk) or "")
            utm_id = (p.get("utm_id") or "").split("_")[0]
            if META_ID_RE.match(utm_id) and not out["meta_id"]:
                out["meta_id"] = utm_id
            for dst, k in (("utm_source", "utm_source"), ("utm_campaign", "utm_campaign"),
                           ("utm_medium", "utm_medium"), ("fbclid", "fbclid")):
                if not out[dst] and p.get(k):
                    out[dst] = p[k]
    return out


def has_any_attribution(contact: dict) -> bool:
    return any(a.get(f) for a in _sources(contact) for f in ATTR_FIELDS)


def classify_origin(contact: dict, origin: dict, created_at) -> tuple[str, str]:
    """(origin_class, entry_kind). El primer criterio que dispara manda.

    Separa la captación nueva de la cartera preexistente migrada al CRM en abril de
    2026, que no es atribuible a ningún canal y cuyo capital (7,02 M€) no debe mezclarse
    con el gasto publicitario.
    """
    medium = (origin.get("medium") or origin.get("utm_medium") or "").lower()
    session = (origin.get("session_source") or "").lower()
    if medium in MANUAL_MEDIUMS:
        return "cartera_preexistente", ("csv_import" if medium == "csv_import" else "manual")
    if session == "crm ui":
        return "cartera_preexistente", "manual"
    if not has_any_attribution(contact):
        return "cartera_preexistente", "unknown"
    if created_at and created_at.date() < MIGRATION_CUTOVER:
        return "cartera_preexistente", "unknown"
    return "captacion_nueva", ("form" if medium == "form" else "web")


def resolve_meta(origin: dict, adset_index: dict, ad_index: dict,
                 campaign_by_name: dict) -> dict:
    """Resuelve el origen a entidades de Meta. Sin fallback ciego al nombre.

    Devuelve {channel, adset_id, campaign_id, match_kind}. Un lead con utm_source de
    Meta pero sin id resuelve a channel='meta' sin adset: cuenta en las burbujas pero
    no en la tabla de adsets, porque no se sabe a cuál imputarlo.
    """
    mid = origin.get("meta_id")
    if mid and mid in adset_index:
        row = adset_index[mid]
        return {"channel": "meta", "adset_id": mid,
                "campaign_id": row.get("campaign_id"), "match_kind": "adset_id"}
    if mid and mid in ad_index:
        row = ad_index[mid]
        return {"channel": "meta", "adset_id": row.get("adset_id"),
                "campaign_id": row.get("campaign_id"), "match_kind": "ad_id"}
    name = (origin.get("utm_campaign") or "").strip().lower()
    if name and name in campaign_by_name:
        return {"channel": "meta", "adset_id": None,
                "campaign_id": campaign_by_name[name], "match_kind": "campaign_name"}
    src = (origin.get("utm_source") or "").lower()
    if src in META_SOURCES:
        return {"channel": "meta", "adset_id": None, "campaign_id": None,
                "match_kind": "source_only"}
    # Macro de Meta sin renderizar: no permite cruzar con ningún adset, pero solo Meta
    # las genera, así que el canal sí se conoce.
    if origin.get("meta_macro"):
        return {"channel": "meta", "adset_id": None, "campaign_id": None,
                "match_kind": "macro_sin_renderizar"}
    if src:
        return {"channel": "otro", "adset_id": None, "campaign_id": None,
                "match_kind": "none"}
    return {"channel": "desconocido", "adset_id": None, "campaign_id": None,
            "match_kind": "none"}
