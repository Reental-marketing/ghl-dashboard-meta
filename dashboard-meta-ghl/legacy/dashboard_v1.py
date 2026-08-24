#!/usr/bin/env python3
"""
Dashboard Meta Ads × GoHighLevel — Reental
Genera un HTML estático (un solo archivo, sin llamadas de red) cruzando:
  - Meta Marketing API (insights campaign/adset/ad)
  - GHL v2: opportunities del pipeline Sales, contacts (atribución) y appointments

Uso:
  python dashboard.py --from 2026-08-01 --to 2026-08-31 [--env RUTA] [--out RUTA.html]

Credenciales: .env / .env.local (META_ACCESS_TOKEN, GOHIGHLEVEL_API_KEY,
GOHIGHLEVEL_LOCATION_ID; opcional META_AD_ACCOUNT_ID).
"""

import argparse
import html as html_mod
import json
import logging
import os
import re
import ssl
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone
from pathlib import Path

try:
    import certifi
    SSL_CTX = ssl.create_default_context(cafile=certifi.where())
except ImportError:
    SSL_CTX = ssl.create_default_context()

TOOL_DIR = Path(__file__).resolve().parent
UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/126.0 Safari/537.36")
GHL_BASE = "https://services.leadconnectorhq.com"
META_BASE = "https://graph.facebook.com/v21.0"
DEFAULT_AD_ACCOUNT = "act_6633565470069747"
PIPELINE_NAME = "Sale"  # match por prefijo: acepta "Sale" y "Sales"
FUNNEL_STAGES = ["New Lead", "Lead Contactado", "Cita Agendada", "Seguimiento"]
# Etapas fuera del funnel lineal: no se puede saber qué etapas atravesaron sin historial
NON_FUNNEL_STAGES = {"Reactivación", "Nevera"}
META_SOURCES = {"fb", "facebook", "meta", "ig", "instagram", "an", "msg", "fb_ig"}

log = logging.getLogger("dashboard")


# ---------------------------------------------------------------- utilidades

def load_env(explicit: str | None) -> dict:
    candidates = ([Path(explicit)] if explicit else []) + [
        TOOL_DIR / ".env", TOOL_DIR / ".env.local",
        Path.cwd() / ".env", Path.cwd() / ".env.local",
        TOOL_DIR.parent / "reental-growth" / ".env.local",
    ]
    env: dict[str, str] = {}
    for p in candidates:
        if p.is_file():
            for line in p.read_text().splitlines():
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    k, v = line.split("=", 1)
                    env.setdefault(k.strip(), v.strip().strip('"').strip("'"))
            log.info("Credenciales cargadas de %s", p)
            break
    missing = [k for k in ("META_ACCESS_TOKEN", "GOHIGHLEVEL_API_KEY", "GOHIGHLEVEL_LOCATION_ID")
               if not env.get(k)]
    if missing:
        sys.exit(f"Faltan variables en .env: {', '.join(missing)}")
    env.setdefault("META_AD_ACCOUNT_ID", DEFAULT_AD_ACCOUNT)
    return env


def api_get(url: str, params: dict | None, headers: dict, retries: int = 6):
    """GET con retry + backoff exponencial para rate limits y errores 5xx."""
    full = url + (("?" + urllib.parse.urlencode(params)) if params else "")
    for attempt in range(retries):
        try:
            req = urllib.request.Request(full, headers=headers)
            with urllib.request.urlopen(req, timeout=90, context=SSL_CTX) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as e:
            body = e.read()[:400]
            if e.code in (429, 500, 502, 503, 504) and attempt < retries - 1:
                wait = 2 ** attempt
                log.warning("HTTP %s en %s — retry en %ss", e.code, url, wait)
                time.sleep(wait)
                continue
            log.error("HTTP %s en %s: %s", e.code, full.split("?")[0], body)
            raise
        except (urllib.error.URLError, TimeoutError) as e:
            if attempt < retries - 1:
                time.sleep(2 ** attempt)
                continue
            raise


def fnum(x, dec=2):
    if x is None:
        return "—"
    s = f"{x:,.{dec}f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return s


def feur(x, dec=0):
    return "—" if x is None else fnum(x, dec) + " €"


def fpct(x, dec=1):
    return "—" if x is None else fnum(x * 100, dec) + " %"


def esc(s):
    return html_mod.escape(str(s if s is not None else "—"))


def div(a, b):
    return (a / b) if b else None


def parse_iso(s):
    if not s:
        return None
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        return None


def week_key(dt: datetime) -> str:
    iso = dt.isocalendar()
    return f"{iso.year}-S{iso.week:02d}"


def month_key(dt: datetime) -> str:
    return dt.strftime("%Y-%m")


# ---------------------------------------------------------------- Meta

class Meta:
    def __init__(self, token: str, account: str):
        self.token = token
        self.account = account if account.startswith("act_") else "act_" + account

    def get(self, path: str, params: dict):
        params = dict(params, access_token=self.token)
        return api_get(f"{META_BASE}/{path}", params, {"User-Agent": UA})

    def paged(self, path: str, params: dict):
        out, res = [], self.get(path, params)
        while True:
            out.extend(res.get("data", []))
            nxt = res.get("paging", {}).get("next")
            if not nxt:
                return out
            res = api_get(nxt, None, {"User-Agent": UA})

    def account_info(self):
        return self.get(self.account, {"fields": "name,currency"})

    def insights(self, level: str, since: str, until: str, extra_fields=""):
        fields = ("campaign_id,campaign_name,spend,impressions,reach,frequency,"
                  "clicks,ctr,cpm,cpc,actions" + extra_fields)
        return self.paged(f"{self.account}/insights", {
            "level": level,
            "time_range": json.dumps({"since": since, "until": until}),
            "fields": fields, "limit": 200,
        })

    def daily_account(self, since: str, until: str):
        return self.paged(f"{self.account}/insights", {
            "level": "account", "time_increment": 1,
            "time_range": json.dumps({"since": since, "until": until}),
            "fields": "spend,actions", "limit": 200,
        })


LEAD_ACTION_PRIORITY = ["lead", "onsite_conversion.lead_grouped", "leadgen_grouped",
                        "offsite_conversion.fb_pixel_lead"]


def meta_leads(row) -> tuple[float | None, str | None]:
    actions = {a["action_type"]: float(a["value"]) for a in row.get("actions", [])}
    for t in LEAD_ACTION_PRIORITY:
        if t in actions:
            return actions[t], t
    return None, None


# ---------------------------------------------------------------- GHL

class GHL:
    def __init__(self, token: str, location: str):
        self.location = location
        self.h = {"Authorization": f"Bearer {token}", "Version": "2021-07-28",
                  "Accept": "application/json", "User-Agent": UA}

    def get(self, path: str, params: dict | None = None):
        return api_get(GHL_BASE + path, params, self.h)

    def post(self, path: str, body: dict, retries: int = 5):
        h = dict(self.h, **{"Content-Type": "application/json"})
        data = json.dumps(body).encode()
        for attempt in range(retries):
            try:
                req = urllib.request.Request(GHL_BASE + path, data=data, headers=h, method="POST")
                with urllib.request.urlopen(req, timeout=90, context=SSL_CTX) as r:
                    return json.loads(r.read())
            except urllib.error.HTTPError as e:
                if e.code in (429, 500, 502, 503) and attempt < retries - 1:
                    time.sleep(2 ** attempt)
                    continue
                log.error("HTTP %s en POST %s: %s", e.code, path, e.read()[:300])
                return {}
        return {}

    def contacts_in_range(self, dt_from: datetime, dt_to: datetime, cache: Path | None = None):
        """Todos los contactos creados en el rango, paginación completa.

        Trae tags, customFields, attributionSource y las opportunities embebidas
        (con status y monetaryValue), así que evita un GET por contacto.
        """
        if cache and cache.is_file():
            data = json.loads(cache.read_text())
            log.info("Contactos leídos de caché (%s): %d", cache.name, len(data))
            return data
        out = []
        body = {"locationId": self.location, "pageLimit": 100,
                "filters": [{"field": "dateAdded", "operator": "range", "value": {
                    "gte": dt_from.strftime("%Y-%m-%dT%H:%M:%SZ"),
                    "lte": dt_to.strftime("%Y-%m-%dT%H:%M:%SZ")}}],
                "sort": [{"field": "dateAdded", "direction": "desc"}]}
        while True:
            res = self.post("/contacts/search", body)
            batch = res.get("contacts", [])
            out.extend(batch)
            total = res.get("total", 0)
            if not batch or len(out) >= total or len(batch) < 100:
                break
            after = batch[-1].get("searchAfter")
            if not after:
                log.warning("Paginación de contactos cortada sin searchAfter en %d/%d", len(out), total)
                break
            body["searchAfter"] = after
            time.sleep(0.08)
        log.info("Contactos descargados en rango: %d (total que declara la API: %d)",
                 len(out), res.get("total", 0))
        if cache:
            cache.write_text(json.dumps(out))
        return out

    def opportunities_since(self, pipeline_id: str, dt_from: datetime, cache: Path | None = None):
        """Opportunities creadas desde dt_from, paginación completa con early-stop."""
        if cache and cache.is_file():
            data = json.loads(cache.read_text())
            log.info("Opportunities leídas de caché (%s): %d", cache.name, len(data))
            return data
        out, params = [], {"location_id": self.location, "pipeline_id": pipeline_id,
                           "limit": 100, "order": "added_desc"}
        while True:
            res = self.get("/opportunities/search", params)
            batch = res.get("opportunities", [])
            if not batch:
                break
            out.extend(batch)
            oldest = min((d for d in (parse_iso(o.get("createdAt")) for o in batch) if d),
                         default=None)
            if oldest and oldest < dt_from:
                break
            meta = res.get("meta", {})
            if not meta.get("startAfterId"):
                break
            params.update(startAfter=meta["startAfter"], startAfterId=meta["startAfterId"])
            time.sleep(0.1)
        log.info("Opportunities descargadas desde %s: %d", dt_from.date(), len(out))
        if cache:
            cache.write_text(json.dumps(out))
        return out

    def contacts_with_field(self, field_key: str, since: str = "2026-01-01"):
        """Contactos que tienen poblado un custom field concreto (por fieldKey).

        La API no permite filtrar por custom field, así que se recorre el rango y se
        filtra en cliente. Verificado que /contacts/search devuelve los customFields
        íntegros (comparado contra el GET individual, 0 diferencias en 20 contactos).
        """
        cf_id = next((f["id"] for f in self.custom_fields() if f.get("fieldKey") == field_key), None)
        if not cf_id:
            log.warning("No existe el custom field %s", field_key)
            return []
        dt_from = datetime.fromisoformat(since).replace(tzinfo=timezone.utc)
        out = []
        for c in self.contacts_in_range(dt_from, datetime.now(timezone.utc)):
            for cf in (c.get("customFields") or []):
                if cf.get("id") == cf_id and cf.get("value") not in (None, "", []):
                    out.append(c)
                    break
        log.info("Contactos con %s poblado desde %s: %d", field_key, since, len(out))
        return out

    def contacts_by_tag(self, tag: str):
        """Todos los contactos que llevan una etiqueta, con paginación completa."""
        out, body = [], {"locationId": self.location, "pageLimit": 100,
                         "filters": [{"field": "tags", "operator": "contains", "value": tag}],
                         "sort": [{"field": "dateAdded", "direction": "desc"}]}
        while True:
            res = self.post("/contacts/search", body)
            batch = res.get("contacts", [])
            out.extend(batch)
            total = res.get("total", 0)
            if len(batch) < 100 or len(out) >= total or not batch[-1].get("searchAfter"):
                return out
            body["searchAfter"] = batch[-1]["searchAfter"]
            time.sleep(0.12)

    def custom_fields(self):
        return self.get(f"/locations/{self.location}/customFields").get("customFields", [])

    def pipeline(self, name_prefix: str):
        pls = self.get("/opportunities/pipelines", {"locationId": self.location}).get("pipelines", [])
        for p in pls:
            if p["name"].lower().startswith(name_prefix.lower()):
                return p
        sys.exit(f"No se encontró pipeline que empiece por '{name_prefix}'. "
                 f"Disponibles: {[p['name'] for p in pls]}")

    def opportunities(self, pipeline_id: str, dt_from: datetime, dt_to: datetime):
        """Paginación completa, orden descendente por fecha de creación con early-stop."""
        out, params = [], {"location_id": self.location, "pipeline_id": pipeline_id,
                           "limit": 100, "order": "added_desc"}
        page = 0
        while True:
            res = self.get("/opportunities/search", params)
            opps = res.get("opportunities", [])
            page += 1
            if not opps:
                break
            created = [parse_iso(o.get("createdAt")) for o in opps]
            for o, c in zip(opps, created):
                if c and dt_from <= c <= dt_to:
                    out.append(o)
            newest = max((c for c in created if c), default=None)
            meta = res.get("meta", {})
            if newest and newest < dt_from:  # todo lo que queda es más antiguo
                break
            if not meta.get("startAfterId"):
                break
            params.update(startAfter=meta["startAfter"], startAfterId=meta["startAfterId"])
            time.sleep(0.12)
        log.info("GHL opportunities en rango: %d (páginas leídas: %d)", len(out), page)
        return out

    def contact(self, cid: str):
        try:
            return self.get(f"/contacts/{cid}").get("contact", {})
        except urllib.error.HTTPError:
            return {}

    def calendars(self):
        return self.get("/calendars/", {"locationId": self.location}).get("calendars", [])

    def events(self, calendar_id: str, dt_from: datetime, dt_to: datetime):
        return self.get("/calendars/events", {
            "locationId": self.location, "calendarId": calendar_id,
            "startTime": int(dt_from.timestamp() * 1000),
            "endTime": int(dt_to.timestamp() * 1000),
        }).get("events", [])

    def users(self):
        try:
            return self.get("/users/", {"locationId": self.location}).get("users", [])
        except Exception as e:  # scope opcional
            log.warning("No se pudieron leer usuarios GHL (%s) — se mostrarán IDs", e)
            return []


# ---------------------------------------------------------------- atribución / matching

AD_ID_RE = re.compile(r"^\d{14,}$")


def _url_params(url):
    try:
        return {k: v[0] for k, v in
                urllib.parse.parse_qs(urllib.parse.urlparse(url).query).items()}
    except Exception:
        return {}


def extract_attribution(opp: dict, contact: dict) -> dict:
    """Devuelve {meta_id, fbclid, utm_campaign, utm_source, utm_medium, source_kind}.

    meta_id: el identificador numérico de Meta que GHL guarda en utm_term / utm_id.
    Verificado contra la API de Meta (2026-08): es el **adset_id** (conjunto de
    anuncios), no el ad_id. Se resuelve contra adsets primero y ads después.
    """
    out = {"meta_id": None, "fbclid": None, "utm_campaign": None,
           "utm_source": None, "utm_medium": None}

    def take(d, m):  # m: mapping campo_destino -> claves candidatas
        for dst, keys in m.items():
            for k in keys:
                v = d.get(k)
                if v and not out[dst]:
                    out[dst] = str(v)

    candidates = []
    attrs = opp.get("attributions") or []
    candidates += [a for a in attrs if a.get("isLast")] + attrs
    for key in ("lastAttributionSource", "attributionSource"):
        if contact.get(key):
            candidates.append(contact[key])
    for a in candidates:
        take(a, {"fbclid": ["fbclid", "utmFbclid"],
                 "utm_campaign": ["utmCampaign", "campaign"],
                 "utm_source": ["utmSource"],
                 "utm_medium": ["utmMedium"]})
        # meta_id: utmTerm numérico, o utm_id de la URL de aterrizaje
        for k in ("utmTerm", "utmKeyword"):
            v = str(a.get(k) or "")
            if AD_ID_RE.match(v) and not out["meta_id"]:
                out["meta_id"] = v
        for uk in ("pageUrl", "url"):
            p = _url_params(a.get(uk) or "")
            utm_id = (p.get("utm_id") or "").split("_")[0]
            if AD_ID_RE.match(utm_id) and not out["meta_id"]:
                out["meta_id"] = utm_id
            for dst, k in (("fbclid", "fbclid"), ("utm_campaign", "utm_campaign"),
                           ("utm_source", "utm_source"), ("utm_medium", "utm_medium")):
                if p.get(k) and not out[dst]:
                    out[dst] = p[k]
    src = (out["utm_source"] or "").lower()
    out["source_kind"] = ("meta" if src in META_SOURCES
                          else "otro_canal" if src else "sin_atribucion")
    return out


# ---------------------------------------------------------------- análisis de campaña

# Campos numéricos donde viviría el capital realmente invertido, y el declarativo de intención.
CAPITAL_KEYS = ("contact.total_cantidad_de_tokens", "contact.tokens_invested_per_property_closed")
INTENT_KEY = "contact.que_importe_aproximado_estas_valorando_invertir"


def analyze_campaign(name, tag_names, camp_rows, leads, contacts, events, ghl,
                     limitations, warnings, dt_from, dt_to, ad_rows=None, returns=None):
    """Análisis dedicado de una campaña: leads, cualificación por etiqueta, reuniones,
    capital. Cuenta por DOS vías independientes (atribución y etiqueta) y expone la
    diferencia en vez de elegir la que más convenga."""
    row = next((r for r in camp_rows if r["campaign_name"].lower() == name.lower()), None)
    if not row:
        opciones = ", ".join(sorted(r["campaign_name"] for r in camp_rows))
        warnings.append(f"--campaign '{name}': no existe una campaña de Meta con ese nombre "
                        f"con gasto en el rango. Disponibles: {opciones}")
        return None
    cid, spend = row["campaign_id"], float(row.get("spend", 0))
    meta_lead_count, _ = meta_leads(row)

    cf_by_id = {f["id"]: f.get("fieldKey") for f in ghl.custom_fields()}

    def cf_values(contact):
        out = {}
        for cf in contact.get("customFields", []):
            key = cf_by_id.get(cf.get("id"))
            if key and cf.get("value") not in (None, "", []):
                out[key] = cf["value"]
        return out

    # --- vía A: leads cruzados a esta campaña (atribución)
    mine = [l for l in leads if l["campaign_id"] == cid]
    by_tag = {t: 0 for t in tag_names}
    untagged = 0
    intent = Counter()
    capital_won, capital_open, capital_values = 0.0, 0.0, []
    status_count = Counter()
    for l in mine:
        c = contacts.get(l["contact_id"], {})
        tags = {t.lower() for t in (c.get("tags") or [])}
        hit = [t for t in tag_names if t.lower() in tags]
        for t in hit:
            by_tag[t] += 1
        if not hit:
            untagged += 1
        vals = cf_values(c)
        if vals.get(INTENT_KEY):
            intent[str(vals[INTENT_KEY])] += 1
        for ck in CAPITAL_KEYS:
            v = vals.get(ck)
            if v not in (None, "", []):
                try:
                    capital_values.append(float(v))
                except (TypeError, ValueError):
                    pass
        mv = float(l["opp"].get("monetaryValue") or 0)
        status_count[l["status"] or "?"] += 1
        if l["status"] == "won":
            capital_won += mv
        else:
            capital_open += mv

    # --- vía B: contactos que llevan la etiqueta (independiente de la atribución)
    tag_totals, tag_this_campaign, tag_other_campaigns = {}, {}, Counter()
    mine_ids = {l["contact_id"] for l in mine}
    tagged_by_tag = {}
    for t in tag_names:
        tagged = ghl.contacts_by_tag(t)
        tagged_by_tag[t] = tagged
        tag_totals[t] = len(tagged)
        n_here = 0
        for c in tagged:
            att = ((c.get("attributionSource") or {}).get("campaign")
                   or (c.get("lastAttributionSource") or {}).get("campaign") or "")
            if att.lower() == name.lower() or c.get("id") in mine_ids:
                n_here += 1
            elif att:
                tag_other_campaigns[att] += 1
        tag_this_campaign[t] = n_here
        log.info("Etiqueta %s: %d contactos en la location, %d atribuidos a %s",
                 t, len(tagged), n_here, name)

    # --- CONTROL DE COBERTURA: la etiqueta contra el dato primario (la encuesta).
    # La etiqueta la pone un workflow; si el workflow no existía o falló, el lead
    # respondió pero no quedó etiquetado. La encuesta es la fuente, la etiqueta la copia.
    survey_all = ghl.contacts_with_field(INTENT_KEY)
    n_survey = len(survey_all)
    tagged_ids = {c["id"] for lst in tagged_by_tag.values() for c in lst}
    survey_untagged = [c for c in survey_all if c["id"] not in tagged_ids]
    coverage_by_month = defaultdict(lambda: [0, 0])
    for c in survey_all:
        mk = (c.get("dateAdded") or "")[:7]
        coverage_by_month[mk][0] += 1
        if c["id"] in tagged_ids:
            coverage_by_month[mk][1] += 1
    if survey_untagged:
        warnings.append(
            f"Las etiquetas de cualificación NO cubren a todos los leads cualificados: "
            f"{n_survey} contactos respondieron '¿Qué importe aproximado estás valorando "
            f"invertir?' y solo {n_survey - len(survey_untagged)} llevan alguna etiqueta "
            f"inversor_*. Faltan {len(survey_untagged)}. Contar leads cualificados por "
            "etiqueta los infravalora: el dato bueno es la respuesta de la encuesta.")
    log.info("Cobertura etiqueta vs encuesta: %d respondieron, %d etiquetados",
             n_survey, n_survey - len(survey_untagged))

    # --- reuniones de estos leads
    appt = Counter()
    for e in events:
        l = e.get("_lead")
        if l and l["campaign_id"] == cid:
            appt[(e.get("appointmentStatus") or "?").lower()] += 1
    sched = sum(appt.values())
    showed, noshow = appt.get("showed", 0), appt.get("noshow", 0)

    # --- capital sobre TODA la vida de la campaña, no solo el rango del informe.
    # Fuente: monetaryValue, el campo nativo de importe de la opportunity de GHL (verificado
    # que es el único: no existe ningún otro campo de importe ni en opportunity ni en contacto).
    lifetime = {"won": [0, 0.0], "open": [0, 0.0], "lost": [0, 0.0], "abandoned": [0, 0.0]}
    if returns and ad_rows:
        adsets = {r["adset_id"] for r in ad_rows
                  if r.get("campaign_id") == cid and r.get("adset_id")}
        seen = set()
        for o in returns.get("all_opps", []):
            oid = o.get("id")
            if oid in seen:
                continue
            ocid = o.get("contact", {}).get("id") or o.get("contactId")
            att = extract_attribution(o, returns["contacts"].get(ocid, {}))
            if att["meta_id"] in adsets or (att["utm_campaign"] or "").lower() == name.lower():
                seen.add(oid)
                st = (o.get("status") or "?").lower()
                if st in lifetime:
                    lifetime[st][0] += 1
                    lifetime[st][1] += float(o.get("monetaryValue") or 0)
        log.info("Campaña %s — opportunities de toda su vida: %s", name,
                 {k: v[0] for k, v in lifetime.items()})

    if intent:
        limitations.append(
            f"Lo único poblado sobre dinero en '{name}' es el campo declarativo '¿Qué importe "
            "aproximado estás valorando invertir?': es INTENCIÓN declarada por el lead en la "
            "encuesta, en tramos, no capital aportado. No se convierte a euros.")
    mismatch = {t: tag_totals[t] - tag_this_campaign[t] for t in tag_names}
    if any(v > 0 for v in mismatch.values()):
        limitations.append(
            "Las etiquetas de cualificación no son exclusivas de esta campaña: "
            + "; ".join(f"{t} la llevan {tag_totals[t]} contactos en toda la location y solo "
                        f"{tag_this_campaign[t]} están atribuidos a {name}" for t in tag_names)
            + ". Contar leads por etiqueta y atribuirlos todos a una campaña sobreestima.")

    return {
        "name": name, "spend": spend, "meta_leads": meta_lead_count,
        "leads": len(mine), "by_tag": by_tag, "untagged": untagged,
        "tag_totals": tag_totals, "tag_this_campaign": tag_this_campaign,
        "tag_other_campaigns": tag_other_campaigns.most_common(8),
        "intent": intent.most_common(), "status": status_count,
        "capital_won": capital_won, "capital_open": capital_open,
        "capital_values": capital_values, "lifetime": lifetime,
        "appt": appt, "sched": sched, "showed": showed, "noshow": noshow,
        "stages": {s: sum(1 for l in mine if l["stage_name"] == s)
                   for s in {l["stage_name"] for l in mine}},
        "n_survey": n_survey, "n_survey_untagged": len(survey_untagged),
        "coverage_by_month": dict(sorted(coverage_by_month.items())),
    }


# ---------------------------------------------------------------- inversores y retorno

def analyze_returns(ghl, meta, pipeline_id, dt_from, dt_to, cache_dir, limitations, warnings):
    """Inversores (contactos con opportunity WON) e inversión captada, por mes y por
    campaña, contra el gasto de Meta del mismo periodo.

    Un 'inversor' es un contacto con al menos una opportunity en status won dentro de
    la ventana; la fecha usada es lastStatusChangeAt (el último cambio de status), que
    es el mejor proxy disponible: GHL no expone la fecha real del cierre.
    """
    cache_dir.mkdir(exist_ok=True)
    tag_c = cache_dir / f"contacts_{dt_from:%Y%m%d}_{dt_to:%Y%m%d}.json"
    tag_o = cache_dir / f"opps_{dt_from:%Y%m%d}_{dt_to:%Y%m%d}.json"
    contacts = {c["id"]: c for c in ghl.contacts_in_range(dt_from, dt_to, tag_c)}
    opps = ghl.opportunities_since(pipeline_id, dt_from, tag_o)

    # El CRM no tiene historia antes de su primera opportunity: los meses anteriores no
    # son "cero inversión", son "sin datos". Sin esto, el gasto de esos meses se
    # compararía contra 0 € y produciría un ROAS de 0 que no significa nada.
    created_all = [d for d in (parse_iso(o.get("createdAt")) for o in opps) if d]
    data_start = min(created_all) if created_all else dt_from
    if data_start > dt_from:
        limitations.append(
            f"El pipeline no tiene ninguna opportunity anterior al {data_start:%Y-%m-%d} "
            "(los datos arrancan ahí, probablemente por migración del CRM). Los meses "
            "previos aparecen como «sin datos», no como cero inversión: comparar el gasto "
            "de esos meses contra 0 € daría un ROAS falso.")

    won = []
    for o in opps:
        if (o.get("status") or "").lower() != "won":
            continue
        d = parse_iso(o.get("lastStatusChangeAt")) or parse_iso(o.get("createdAt"))
        if d and dt_from <= d <= dt_to:
            won.append((o, d))
    log.info("Opportunities WON en la ventana de retorno: %d", len(won))

    no_contact = sum(1 for o, _ in won
                     if (o.get("contact", {}).get("id") or o.get("contactId")) not in contacts)
    if no_contact:
        limitations.append(
            f"{no_contact} de las {len(won)} ventas de la ventana pertenecen a contactos creados "
            "antes del inicio de la ventana, así que no se les puede leer la etiqueta ni la "
            "atribución: cuentan en el total de inversión pero no en el desglose por campaña.")

    by_month = defaultdict(lambda: {"won": 0, "amount": 0.0, "meta_won": 0, "meta_amount": 0.0,
                                    "investors": set(), "meta_investors": set()})
    by_camp = defaultdict(lambda: {"won": 0, "amount": 0.0, "investors": set()})
    total = {"won": 0, "amount": 0.0, "investors": set()}
    meta_tag = {"won": 0, "amount": 0.0, "investors": set()}
    unattributed = {"won": 0, "amount": 0.0}
    # Solape entre los dos criterios de "esto viene de Meta": la etiqueta del contacto
    # y la atribución de campaña. Son cosas distintas y conviene verlo explícito.
    overlap = {k: {"investors": set(), "amount": 0.0}
               for k in ("both", "tag_only", "att_only", "neither")}
    utm_sources = Counter()

    for o, d in won:
        cid = o.get("contact", {}).get("id") or o.get("contactId")
        mv = float(o.get("monetaryValue") or 0)
        mk = d.strftime("%Y-%m")
        m = by_month[mk]
        m["won"] += 1
        m["amount"] += mv
        total["won"] += 1
        total["amount"] += mv
        if cid:
            m["investors"].add(cid)
            total["investors"].add(cid)
        c = contacts.get(cid)
        if not c:
            unattributed["won"] += 1
            unattributed["amount"] += mv
            continue
        tags = {t.lower() for t in (c.get("tags") or [])}
        if "meta_ads" in tags:
            meta_tag["won"] += 1
            meta_tag["amount"] += mv
            meta_tag["investors"].add(cid)
            m["meta_won"] += 1
            m["meta_amount"] += mv
            m["meta_investors"].add(cid)
        camp = ((c.get("attributionSource") or {}).get("campaign")
                or (c.get("lastAttributionSource") or {}).get("campaign") or "")
        src = ((c.get("attributionSource") or {}).get("utmSource")
               or (c.get("lastAttributionSource") or {}).get("utmSource") or "").lower()
        if src:
            utm_sources[src] += 1
        has_tag = "meta_ads" in tags
        slot = ("both" if (has_tag and camp) else "tag_only" if has_tag
                else "att_only" if camp else "neither")
        overlap[slot]["amount"] += mv
        if cid:
            overlap[slot]["investors"].add(cid)
        if camp:
            k = camp.strip().lower()
            by_camp[k]["won"] += 1
            by_camp[k]["amount"] += mv
            by_camp[k]["investors"].add(cid)
            by_camp[k]["label"] = camp
        else:
            unattributed["won"] += 1
            unattributed["amount"] += mv

    # gasto de Meta del mismo periodo, mensual y por campaña
    since, until = dt_from.strftime("%Y-%m-%d"), dt_to.strftime("%Y-%m-%d")
    spend_month = defaultdict(float)
    try:
        for r in meta.paged(f"{meta.account}/insights", {
                "level": "account", "time_increment": "monthly",
                "time_range": json.dumps({"since": since, "until": until}),
                "fields": "spend", "limit": 200}):
            d = parse_iso(r["date_start"] + "T00:00:00+00:00")
            if d:
                spend_month[d.strftime("%Y-%m")] += float(r.get("spend", 0))
    except Exception as e:
        warnings.append(f"No se pudo leer el gasto mensual de Meta de la ventana larga: {e}")
    camp_spend = {}
    try:
        for r in meta.insights("campaign", since, until):
            camp_spend[r["campaign_name"].strip().lower()] = float(r.get("spend", 0))
    except Exception as e:
        warnings.append(f"No se pudo leer el gasto por campaña de la ventana larga: {e}")
    total_spend = sum(spend_month.values())

    pct_unattr = div(unattributed["amount"], total["amount"])
    if pct_unattr and pct_unattr > 0.5:
        warnings.append(
            f"El {fpct(pct_unattr, 0)} del capital captado ({feur(unattributed['amount'])}) "
            "pertenece a ventas SIN atribución de campaña en el CRM. El retorno por campaña "
            "solo cubre el resto: no es el retorno real de Meta, es el trozo que el tracking "
            "consigue ver. No usar el ROAS por campaña para decidir presupuesto sin tener esto "
            "en cuenta.")
    limitations.append(
        "'Inversor' = contacto con al menos una opportunity en status WON, e 'inversión' = "
        "suma de su monetaryValue. La fecha usada es lastStatusChangeAt (último cambio de "
        "status), el mejor proxy disponible: GHL no expone la fecha real del cierre. Los "
        "campos numéricos de tokens están vacíos en toda la location, así que no aportan nada.")

    return {
        "from": dt_from, "to": dt_to, "total": total, "meta_tag": meta_tag,
        "unattributed": unattributed, "by_month": by_month, "spend_month": spend_month,
        "by_camp": by_camp, "camp_spend": camp_spend, "total_spend": total_spend,
        "overlap": overlap, "utm_sources": utm_sources.most_common(),
        "contacts": contacts, "won_list": won,
        "all_opps": opps,
        "n_contacts": len(contacts), "n_opps": len(opps), "data_start": data_start,
        "spend_before_data": sum(v for kk, v in spend_month.items()
                                 if kk < data_start.strftime("%Y-%m")),
    }


# ---------------------------------------------------------------- eficiencia de reuniones

def analyze_meetings(ghl, meta, R, dt_to, cache_dir, users, limitations, warnings):
    """Eficiencia de las reuniones de los contactos con etiqueta meta_ads: ¿convierten?
    ¿cuántos de los que pasaron por una reunión acaban invirtiendo?

    La ventana se recorta a partir de la PRIMERA cita que existe en los calendarios:
    fuera de ahí, «sin reunión» no significa que no la hubiera, sino que no hay dato.
    """
    cache = cache_dir / f"events_{R['from']:%Y%m%d}_{dt_to:%Y%m%d}.json"
    if cache.is_file():
        events = json.loads(cache.read_text())
        log.info("Citas leídas de caché: %d", len(events))
    else:
        events = []
        for c in ghl.calendars():
            evs = ghl.events(c["id"], R["from"], dt_to)
            for e in evs:
                e["_calendar"] = c.get("name")
            events.extend(evs)
            time.sleep(0.1)
        cache.write_text(json.dumps(events))
        log.info("Citas descargadas en la ventana larga: %d", len(events))
    if not events:
        warnings.append("No hay ninguna cita en la ventana: la sección de reuniones se omite.")
        return None

    starts = [d for d in (parse_iso(e.get("startTime")) for e in events) if d]
    first_appt = min(starts)
    if first_appt > R["from"]:
        limitations.append(
            f"Los calendarios no tienen ninguna cita anterior al {first_appt:%Y-%m-%d}. El "
            "análisis de reuniones se limita a partir de esa fecha: antes, «no tuvo reunión» "
            "significaría «no hay dato», no «no hubo reunión». Los inversores que cerraron "
            "antes quedan fuera de las tasas de conversión.")

    contacts = R["contacts"]
    meta_ids = {cid for cid, c in contacts.items()
                if "meta_ads" in {t.lower() for t in (c.get("tags") or [])}}
    won_by_contact = defaultdict(list)
    for o, d in R["won_list"]:
        cid = o.get("contact", {}).get("id") or o.get("contactId")
        if cid:
            won_by_contact[cid].append((o, d))

    # citas de contactos meta_ads dentro de la ventana fiable
    ev = [e for e in events
          if e.get("contactId") in meta_ids
          and (d := parse_iso(e.get("startTime"))) and first_appt <= d <= dt_to]
    by_contact = defaultdict(list)
    for e in ev:
        by_contact[e["contactId"]].append(e)
    status = Counter((e.get("appointmentStatus") or "?").lower() for e in ev)

    def st_set(name):
        return {cid for cid, lst in by_contact.items()
                if any((e.get("appointmentStatus") or "").lower() == name for e in lst)}

    with_appt = set(by_contact)
    showed, noshow = st_set("showed"), st_set("noshow")
    cancelled, unmarked = st_set("cancelled"), st_set("confirmed")

    def first_appt_of(cid):
        ds = [d for e in by_contact.get(cid, []) if (d := parse_iso(e.get("startTime")))]
        return min(ds) if ds else None

    def wins_after_meeting(cid):
        """Ventas POSTERIORES a la primera reunión del contacto. Una venta anterior a la
        cita no la causó la cita: contarla inflaría la conversión."""
        ref = first_appt_of(cid) or first_appt
        return [(o, d) for o, d in won_by_contact.get(cid, []) if d >= ref]

    def invested(ids):
        return {cid for cid in ids if wins_after_meeting(cid)}

    def amount(ids):
        return sum(float(o.get("monetaryValue") or 0)
                   for cid in ids for o, _ in wins_after_meeting(cid))

    # inversores meta_ads cuyo cierre cae en la ventana fiable (comparables)
    inv_window = {cid for cid in meta_ids
                  if any(d >= first_appt for _, d in won_by_contact.get(cid, []))}
    inv_no_meeting = inv_window - with_appt

    # leads meta_ads dados de alta en la ventana (base del embudo)
    leads_window = {cid for cid in meta_ids
                    if (d := parse_iso(contacts[cid].get("dateAdded"))) and d >= first_appt}

    # coste: gasto de Meta en la ventana de citas
    spend = 0.0
    try:
        for r in meta.paged(f"{meta.account}/insights", {
                "level": "account", "time_increment": 1,
                "time_range": json.dumps({"since": first_appt.strftime("%Y-%m-%d"),
                                          "until": dt_to.strftime("%Y-%m-%d")}),
                "fields": "spend", "limit": 400}):
            spend += float(r.get("spend", 0))
    except Exception as e:
        warnings.append(f"No se pudo leer el gasto de Meta de la ventana de reuniones: {e}")

    # lag entre la cita y la inversión
    lags = [(wd - first_appt_of(cid)).total_seconds() / 86400
            for cid in invested(with_appt) for _, wd in wins_after_meeting(cid)]
    lag = div(sum(lags), len(lags))

    # por gestor
    by_user = defaultdict(lambda: {"appts": 0, "contacts": set(), "showed": set(),
                                   "noshow": 0, "invested": set()})
    for e in ev:
        u = by_user[e.get("assignedUserId") or "—"]
        u["appts"] += 1
        cid = e.get("contactId")
        u["contacts"].add(cid)
        st = (e.get("appointmentStatus") or "").lower()
        if st == "showed":
            u["showed"].add(cid)
            if wins_after_meeting(cid):
                u["invested"].add(cid)
        elif st == "noshow":
            u["noshow"] += 1

    n_marked = len(showed | noshow)
    warnings.append(
        f"Eficiencia de reuniones: de las {len(ev)} citas de contactos meta_ads, solo "
        f"{status.get('showed', 0) + status.get('noshow', 0)} tienen el resultado marcado "
        f"({status.get('confirmed', 0)} siguen en Confirmed). Las tasas de asistencia salen "
        "de esa minoría marcada; las de inversión, en cambio, no dependen del estado de la "
        "cita y son firmes.")
    limitations.append(
        "Las reuniones de las últimas semanas aún no han tenido tiempo de convertir: la tasa "
        "reunión→inversión del final de la ventana está incompleta por maduración, no por mal "
        "rendimiento.")

    return {
        "first": first_appt, "to": dt_to, "spend": spend, "n_events": len(ev),
        "status": status, "leads": len(leads_window),
        "with_appt": with_appt, "showed": showed, "noshow": noshow,
        "cancelled": cancelled, "unmarked": unmarked, "n_marked": n_marked,
        "inv_with_appt": invested(with_appt), "inv_showed": invested(showed),
        "inv_noshow": invested(noshow), "inv_unmarked": invested(unmarked),
        "inv_window": inv_window, "inv_no_meeting": inv_no_meeting,
        "amount": amount, "lag": lag, "by_user": by_user, "users": users,
    }


# ---------------------------------------------------------------- SVG charts

CHART_W, CHART_H, PAD_L, PAD_B, PAD_T = 560, 190, 46, 26, 14


def svg_chart(points: list[tuple[str, float | None]], color: str, kind: str = "line",
              fmt=lambda v: fnum(v, 1)) -> str:
    """Gráfico de una serie (línea o barras) con tooltips nativos <title>."""
    vals = [v for _, v in points if v is not None]
    if not vals:
        return "<p class='muted'>Sin datos suficientes.</p>"
    vmax = max(vals) or 1
    vmax *= 1.15
    n = len(points)
    iw = CHART_W - PAD_L - 10
    ih = CHART_H - PAD_T - PAD_B
    step = iw / max(n - 1, 1) if kind == "line" else iw / n

    def x(i):
        return PAD_L + (i * step if kind == "line" else i * step + step / 2)

    def y(v):
        return PAD_T + ih * (1 - v / vmax)

    parts = [f'<svg viewBox="0 0 {CHART_W} {CHART_H}" role="img" '
             f'style="width:100%;max-width:{CHART_W}px;height:auto">']
    for frac in (0, .5, 1):
        gy = PAD_T + ih * (1 - frac)
        parts.append(f'<line x1="{PAD_L}" y1="{gy:.1f}" x2="{CHART_W-10}" y2="{gy:.1f}" '
                     f'stroke="#e1e0d9" stroke-width="1"/>')
        parts.append(f'<text x="{PAD_L-6}" y="{gy+4:.1f}" text-anchor="end" '
                     f'font-size="10" fill="#898781">{fmt(vmax*frac)}</text>')
    if kind == "bar":
        bw = max(step * 0.55, 3)
        for i, (lab, v) in enumerate(points):
            if v is None:
                continue
            parts.append(f'<rect x="{x(i)-bw/2:.1f}" y="{y(v):.1f}" width="{bw:.1f}" '
                         f'height="{max(ih+PAD_T-y(v),1):.1f}" rx="3" fill="{color}">'
                         f'<title>{esc(lab)}: {fmt(v)}</title></rect>')
    else:
        path, segs = [], []
        for i, (_, v) in enumerate(points):
            if v is None:
                if path:
                    segs.append(path)
                path = []
            else:
                path.append(f"{x(i):.1f},{y(v):.1f}")
        if path:
            segs.append(path)
        for seg in segs:
            parts.append(f'<polyline points="{" ".join(seg)}" fill="none" '
                         f'stroke="{color}" stroke-width="2" stroke-linejoin="round"/>')
        for i, (lab, v) in enumerate(points):
            if v is not None:
                parts.append(f'<circle cx="{x(i):.1f}" cy="{y(v):.1f}" r="4" fill="{color}">'
                             f'<title>{esc(lab)}: {fmt(v)}</title></circle>')
        last = [(i, v) for i, (_, v) in enumerate(points) if v is not None][-1]
        parts.append(f'<text x="{min(x(last[0])+6, CHART_W-8):.1f}" y="{y(last[1])-7:.1f}" '
                     f'font-size="11" font-weight="600" fill="#0b0b0b">{fmt(last[1])}</text>')
    lab_step = max(1, n // 8)
    for i, (lab, _) in enumerate(points):
        if i % lab_step == 0 or i == n - 1:
            parts.append(f'<text x="{x(i):.1f}" y="{CHART_H-8}" text-anchor="middle" '
                         f'font-size="10" fill="#898781">{esc(lab)}</text>')
    parts.append(f'<line x1="{PAD_L}" y1="{PAD_T+ih}" x2="{CHART_W-10}" y2="{PAD_T+ih}" '
                 f'stroke="#c3c2b7" stroke-width="1"/></svg>')
    return "".join(parts)


# ---------------------------------------------------------------- main

def main():
    ap = argparse.ArgumentParser(description="Dashboard Meta Ads × GHL — Reental")
    ap.add_argument("--from", dest="dfrom", required=True, help="YYYY-MM-DD")
    ap.add_argument("--to", dest="dto", required=True, help="YYYY-MM-DD")
    ap.add_argument("--env", help="Ruta a .env (por defecto busca .env/.env.local)")
    ap.add_argument("--out", help="Ruta del HTML de salida")
    ap.add_argument("--pipeline", default=PIPELINE_NAME)
    ap.add_argument("--campaign", help="Nombre de campaña de Meta para el análisis dedicado "
                                       "(sección 5), p. ej. 'Wealth_CBO_26'")
    ap.add_argument("--tags", default="inversor_50k,inversor_menos_50k",
                    help="Etiquetas de cualificación a desglosar en la sección 5")
    ap.add_argument("--retorno-meses", type=int, default=6, dest="ret_months",
                    help="Meses hacia atrás para el análisis de inversores y retorno "
                         "(sección 6). 0 lo desactiva. Por defecto 6.")
    ap.add_argument("--no-cache", action="store_true",
                    help="Ignora la caché en disco de la ventana larga y vuelve a descargar")
    args = ap.parse_args()

    ts = datetime.now()
    out_dir = TOOL_DIR / "output"
    out_dir.mkdir(exist_ok=True)
    log_path = out_dir / f"run_{ts:%Y%m%d_%H%M%S}.log"
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s",
                        handlers=[logging.StreamHandler(), logging.FileHandler(log_path)])
    warnings: list[str] = []
    limitations: list[str] = []

    dt_from = datetime.fromisoformat(args.dfrom).replace(tzinfo=timezone.utc)
    dt_to = datetime.fromisoformat(args.dto).replace(tzinfo=timezone.utc) + timedelta(days=1) - timedelta(seconds=1)

    env = load_env(args.env)
    meta = Meta(env["META_ACCESS_TOKEN"], env["META_AD_ACCOUNT_ID"])
    ghl = GHL(env["GOHIGHLEVEL_API_KEY"], env["GOHIGHLEVEL_LOCATION_ID"])

    # ---------- 0) Schema de custom fields: verificar dónde vive la atribución
    cfields = ghl.custom_fields()
    attr_fields = [f for f in cfields if any(t in (f.get("fieldKey", "") + f.get("name", "")).lower()
                                             for t in ("fbclid", "utm", "gclid"))]
    log.info("GHL custom fields: %d; con nombre utm/fbclid: %d", len(cfields), len(attr_fields))
    if not attr_fields:
        log.info("Confirmado: fbclid/UTM NO viven en custom fields — se leen de "
                 "opportunity.attributions y contact.attributionSource/lastAttributionSource")

    # ---------- 1) Meta insights
    acct = meta.account_info()
    currency = acct.get("currency", "EUR")
    log.info("Cuenta Meta: %s (%s)", acct.get("name"), currency)
    since, until = args.dfrom, args.dto
    camp_rows = meta.insights("campaign", since, until)
    ad_rows = meta.insights("ad", since, until, ",adset_id,adset_name,ad_id,ad_name")
    daily_rows = meta.daily_account(since, until)
    log.info("Meta insights: %d campañas, %d ads, %d días", len(camp_rows), len(ad_rows), len(daily_rows))
    lead_types = Counter(t for r in camp_rows for _, t in [meta_leads(r)] if t)
    if lead_types:
        log.info("action_type usado para leads Meta: %s", dict(lead_types))
    ad_index = {r["ad_id"]: r for r in ad_rows}
    adset_index = {r["adset_id"]: r for r in ad_rows if r.get("adset_id")}
    camp_by_name = {r["campaign_name"].lower(): r["campaign_id"] for r in camp_rows}
    adset_names = {r["adset_id"]: r.get("adset_name") for r in ad_rows if r.get("adset_id")}

    # ---------- 2) GHL pipeline + opportunities + contacts
    pipeline = ghl.pipeline(args.pipeline)
    stages = {s["id"]: s for s in pipeline["stages"]}
    stage_pos = {s["name"]: s.get("position", i) for i, s in enumerate(pipeline["stages"])}
    log.info("Pipeline: %s (%d etapas)", pipeline["name"], len(stages))
    opps = ghl.opportunities(pipeline["id"], dt_from, dt_to)
    if not opps:
        warnings.append("No hay opportunities de GHL en el rango — el cruce queda vacío.")

    cids = sorted({c for c in (o.get("contact", {}).get("id") or o.get("contactId")
                               for o in opps) if c})
    log.info("Descargando %d contactos de GHL (8 hilos)…", len(cids))
    contacts: dict[str, dict] = {}
    with ThreadPoolExecutor(max_workers=8) as ex:
        futures = {ex.submit(ghl.contact, cid): cid for cid in cids}
        for i, fut in enumerate(as_completed(futures), 1):
            contacts[futures[fut]] = fut.result()
            if i % 250 == 0:
                log.info("  %d/%d contactos", i, len(cids))

    # ---------- 3) Matching lead a lead
    leads = []  # un dict por opportunity
    match_counter = Counter()
    for o in opps:
        cid = o.get("contact", {}).get("id") or o.get("contactId")
        att = extract_attribution(o, contacts.get(cid, {}))
        stage = stages.get(o.get("pipelineStageId"), {})
        camp_id, adset_id, match_kind = None, None, "none"
        mid = att["meta_id"]
        if mid and mid in adset_index:
            camp_id, adset_id, match_kind = adset_index[mid]["campaign_id"], mid, "adset_id"
        elif mid and mid in ad_index:
            camp_id, match_kind = ad_index[mid]["campaign_id"], "ad_id"
        elif att["utm_campaign"] and att["utm_campaign"].lower() in camp_by_name:
            camp_id, match_kind = camp_by_name[att["utm_campaign"].lower()], "utm_campaign"
        match_counter[match_kind if att["source_kind"] == "meta" or camp_id else att["source_kind"]] += 1
        leads.append({
            "opp": o, "contact_id": cid, "att": att, "campaign_id": camp_id,
            "adset_id": adset_id, "match_kind": match_kind, "stage_name": stage.get("name", "?"),
            "status": (o.get("status") or "").lower(),
            "created": parse_iso(o.get("createdAt")),
            "status_changed": parse_iso(o.get("lastStatusChangeAt")),
        })
    n_fbclid = sum(1 for l in leads if l["att"]["fbclid"])
    log.info("Matching: %s | leads con fbclid en GHL: %d/%d", dict(match_counter), n_fbclid, len(leads))
    limitations.append(
        "El fbclid SÍ existe en GHL (en attributions/attributionSource, no en custom fields; "
        f"{n_fbclid} leads del rango lo traen), pero la API de Meta NO devuelve el fbclid de "
        "cada lead en ningún breakdown de Insights: no hay clave común, así que el match "
        "exacto por fbclid es imposible por diseño de la API, no por falta de dato.")
    limitations.append(
        "El match exacto que sí funciona es el id numérico de Meta que GHL guarda en "
        "utm_term/utm_id: verificado contra la API, es el ID del CONJUNTO DE ANUNCIOS "
        f"(adset), no del anuncio. Cruces logrados: {match_counter.get('adset_id', 0)} por "
        f"adset_id, {match_counter.get('ad_id', 0)} por ad_id, "
        f"{match_counter.get('utm_campaign', 0)} por nombre de campaña (fallback). "
        "Por tanto el cruce lead↔creatividad concreta NO es posible: se atribuye hasta "
        "conjunto de anuncios.")
    limitations.append(
        "GHL no expone historial de cambios de etapa: el funnel es una foto de la etapa "
        "ACTUAL. Un lead en 'Cita Agendada' cuenta como que pasó por 'Lead Contactado'; "
        "las tasas de conversión son cotas inferiores, no flujos históricos.")
    limitations.append(
        "La fecha de Won usa lastStatusChangeAt de la opportunity (proxy: es el último "
        "cambio de status, no un histórico auditado).")

    def reached(lead, stage_name):
        if lead["status"] == "won":
            return True
        if lead["stage_name"] in NON_FUNNEL_STAGES:
            return False
        return stage_pos.get(lead["stage_name"], -1) >= stage_pos.get(stage_name, 99)

    # ---------- 4) Appointments
    cals = ghl.calendars()
    events = []
    for c in cals:
        evs = ghl.events(c["id"], dt_from, dt_to)
        for e in evs:
            e["_calendar"] = c.get("name", c["id"])
        events.extend(evs)
        time.sleep(0.11)
    st_count = Counter((e.get("appointmentStatus") or "?").lower() for e in events)
    log.info("Appointments en rango: %d — estados: %s", len(events), dict(st_count))
    now_utc = datetime.now(timezone.utc)
    past = [e for e in events
            if (parse_iso(e.get("startTime")) or now_utc) < now_utc]
    past_marked = [e for e in past if (e.get("appointmentStatus") or "").lower() in ("showed", "noshow")]
    showed = st_count.get("showed", 0)
    noshow = st_count.get("noshow", 0)
    show_rate_ok = (showed + noshow) >= 5
    unmarked_pct = 1 - div(len(past_marked), len(past)) if past else None
    log.info("Validación citas: pasadas=%d, marcadas showed/noshow=%d (%.0f%% sin marcar)",
             len(past), len(past_marked), (unmarked_pct or 0) * 100)
    if not show_rate_ok:
        warnings.append(
            f"El equipo NO marca el resultado de las reuniones (solo {showed + noshow} citas "
            "en Showed/No Show). El show rate y las métricas derivadas NO son calculables "
            "y se omiten del dashboard.")
    elif unmarked_pct and unmarked_pct > 0.3:
        warnings.append(
            f"El {fpct(unmarked_pct, 0)} de las citas ya pasadas sigue sin marcar como "
            "Showed/No Show (quedan en Confirmed). El show rate se calcula solo sobre las "
            "marcadas y puede estar sesgado.")

    users = {u.get("id"): (u.get("name") or f"{u.get('firstName','')} {u.get('lastName','')}".strip())
             for u in ghl.users()}

    # contacto → lead (para atribuir citas a campañas)
    lead_by_contact = {}
    for l in leads:
        if l["contact_id"] and l["contact_id"] not in lead_by_contact:
            lead_by_contact[l["contact_id"]] = l
    ev_mapped = 0
    for e in events:
        l = lead_by_contact.get(e.get("contactId"))
        e["_lead"] = l
        if l:
            ev_mapped += 1
    log.info("Citas atribuibles a un lead del rango: %d/%d", ev_mapped, len(events))

    # ---------- agregaciones por campaña
    def blank():
        return {"spend": 0.0, "meta_leads": None, "leads": 0,
                **{s: 0 for s in FUNNEL_STAGES}, "won": 0, "lost": 0,
                "appt_sched": 0, "appt_showed": 0, "appt_noshow": 0, "appt_cancel": 0,
                "showed_won": 0}

    camps: dict[str, dict] = defaultdict(blank)
    for r in camp_rows:
        c = camps[r["campaign_id"]]
        c["name"] = r["campaign_name"]
        c["spend"] = float(r.get("spend", 0))
        c["meta_leads"], _ = meta_leads(r)  # None si Meta no reporta ningún action_type de lead
    UNMATCHED = {"meta_nomatch": "⚠ Meta sin match (no cruza con ninguna campaña)",
                 "otro_canal": "Otras fuentes (no Meta)",
                 "sin_atribucion": "Sin atribución en GHL"}
    for key, name in UNMATCHED.items():
        camps[key]["name"] = name
    for l in leads:
        key = l["campaign_id"] or (
            "meta_nomatch" if l["att"]["source_kind"] == "meta" else l["att"]["source_kind"])
        c = camps[key]
        c.setdefault("name", key)
        c["leads"] += 1
        for s in FUNNEL_STAGES:
            if reached(l, s):
                c[s] += 1
        if l["status"] == "won":
            c["won"] += 1
        elif l["status"] == "lost":
            c["lost"] += 1
    for e in events:
        l = e.get("_lead")
        if not l:
            continue
        key = l["campaign_id"] or (
            "meta_nomatch" if l["att"]["source_kind"] == "meta" else l["att"]["source_kind"])
        c = camps[key]
        st = (e.get("appointmentStatus") or "").lower()
        c["appt_sched"] += 1
        if st == "showed":
            c["appt_showed"] += 1
            if l["status"] == "won":
                c["showed_won"] += 1
        elif st == "noshow":
            c["appt_noshow"] += 1
        elif st == "cancelled":
            c["appt_cancel"] += 1

    matched_keys = [key for key in camps if key not in UNMATCHED]
    ghl_matched_leads = sum(camps[key]["leads"] for key in matched_keys)
    total_meta_leads = sum(c["meta_leads"] for key, c in camps.items()
                           if key not in UNMATCHED and c["meta_leads"] is not None)
    campaigns_no_meta_leads = [c["name"] for key, c in camps.items()
                               if key not in UNMATCHED and c["meta_leads"] is None and c["spend"]]
    if campaigns_no_meta_leads:
        limitations.append(
            "Meta no reporta ningún action_type de lead para estas campañas, así que su "
            "'Leads (Meta)' aparece como n/d, no como 0: " +
            ", ".join(campaigns_no_meta_leads) + ". La comparación Meta vs GHL solo es "
            "válida en las campañas que sí reportan leads.")
    total_spend = sum(c["spend"] for c in camps.values())
    nomatch_meta = camps["meta_nomatch"]["leads"] + camps["sin_atribucion"]["leads"]
    pct_sin_match = div(nomatch_meta, len(leads)) if leads else None

    # ---------- por gestor
    by_user = defaultdict(lambda: {"sched": 0, "showed": 0, "noshow": 0, "won_after": 0})
    for e in events:
        uid = e.get("assignedUserId") or "—"
        u = by_user[uid]
        st = (e.get("appointmentStatus") or "").lower()
        u["sched"] += 1
        if st == "showed":
            u["showed"] += 1
            l = e.get("_lead")
            if l and l["status"] == "won":
                u["won_after"] += 1
        elif st == "noshow":
            u["noshow"] += 1

    # ---------- lag lead → reunión
    lags = []
    for e in events:
        l = e.get("_lead")
        st_dt = parse_iso(e.get("startTime"))
        if l and l["created"] and st_dt:
            d = (st_dt - l["created"]).total_seconds() / 86400
            if 0 <= d < 365:
                lags.append(d)
    lag_mean = div(sum(lags), len(lags))

    # ---------- series temporales
    def bucketize(keyfn):
        """Series restringidas a lo atribuido a Meta: mezclar los leads sin atribución
        con el gasto de Meta daría un CPL y un CAC artificialmente bajos."""
        spend_b, leads_b, won_b = defaultdict(float), defaultdict(int), defaultdict(int)
        sh_b, ns_b = defaultdict(int), defaultdict(int)
        for r in daily_rows:
            d = parse_iso(r["date_start"] + "T00:00:00+00:00")
            spend_b[keyfn(d)] += float(r.get("spend", 0))
        for l in leads:
            if not l["campaign_id"]:
                continue
            if l["created"]:
                leads_b[keyfn(l["created"])] += 1
            if l["status"] == "won" and l["status_changed"]:
                won_b[keyfn(l["status_changed"])] += 1
        for e in events:
            l = e.get("_lead")
            if not (l and l["campaign_id"]):
                continue
            d = parse_iso(e.get("startTime"))
            st = (e.get("appointmentStatus") or "").lower()
            if d and st in ("showed", "noshow"):
                (sh_b if st == "showed" else ns_b)[keyfn(d)] += 1
        keys = sorted(set(spend_b) | set(leads_b) | set(won_b) | set(sh_b) | set(ns_b))
        rows = []
        for k in keys:
            sp, ld, wn = spend_b.get(k, 0), leads_b.get(k, 0), won_b.get(k, 0)
            sh, ns = sh_b.get(k, 0), ns_b.get(k, 0)
            rows.append({"k": k, "spend": sp, "leads": ld, "won": wn,
                         "cpl": div(sp, ld), "show_rate": div(sh, sh + ns) if (sh + ns) else None,
                         "cac": div(sp, wn)})
        return rows

    weekly = bucketize(week_key)
    monthly = bucketize(month_key)

    # ---------- 6) Inversores y retorno (ventana larga)
    returns = None
    if args.ret_months > 0:
        ret_from = (dt_from.replace(day=1) - timedelta(days=31 * args.ret_months)).replace(day=1)
        cache_dir = out_dir / ".cache"
        if args.no_cache and cache_dir.is_dir():
            for f in cache_dir.glob("*.json"):
                f.unlink()
            log.info("Caché de la ventana larga borrada (--no-cache)")
        log.info("Análisis de retorno desde %s hasta %s", ret_from.date(), dt_to.date())
        returns = analyze_returns(ghl, meta, pipeline["id"], ret_from, dt_to,
                                  cache_dir, limitations, warnings)

    meetings = None
    if returns:
        meetings = analyze_meetings(ghl, meta, returns, dt_to, out_dir / ".cache",
                                    users, limitations, warnings)

    # ---------- 5) Análisis dedicado de una campaña (--campaign)
    campaign_focus = None
    if args.campaign:
        campaign_focus = analyze_campaign(
            args.campaign, [t.strip() for t in args.tags.split(",") if t.strip()],
            camp_rows, leads, contacts, events, ghl, limitations, warnings, dt_from, dt_to,
            ad_rows=ad_rows, returns=returns)

    # ---------- HTML
    html = render_html(
        ts=ts, dfrom=args.dfrom, dto=args.dto, currency=currency,
        acct_name=acct.get("name", ""), pipeline_name=pipeline["name"],
        warnings=warnings, limitations=limitations,
        camp_rows=camp_rows, ad_rows=ad_rows, camps=camps, UNMATCHED=UNMATCHED,
        leads_total=len(leads), pct_sin_match=pct_sin_match,
        total_meta_leads=total_meta_leads, ghl_matched_leads=ghl_matched_leads,
        total_spend=total_spend,
        events=events, st_count=st_count, show_rate_ok=show_rate_ok,
        showed=showed, noshow=noshow, unmarked_pct=unmarked_pct,
        by_user=by_user, users=users, lag_mean=lag_mean, ev_mapped=ev_mapped,
        weekly=weekly, monthly=monthly, stage_pos=stage_pos, focus=campaign_focus,
        returns=returns, meetings=meetings,
    )
    out_path = Path(args.out) if args.out else out_dir / f"dashboard_{args.dfrom}_{args.dto}.html"
    out_path.write_text(html, encoding="utf-8")
    log.info("HTML generado: %s", out_path)
    log.info("Log de ejecución: %s", log_path)
    print(f"\n✅ Dashboard: {out_path}\n📄 Log: {log_path}")


# ---------------------------------------------------------------- render

CSS = """
:root{--surface:#fcfcfb;--page:#f9f9f7;--ink:#0b0b0b;--ink2:#52514e;--muted:#898781;
--grid:#e1e0d9;--axis:#c3c2b7;--s1:#2a78d6;--s2:#eb6834;--s3:#1baf7a;--s4:#eda100;
--s5:#e87ba4;--good:#0ca30c;--warn:#fab219;--serious:#ec835a;--critical:#d03b3b;
--border:rgba(11,11,11,.10)}
*{box-sizing:border-box}
body{margin:0;background:var(--page);color:var(--ink);
font:14px/1.5 system-ui,-apple-system,"Segoe UI",sans-serif;padding:28px 20px 60px}
main{max-width:1180px;margin:0 auto}
h1{font-size:22px;margin:0 0 2px}
h2{font-size:17px;margin:38px 0 4px;padding-top:18px;border-top:1px solid var(--grid)}
h3{font-size:14px;margin:20px 0 6px;color:var(--ink2)}
.sub{color:var(--muted);font-size:12.5px;margin:0 0 6px}
.muted{color:var(--muted)}
.card{background:var(--surface);border:1px solid var(--border);border-radius:10px;
padding:14px 16px;margin:12px 0}
.warnbox{border-left:4px solid var(--critical);background:#fdf3f2}
.limitbox{border-left:4px solid var(--warn);background:#fdf9ee}
.warnbox p,.limitbox p{margin:4px 0}
.tablewrap{overflow-x:auto;background:var(--surface);border:1px solid var(--border);
border-radius:10px;margin:10px 0}
table{border-collapse:collapse;width:100%;font-size:12.5px}
th,td{padding:6px 9px;text-align:right;white-space:nowrap;border-bottom:1px solid var(--grid)}
th{color:var(--ink2);font-weight:600;background:var(--surface);position:sticky;top:0}
td:first-child,th:first-child{text-align:left;white-space:normal;min-width:160px}
tr.total td{font-weight:700;border-top:2px solid var(--axis)}
tr.special td{color:var(--ink2);font-style:italic}
td{font-variant-numeric:tabular-nums}
.tiles{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:10px;margin:12px 0}
.tile{background:var(--surface);border:1px solid var(--border);border-radius:10px;padding:12px 14px}
.tile .v{font-size:26px;font-weight:700;line-height:1.15}
.tile .l{font-size:11.5px;color:var(--muted);margin-top:2px}
.charts{display:grid;grid-template-columns:repeat(auto-fit,minmax(340px,1fr));gap:14px}
.chart{background:var(--surface);border:1px solid var(--border);border-radius:10px;padding:12px 14px;overflow-x:auto}
.chart h3{margin:0 0 8px}
.badge{display:inline-block;padding:1px 8px;border-radius:99px;font-size:11px;font-weight:600}
.badge.bad{background:#fbe4e3;color:#8f1f1f}.badge.ok{background:#e2f4e2;color:#0a5c0a}
details summary{cursor:pointer;color:var(--ink2);font-weight:600;margin:8px 0}
footer{margin-top:40px;color:var(--muted);font-size:12px}
"""


def render_html(**k):
    warnings, limitations = k["warnings"], k["limitations"]
    cur = "€" if k["currency"] == "EUR" else k["currency"]

    def money(x, dec=0):
        return "—" if x is None else fnum(x, dec) + f" {cur}"

    H = []
    H.append(f"""<!DOCTYPE html><html lang="es"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Meta × GHL — {esc(k['dfrom'])} a {esc(k['dto'])}</title>
<style>{CSS}</style></head><body><main>
<h1>Dashboard Meta Ads × GoHighLevel — Reental</h1>
<p class="sub">Rango de datos: <b>{esc(k['dfrom'])} → {esc(k['dto'])}</b> ·
Generado: {k['ts']:%Y-%m-%d %H:%M} · Cuenta Meta: {esc(k['acct_name'])} ({esc(k['currency'])}) ·
Pipeline GHL: {esc(k['pipeline_name'])}</p>""")

    # Cada sección cubre un periodo distinto porque cada fuente tiene su propia historia.
    # Sin esto es fácil leer una cifra de la sección 7 creyendo que es del rango de arriba.
    vent = [("1 · Meta en bruto", f"{k['dfrom']} → {k['dto']}", "el rango que pediste"),
            ("2 · Datos cruzados", f"{k['dfrom']} → {k['dto']}", "el rango que pediste"),
            ("3 · Reuniones del rango", f"{k['dfrom']} → {k['dto']}", "el rango que pediste"),
            ("4 · Evolución", f"{k['dfrom']} → {k['dto']}", "el rango que pediste")]
    if k.get("focus"):
        vent.append(("5 · Campaña", f"{k['dfrom']} → {k['dto']}",
                     "el rango que pediste; la cobertura de etiquetas mira todo 2026"))
    if k.get("returns"):
        R = k["returns"]
        vent.append(("6 · Inversores y retorno",
                     f"{R['data_start']:%Y-%m-%d} → {R['to']:%Y-%m-%d}",
                     "ventana larga, recortada al inicio de los datos del pipeline"))
    if k.get("meetings"):
        M = k["meetings"]
        vent.append(("7 · Eficiencia de reuniones",
                     f"{M['first']:%Y-%m-%d} → {M['to']:%Y-%m-%d}",
                     "recortada a la primera cita que existe en los calendarios"))
    H.append('<div class="card"><b>Periodo que cubre cada sección</b>'
             '<p class="muted">No todas usan el mismo: cada fuente tiene su propia historia '
             'disponible.</p><div class="tablewrap"><table><thead><tr><th>Sección</th>'
             '<th>Periodo</th><th>Por qué</th></tr></thead><tbody>'
             + "".join(f"<tr><td>{esc(a)}</td><td>{esc(b)}</td><td>{esc(c)}</td></tr>"
                       for a, b, c in vent)
             + "</tbody></table></div></div>")

    if warnings:
        H.append('<div class="card warnbox"><b>⚠ Avisos de validación</b>')
        H.extend(f"<p>{esc(w)}</p>" for w in warnings)
        H.append("</div>")
    if limitations:
        H.append('<div class="card limitbox"><b>Limitaciones de los datos (no son estimaciones: '
                 'lo que no se puede validar, no se presenta como cifra)</b>')
        H.extend(f"<p>· {esc(w)}</p>" for w in limitations)
        H.append("</div>")

    # ---------------- Sección 1: Meta en bruto
    H.append("<h2>1 · Meta en bruto (referencia de control contra Ads Manager)</h2>"
             "<p class='sub'>Datos tal cual salen de la API de Meta, sin cruzar ni interpretar.</p>")

    def meta_table(rows, with_ad=False):
        cols = (["Campaña"] + (["Ad"] if with_ad else []) +
                ["Spend", "Impresiones", "Alcance", "Frec.", "Clics", "CTR", "CPM", "CPC",
                 "Leads (Meta)", "CPL Meta"])
        t = ['<div class="tablewrap"><table><thead><tr>' +
             "".join(f"<th>{c}</th>" for c in cols) + "</tr></thead><tbody>"]
        tot = defaultdict(float)
        for r in sorted(rows, key=lambda r: -float(r.get("spend", 0))):
            ml, _ = meta_leads(r)
            sp = float(r.get("spend", 0))
            cells = [esc(r.get("campaign_name"))]
            if with_ad:
                cells.append(esc(r.get("ad_name")))
            cells += [money(sp, 2), fnum(float(r.get("impressions", 0)), 0),
                      fnum(float(r.get("reach", 0)), 0), fnum(float(r.get("frequency", 0)), 2),
                      fnum(float(r.get("clicks", 0)), 0), fnum(float(r.get("ctr", 0)), 2) + " %",
                      money(float(r.get("cpm", 0)), 2), money(float(r.get("cpc", 0) or 0), 2),
                      fnum(ml, 0) if ml is not None else "—",
                      money(div(sp, ml), 2) if ml else "—"]
            t.append("<tr>" + "".join(f"<td>{c}</td>" for c in cells) + "</tr>")
            tot["spend"] += sp
            tot["imp"] += float(r.get("impressions", 0))
            tot["clicks"] += float(r.get("clicks", 0))
            tot["leads"] += ml or 0
        t.append(f'<tr class="total"><td>TOTAL</td>{"<td></td>" if with_ad else ""}'
                 f'<td>{money(tot["spend"], 2)}</td><td>{fnum(tot["imp"], 0)}</td>'
                 f'<td colspan="2" style="color:var(--muted)">alcance no sumable</td>'
                 f'<td>{fnum(tot["clicks"], 0)}</td>'
                 f'<td>{fnum(div(tot["clicks"], tot["imp"] / 100) or 0, 2)} %</td>'
                 f'<td>{money(div(tot["spend"], tot["imp"] / 1000), 2)}</td>'
                 f'<td>{money(div(tot["spend"], tot["clicks"]), 2)}</td>'
                 f'<td>{fnum(tot["leads"], 0)}</td>'
                 f'<td>{money(div(tot["spend"], tot["leads"]), 2)}</td></tr>')
        t.append("</tbody></table></div>")
        return "".join(t)

    H.append("<h3>Por campaña</h3>" + meta_table(k["camp_rows"]))
    H.append("<details><summary>Por anuncio (ad) — " + str(len(k["ad_rows"])) +
             " filas</summary>" + meta_table(k["ad_rows"], with_ad=True) + "</details>")

    # ---------------- Sección 2: cruce
    H.append("<h2>2 · Datos cruzados Meta × GHL (lead a lead)</h2>"
             "<p class='sub'>Match exacto por el id de Meta que GHL guarda en utm_term/utm_id "
             "(verificado: es el <b>adset_id</b>); fallback por nombre de campaña (utm_campaign). "
             "Funnel = etapa ACTUAL del pipeline, no historial.</p>")
    camps, UNM = k["camps"], k["UNMATCHED"]
    stage_short = {"New Lead": "Leads", "Lead Contactado": "Contactado",
                   "Cita Agendada": "Agendado", "Seguimiento": "Follow Up"}
    cols = ["Campaña", "Spend", "Leads GHL", "CPL real"]
    for s in FUNNEL_STAGES[1:]:
        cols += [stage_short[s], "%→", f"CAC {stage_short[s]}"]
    cols += ["Won", "%→", "CAC Won", "Lost", "Leads Meta", "Δ Meta−GHL"]
    t = ['<div class="tablewrap"><table><thead><tr>' +
         "".join(f"<th>{c}</th>" for c in cols) + "</tr></thead><tbody>"]
    order = sorted([key for key in camps if key not in UNM],
                   key=lambda key: -camps[key]["spend"]) + [key for key in UNM if camps[key]["leads"]]
    tot = defaultdict(float)
    for key in order:
        c = camps[key]
        if not c["leads"] and not c["spend"]:
            continue
        is_special = key in UNM
        sp = c["spend"] if not is_special else 0
        row = [esc(c.get("name", key)), money(sp, 0) if not is_special else "—",
               fnum(c["leads"], 0), money(div(sp, c["leads"]), 2) if not is_special else "—"]
        prev = c["leads"]
        for s in FUNNEL_STAGES[1:]:
            n = c[s]
            row += [fnum(n, 0), fpct(div(n, prev)) if prev else "—",
                    money(div(sp, n), 0) if (n and not is_special) else "—"]
            prev = n
        ml = c["meta_leads"]
        row += [fnum(c["won"], 0), fpct(div(c["won"], c["Seguimiento"])) if c["Seguimiento"] else "—",
                money(div(sp, c["won"]), 0) if (c["won"] and not is_special) else "—",
                fnum(c["lost"], 0),
                ("—" if is_special else "n/d" if ml is None else fnum(ml, 0)),
                ("—" if (is_special or ml is None) else fnum(ml - c["leads"], 0))]
        cls = ' class="special"' if is_special else ""
        t.append(f"<tr{cls}>" + "".join(f"<td>{x}</td>" for x in row) + "</tr>")
        if is_special:
            continue  # las filas sin match NO entran en el TOTAL: diluirían el CPL/CAC real
        tot["spend"] += sp
        if ml is not None:
            tot["meta_leads"] += ml
        tot["leads"] += c["leads"]
        for s in FUNNEL_STAGES[1:]:
            tot[s] += c[s]
        tot["won"] += c["won"]
        tot["lost"] += c["lost"]
    row = ["TOTAL campañas Meta cruzadas", money(tot["spend"], 0), fnum(tot["leads"], 0),
           money(div(tot["spend"], tot["leads"]), 2)]
    prev = tot["leads"]
    for s in FUNNEL_STAGES[1:]:
        row += [fnum(tot[s], 0), fpct(div(tot[s], prev)), money(div(tot["spend"], tot[s]), 0)]
        prev = tot[s]
    row += [fnum(tot["won"], 0), fpct(div(tot["won"], tot["Seguimiento"])),
            money(div(tot["spend"], tot["won"]), 0), fnum(tot["lost"], 0),
            fnum(tot["meta_leads"], 0), fnum(tot["meta_leads"] - tot["leads"], 0)]
    t.append('<tr class="total">' + "".join(f"<td>{x}</td>" for x in row) + "</tr></tbody></table></div>")
    H.append("".join(t))
    H.append("<p class='sub'>El TOTAL suma <b>solo las campañas de Meta cruzadas</b>. Las filas en "
             "cursiva (sin match / otras fuentes) quedan fuera a propósito: incluirlas repartiría "
             "el gasto de Meta entre leads que no vienen de Meta y produciría un CPL y un CAC "
             "artificialmente bajos.</p>")

    pct = k["pct_sin_match"]
    badge = ('<span class="badge bad">salud del tracking: revisar</span>'
             if (pct or 0) > 0.25 else '<span class="badge ok">salud del tracking: aceptable</span>')
    H.append(f"""<div class="card"><b>Salud del tracking</b> {badge}
<p>Leads de GHL sin match con una campaña de Meta (sin atribución o con atribución Meta
que no cruza): <b>{fnum(k['camps']['meta_nomatch']['leads'] + k['camps']['sin_atribucion']['leads'], 0)}
de {fnum(k['leads_total'], 0)}</b> ({fpct(pct)}).</p>
<p>Leads que reporta Meta en el rango (solo campañas que reportan action_type de lead):
<b>{fnum(k['total_meta_leads'], 0)}</b> · Leads de GHL cruzados con una campaña de Meta:
<b>{fnum(k['ghl_matched_leads'], 0)}</b> · Diferencia:
<b>{fnum(k['total_meta_leads'] - k['ghl_matched_leads'], 0)}</b>.
Una diferencia positiva significa que Meta cuenta conversiones que no llegan al CRM
(pixel, widgets de booking); una negativa, que hay leads en el CRM cuya conversión Meta no
registró como lead.</p></div>""")

    # ---------------- Sección 3: reuniones
    H.append("<h2>3 · Éxito de las reuniones</h2>"
             "<p class='sub'>Fuente: GHL Calendars/events (estado real de cada cita). "
             f"Citas del rango atribuibles a un lead del rango: {k['ev_mapped']}/{len(k['events'])}.</p>")
    sc = k["st_count"]
    total_appts = sum(sc.values())
    show_rate = div(k["showed"], k["showed"] + k["noshow"]) if k["show_rate_ok"] else None
    showed_won = sum(c["showed_won"] for c in camps.values())
    close_rate = div(showed_won, sum(c["appt_showed"] for c in camps.values())) if k["show_rate_ok"] else None
    cost_sched = div(k["total_spend"], sum(c["appt_sched"] for key, c in camps.items() if key not in UNM))
    cost_showed = div(k["total_spend"], sum(c["appt_showed"] for key, c in camps.items() if key not in UNM)) \
        if k["show_rate_ok"] else None
    tiles = [
        (fnum(total_appts, 0), "Reuniones agendadas (rango)"),
        (fnum(sc.get("showed", 0), 0), "Celebradas (Showed)"),
        (fnum(sc.get("noshow", 0), 0), "No presentados"),
        (fnum(sc.get("cancelled", 0), 0), "Canceladas"),
        (fpct(show_rate) if show_rate is not None else "no calculable", "Show rate (Showed / Showed+No Show)"),
        (money(cost_sched, 0), "Coste por reunión agendada*"),
        (money(cost_showed, 0) if cost_showed else "no calculable", "Coste por reunión celebrada*"),
        (fpct(close_rate) if close_rate is not None else "no calculable", "Cierre post-reunión (Showed → Won)"),
        (fnum(k["lag_mean"], 1) + " días" if k["lag_mean"] is not None else "—",
         "Lag medio lead → reunión"),
    ]
    H.append('<div class="tiles">' + "".join(
        f'<div class="tile"><div class="v">{v}</div><div class="l">{l}</div></div>'
        for v, l in tiles) + "</div>")
    H.append("<p class='sub'>* Spend Meta del rango ÷ citas de leads atribuidos a Meta. "
             "Distribución completa de estados: " +
             ", ".join(f"{s}: {n}" for s, n in sc.most_common()) + ".</p>")

    if k["unmarked_pct"] is not None and total_appts:
        H.append(f"<p class='sub'>Citas ya pasadas sin resultado marcado (siguen en Confirmed): "
                 f"<b>{fpct(k['unmarked_pct'], 0)}</b> — estas citas no cuentan ni como Showed ni como No Show.</p>")

    # por campaña
    t = ['<div class="tablewrap"><table><thead><tr><th>Campaña de origen</th><th>Agendadas</th>'
         '<th>Showed</th><th>No Show</th><th>Canceladas</th><th>Show rate</th>'
         '<th>Coste/agendada</th><th>Coste/celebrada</th><th>Showed→Won</th></tr></thead><tbody>']
    for key in order:
        c = camps[key]
        if not c["appt_sched"]:
            continue
        is_special = key in UNM
        sp = c["spend"] if not is_special else None
        sr = div(c["appt_showed"], c["appt_showed"] + c["appt_noshow"]) \
            if (c["appt_showed"] + c["appt_noshow"]) else None
        t.append("<tr{}>".format(' class="special"' if is_special else "") + "".join(f"<td>{x}</td>" for x in [
            esc(c.get("name", key)), fnum(c["appt_sched"], 0), fnum(c["appt_showed"], 0),
            fnum(c["appt_noshow"], 0), fnum(c["appt_cancel"], 0),
            fpct(sr) if (sr is not None and k["show_rate_ok"]) else "—",
            money(div(sp, c["appt_sched"]), 0) if sp else "—",
            money(div(sp, c["appt_showed"]), 0) if (sp and c["appt_showed"] and k["show_rate_ok"]) else "—",
            (fpct(div(c["showed_won"], c["appt_showed"])) if (c["appt_showed"] and k["show_rate_ok"]) else "—"),
        ]) + "</tr>")
    t.append("</tbody></table></div>")
    H.append("<h3>Por campaña de origen</h3>" + "".join(t))

    # por gestor
    t = ['<div class="tablewrap"><table><thead><tr><th>Gestor (assignedUserId)</th><th>Citas</th>'
         '<th>Showed</th><th>No Show</th><th>Show rate</th><th>Won tras Showed</th>'
         '<th>Cierre post-reunión</th></tr></thead><tbody>']
    for uid, u in sorted(k["by_user"].items(), key=lambda x: -x[1]["sched"]):
        name = k["users"].get(uid) or uid
        sr = div(u["showed"], u["showed"] + u["noshow"]) if (u["showed"] + u["noshow"]) else None
        t.append("<tr>" + "".join(f"<td>{x}</td>" for x in [
            esc(name), fnum(u["sched"], 0), fnum(u["showed"], 0), fnum(u["noshow"], 0),
            fpct(sr) if (sr is not None and k["show_rate_ok"]) else "—",
            fnum(u["won_after"], 0),
            fpct(div(u["won_after"], u["showed"])) if (u["showed"] and k["show_rate_ok"]) else "—",
        ]) + "</tr>")
    t.append("</tbody></table></div>")
    H.append("<h3>Por gestor</h3>" + "".join(t) +
             "<p class='sub'>El 'Won tras Showed' usa el status actual de la opportunity del "
             "contacto; sin historial de etapas no se puede acotar la ventana temporal del cierre.</p>")

    # ---------------- Sección 4: evolución
    H.append("<h2>4 · Evolución temporal — ¿mejora o empeora?</h2>"
             "<p class='sub'>Series semanales (ISO), restringidas a <b>lo atribuido a Meta</b> "
             "para que CPL y CAC sean comparables con el gasto. Leads por fecha de creación en "
             "GHL; Won por fecha del último cambio de status; show rate por fecha de la cita. "
             "Las últimas semanas del rango tienen CAC inflado por maduración incompleta: un "
             "lead captado esta semana aún no ha tenido tiempo de cerrar.</p>")
    wk = k["weekly"]
    charts = [
        ("Spend semanal", "bar", "--s1", [(r["k"][5:], r["spend"]) for r in wk], lambda v: money(v, 0)),
        ("CPL real semanal (spend / leads GHL)", "line", "--s2",
         [(r["k"][5:], r["cpl"]) for r in wk], lambda v: money(v, 1)),
        ("Show rate semanal", "line", "--s3",
         [(r["k"][5:], (r["show_rate"] * 100 if r["show_rate"] is not None else None)) for r in wk],
         lambda v: fnum(v, 0) + " %"),
        ("Won por semana", "bar", "--s5", [(r["k"][5:], r["won"]) for r in wk], lambda v: fnum(v, 0)),
        ("CAC final semanal (spend / Won)", "line", "--s4",
         [(r["k"][5:], r["cac"]) for r in wk], lambda v: money(v, 0)),
    ]
    colors = {"--s1": "#2a78d6", "--s2": "#eb6834", "--s3": "#1baf7a",
              "--s4": "#eda100", "--s5": "#e87ba4"}
    if not k["show_rate_ok"]:
        charts = [c for c in charts if "Show rate" not in c[0]]
    H.append('<div class="charts">')
    for title, kind, cvar, pts, fmt in charts:
        H.append(f'<div class="chart"><h3>{esc(title)}</h3>{svg_chart(pts, colors[cvar], kind, fmt)}</div>')
    H.append("</div>")

    t = ['<div class="tablewrap"><table><thead><tr><th>Mes</th><th>Spend</th><th>Leads GHL</th>'
         '<th>CPL real</th><th>Show rate</th><th>Won</th><th>CAC final</th></tr></thead><tbody>']
    for r in k["monthly"]:
        t.append("<tr>" + "".join(f"<td>{x}</td>" for x in [
            esc(r["k"]), money(r["spend"], 0), fnum(r["leads"], 0), money(r["cpl"], 2),
            fpct(r["show_rate"]) if (r["show_rate"] is not None and k["show_rate_ok"]) else "—",
            fnum(r["won"], 0), money(r["cac"], 0)]) + "</tr>")
    t.append("</tbody></table></div>")
    H.append("<h3>Resumen mensual</h3>" + "".join(t))

    # ---------------- Sección 5: análisis de campaña
    f = k.get("focus")
    if f:
        H.append(f"<h2>5 · Análisis de campaña: {esc(f['name'])}</h2>")
        qual = sum(f["by_tag"].values())
        tiles = [
            (money(f["spend"], 0), "Inversión publicitaria"),
            (fnum(f["leads"], 0), "Leads totales en GHL (atribuidos)"),
            (money(div(f["spend"], f["leads"]), 2), "CPL real"),
            (fnum(qual, 0), "Leads cualificados (con etiqueta)"),
            (money(div(f["spend"], qual), 2) if qual else "—", "Coste por lead cualificado"),
            (fnum(f["sched"], 0), "Reuniones agendadas"),
            (money(div(f["spend"], f["sched"]), 0) if f["sched"] else "—", "Coste por reunión agendada"),
            (money(f["lifetime"]["won"][1], 0), "Capital captado (ventas ganadas)"),
            (money(f["lifetime"]["open"][1], 0), "Pipeline abierto (potencial)"),
        ]
        H.append('<div class="tiles">' + "".join(
            f'<div class="tile"><div class="v">{v}</div><div class="l">{l}</div></div>'
            for v, l in tiles) + "</div>")

        # capital — fuente: monetaryValue, el campo de importe nativo de la opportunity
        lt = f["lifetime"]
        H.append("<h3>Capital de la campaña</h3>"
                 "<p class='sub'>Fuente: <code>monetaryValue</code> de la opportunity, el campo "
                 "de importe nativo de GHL (verificado que es el único que existe: no hay otro "
                 "campo de importe ni en la opportunity ni en el contacto, y los campos "
                 "numéricos de tokens están vacíos en toda la location). Cubre <b>toda la vida "
                 "de la campaña</b>, no solo el rango del informe.</p>")
        etiquetas = {"won": "Ganadas — capital CAPTADO", "open": "Abiertas — pipeline potencial",
                     "lost": "Perdidas", "abandoned": "Abandonadas"}
        t = ['<div class="tablewrap"><table><thead><tr><th>Estado</th><th>Opportunities</th>'
             '<th>Importe (monetaryValue)</th></tr></thead><tbody>']
        for st_key in ("won", "open", "lost", "abandoned"):
            n, v = lt[st_key]
            t.append("<tr>" + "".join(f"<td>{x}</td>" for x in [
                esc(etiquetas[st_key]), fnum(n, 0), money(v, 0)]) + "</tr>")
        t.append('<tr class="total"><td>TOTAL</td>'
                 f'<td>{fnum(sum(n for n, _ in lt.values()), 0)}</td>'
                 f'<td>{money(sum(v for _, v in lt.values()), 0)}</td></tr></tbody></table></div>')
        H.append("".join(t))
        if lt["won"][0] == 0:
            H.append(f"""<div class="card warnbox"><b>Capital captado: {money(0, 0)}</b>
<p>No es que falte el dato: es que <b>ninguna de las {fnum(sum(n for n, _ in lt.values()), 0)}
opportunities de esta campaña está cerrada como ganada</b>. Sí hay
<b>{money(lt['open'][1], 0)}</b> asignados a oportunidades <b>abiertas</b> — dinero potencial
en negociación, que aún no ha entrado.</p></div>""")

        # cobertura de la etiqueta contra la encuesta (el control que faltaba)
        if f.get("n_survey"):
            cov = f["coverage_by_month"]
            t = [f"""<div class="card warnbox"><b>⚠ La etiqueta no es fiable como conteo de cualificados</b>
<p><b>{fnum(f['n_survey'], 0)}</b> contactos respondieron la encuesta de importe a invertir,
pero solo <b>{fnum(f['n_survey'] - f['n_survey_untagged'], 0)}</b> llevan una etiqueta
<code>inversor_*</code>: faltan <b>{fnum(f['n_survey_untagged'], 0)}</b>. La etiqueta la pone
un workflow que no cubre el histórico, así que contar cualificados por etiqueta los
infravalora. La fuente buena es la respuesta de la encuesta.</p>
<div class="tablewrap"><table><thead><tr><th>Mes de alta</th><th>Respondieron la encuesta</th>
<th>Con etiqueta</th><th>Cobertura</th></tr></thead><tbody>"""]
            for mk, (n_r, n_t) in cov.items():
                t.append("<tr>" + "".join(f"<td>{x}</td>" for x in [
                    esc(mk), fnum(n_r, 0), fnum(n_t, 0), fpct(div(n_t, n_r))]) + "</tr>")
            t.append("</tbody></table></div></div>")
            H.append("".join(t))

        # etiquetas: las dos vías de conteo
        t = ['<h3>Leads por etiqueta de cualificación</h3><div class="tablewrap"><table><thead><tr>'
             '<th>Etiqueta</th><th>Leads de esta campaña</th><th>% de los leads</th>'
             '<th>Coste por lead</th><th>Contactos con la etiqueta en toda la location</th>'
             '</tr></thead><tbody>']
        for tag, n in f["by_tag"].items():
            t.append("<tr>" + "".join(f"<td>{x}</td>" for x in [
                esc(tag), fnum(n, 0), fpct(div(n, f["leads"])) if f["leads"] else "—",
                money(div(f["spend"], n), 0) if n else "—",
                fnum(f["tag_totals"].get(tag, 0), 0)]) + "</tr>")
        t.append("<tr>" + "".join(f"<td>{x}</td>" for x in [
            "Sin etiqueta de cualificación", fnum(f["untagged"], 0),
            fpct(div(f["untagged"], f["leads"])) if f["leads"] else "—", "—", "—"]) + "</tr>")
        t.append(f'<tr class="total"><td>TOTAL leads de la campaña</td><td>{fnum(f["leads"], 0)}</td>'
                 f'<td>100,0 %</td><td>{money(div(f["spend"], f["leads"]), 2)}</td><td>—</td></tr>')
        t.append("</tbody></table></div>")
        H.append("".join(t))
        if f["tag_other_campaigns"]:
            H.append("<p class='sub'>Esas etiquetas también aparecen en contactos de otras "
                     "campañas: " + esc(", ".join(f"{c} ({n})" for c, n in f["tag_other_campaigns"]))
                     + ". Por eso el total por etiqueta de la location no se puede atribuir "
                       "entero a esta campaña.</p>")

        # intención declarada
        if f["intent"]:
            t = ['<h3>Importe que los leads declaran estar valorando invertir</h3>'
                 '<p class="sub">Respuesta de la encuesta. Es intención declarada, no dinero '
                 'aportado: no se suma ni se convierte a euros.</p>'
                 '<div class="tablewrap"><table><thead><tr><th>Tramo declarado</th><th>Leads</th>'
                 '<th>% de los que respondieron</th></tr></thead><tbody>']
            tot_i = sum(n for _, n in f["intent"])
            for val, n in f["intent"]:
                t.append("<tr>" + "".join(f"<td>{x}</td>" for x in [
                    esc(val), fnum(n, 0), fpct(div(n, tot_i))]) + "</tr>")
            t.append(f'<tr class="total"><td>Respondieron</td><td>{fnum(tot_i, 0)}</td>'
                     f'<td>de {fnum(f["leads"], 0)} leads</td></tr></tbody></table></div>')
            H.append("".join(t))

        # embudo y reuniones
        t = ['<h3>Reuniones y estado del embudo</h3><div class="tablewrap"><table><thead><tr>'
             '<th>Concepto</th><th>Nº</th><th>Coste unitario</th></tr></thead><tbody>']
        sr = div(f["showed"], f["showed"] + f["noshow"]) if (f["showed"] + f["noshow"]) else None
        filas = [("Reuniones agendadas", f["sched"], div(f["spend"], f["sched"])),
                 ("Celebradas (Showed)", f["showed"], div(f["spend"], f["showed"])),
                 ("No presentados", f["noshow"], None),
                 ("Canceladas", f["appt"].get("cancelled", 0), None),
                 ("Pendientes de marcar (Confirmed)", f["appt"].get("confirmed", 0), None)]
        for lab, n, cost in filas:
            t.append("<tr>" + "".join(f"<td>{x}</td>" for x in [
                esc(lab), fnum(n, 0), money(cost, 0) if (cost and k["show_rate_ok"]) else "—"]) + "</tr>")
        n_marked = f["showed"] + f["noshow"]
        sr_txt = (fpct(sr) if (sr is not None and k["show_rate_ok"] and n_marked >= 5)
                  else f"muestra insuficiente (solo {n_marked} citas marcadas)"
                  if n_marked else "no calculable")
        t.append(f'<tr><td>Show rate</td><td>{sr_txt}</td><td>—</td></tr>')
        t.append("</tbody></table></div>")
        H.append("".join(t))
        H.append("<h3>Etapa actual de los leads</h3><p class='sub'>" + esc(
            ", ".join(f"{s}: {n}" for s, n in sorted(f["stages"].items(), key=lambda x: -x[1]))
            or "sin datos") + "</p>")
        ml = f["meta_leads"]
        H.append(f"<p class='sub'>Contraste con Meta: la API reporta "
                 f"<b>{'n/d' if ml is None else fnum(ml, 0)}</b> leads para esta campaña frente a "
                 f"<b>{fnum(f['leads'], 0)}</b> en GHL.</p>")

    # ---------------- Sección 6: inversores y retorno real
    R = k.get("returns")
    if R:
        tot, mt, un = R["total"], R["meta_tag"], R["unattributed"]
        H.append(f"""<h2>6 · Inversores y retorno real ({R['from']:%Y-%m-%d} → {R['to']:%Y-%m-%d})</h2>
<p class='sub'>Ventana larga, independiente del rango de arriba. Un <b>inversor</b> es un
contacto con al menos una opportunity en estado WON; la <b>inversión</b> es la suma de su
monetaryValue, fechada por lastStatusChangeAt.</p>""")
        spend_cmp = R["total_spend"] - R["spend_before_data"]  # solo meses con datos de CRM
        roas_tag = div(mt["amount"], spend_cmp)
        tiles = [
            (money(spend_cmp, 0), f"Gasto en Meta desde {R['data_start']:%b %Y} (comparable)"),
            (fnum(len(tot["investors"]), 0), "Inversores totales (todo origen)"),
            (money(tot["amount"], 0), "Inversión total captada"),
            (fnum(len(mt["investors"]), 0), "Inversores con etiqueta meta_ads"),
            (money(mt["amount"], 0), "Inversión de inversores meta_ads"),
            (fnum(roas_tag, 2) + "×" if roas_tag else "—", "Retorno sobre gasto Meta (ROAS)"),
        ]
        H.append('<div class="tiles">' + "".join(
            f'<div class="tile"><div class="v">{v}</div><div class="l">{l}</div></div>'
            for v, l in tiles) + "</div>")
        H.append(f"""<div class="card warnbox"><b>⚠ Cómo leer el ROAS</b>
<p>Solo <b>{money(mt['amount'], 0)}</b> de los <b>{money(tot['amount'], 0)}</b> captados
corresponden a contactos con etiqueta <code>meta_ads</code>. El resto
(<b>{money(un['amount'], 0)}</b>, {fpct(div(un['amount'], tot['amount']), 0)} del total)
son ventas sin etiqueta ni atribución de campaña en el CRM: pueden venir de Meta y no
constar, o de cualquier otro origen. Ese ROAS es el <b>suelo de lo demostrable</b>, no el
retorno real de Meta.</p></div>""")

        # por mes
        t = ['<h3>Por mes</h3>'
             '<p class="sub">Ojo al criterio de cada columna: <b>«Inversores (todos)» e '
             '«Inversión total» NO están filtrados por origen</b> — son el negocio entero del '
             'pipeline (Meta, orgánico, referidos, altas manuales). Solo las columnas '
             '<b>meta_ads</b> y el ROAS filtran, y lo hacen por la etiqueta del contacto. '
             'La tabla por campaña de más abajo usa un tercer criterio: la atribución de '
             'campaña, no la etiqueta.</p>'
             '<div class="tablewrap"><table><thead><tr><th>Mes</th>'
             '<th>Gasto Meta</th><th>Inversores (todos)</th><th>Inversión total</th>'
             '<th>Inversores meta_ads</th><th>Inversión meta_ads</th><th>ROAS meta_ads</th>'
             '</tr></thead><tbody>']
        months = sorted(set(R["by_month"]) | set(R["spend_month"]))
        first_data = R["data_start"].strftime("%Y-%m")
        ts, ti, tm = 0.0, 0.0, 0.0
        for mk in months:
            m = R["by_month"].get(mk, {"won": 0, "amount": 0.0, "meta_amount": 0.0,
                                       "investors": set(), "meta_investors": set()})
            sp = R["spend_month"].get(mk, 0.0)
            ts += sp
            if mk < first_data:  # el CRM aún no registraba: sin datos, no cero
                t.append('<tr class="special">' + "".join(f"<td>{x}</td>" for x in [
                    esc(mk), money(sp, 0), "sin datos", "sin datos", "sin datos",
                    "sin datos", "sin datos"]) + "</tr>")
                continue
            ti += m["amount"]
            tm += m["meta_amount"]
            t.append("<tr>" + "".join(f"<td>{x}</td>" for x in [
                esc(mk), money(sp, 0), fnum(len(m["investors"]), 0), money(m["amount"], 0),
                fnum(len(m["meta_investors"]), 0), money(m["meta_amount"], 0),
                (fnum(div(m["meta_amount"], sp), 2) + "×") if sp else "—"]) + "</tr>")
        t.append('<tr class="total">' + "".join(f"<td>{x}</td>" for x in [
            "TOTAL (meses con datos)", money(spend_cmp, 0), fnum(len(tot["investors"]), 0),
            money(ti, 0), fnum(len(mt["investors"]), 0), money(tm, 0),
            (fnum(div(tm, spend_cmp), 2) + "×") if spend_cmp else "—"]) + "</tr></tbody></table></div>")
        if R["spend_before_data"]:
            t.append(f"<p class='sub'>Además se gastaron <b>{money(R['spend_before_data'], 0)}</b> "
                     f"en Meta antes del {R['data_start']:%d/%m/%Y}, cuando el pipeline aún no "
                     "registraba oportunidades. Ese gasto queda fuera del ROAS porque no hay "
                     "ventas con las que compararlo — no porque no produjera ninguna.</p>")
        H.append("".join(t))
        H.append('<div class="charts">'
                 f'<div class="chart"><h3>Inversión captada por mes</h3>'
                 f'{svg_chart([(mk[5:], R["by_month"][mk]["amount"] if mk in R["by_month"] and mk >= first_data else None) for mk in months], "#1baf7a", "bar", lambda v: money(v, 0))}'
                 f'<p class="sub">Los meses sin barra son meses sin datos en el CRM.</p></div>'
                 f'<div class="chart"><h3>Gasto en Meta por mes</h3>'
                 f'{svg_chart([(mk[5:], R["spend_month"].get(mk, 0)) for mk in months], "#2a78d6", "bar", lambda v: money(v, 0))}</div>'
                 '</div>')

        # qué parte del negocio es identificable como de Meta, y por qué criterio
        ov = R["overlap"]
        t = ['<h3>¿Cuántos de los inversores se pueden identificar como de Meta?</h3>'
             '<p class="sub">Los dos criterios posibles — la etiqueta <code>meta_ads</code> del '
             'contacto y la atribución de campaña — comparados sobre el total de inversores.</p>'
             '<div class="tablewrap"><table><thead><tr><th>Criterio</th><th>Inversores</th>'
             '<th>Inversión</th><th>% del capital</th></tr></thead><tbody>']
        filas = [("Etiqueta meta_ads y campaña identificada", "both"),
                 ("Solo etiqueta meta_ads (campaña perdida)", "tag_only"),
                 ("Solo campaña, sin etiqueta", "att_only"),
                 ("Ni etiqueta ni atribución — origen desconocido", "neither")]
        for lab, key in filas:
            o = ov[key]
            cls = ' class="special"' if key == "neither" else ""
            t.append(f"<tr{cls}>" + "".join(f"<td>{x}</td>" for x in [
                esc(lab), fnum(len(o["investors"]), 0), money(o["amount"], 0),
                fpct(div(o["amount"], tot["amount"]))]) + "</tr>")
        ident = sum(len(ov[k]["investors"]) for k in ("both", "tag_only", "att_only"))
        ident_amt = sum(ov[k]["amount"] for k in ("both", "tag_only", "att_only"))
        t.append('<tr class="total">' + "".join(f"<td>{x}</td>" for x in [
            "Identificable como Meta (unión)", fnum(ident, 0), money(ident_amt, 0),
            fpct(div(ident_amt, tot["amount"]))]) + "</tr></tbody></table></div>")
        H.append("".join(t))
        if R["utm_sources"]:
            H.append("<p class='sub'>De las ventas que conservan <code>utm_source</code>, los "
                     "valores encontrados son: " + esc(", ".join(f"{s} ({n})" for s, n in R["utm_sources"]))
                     + ". Que solo aparezcan fuentes de Meta no significa que Meta lo genere todo: "
                       "significa que el CRM solo conserva el origen cuando el lead entra por una "
                       "landing con UTMs, y ésas son las de Meta. Los demás canales entran sin rastro.</p>")

        # por campaña
        t = ['<h3>Inversores por campaña de origen</h3>'
             '<p class="sub">Campaña según la atribución del contacto en GHL. El gasto se '
             'empareja por nombre de campaña de Meta cuando coincide.</p>'
             '<div class="tablewrap"><table><thead><tr><th>Campaña</th><th>Inversores</th>'
             '<th>Ventas (won)</th><th>Inversión captada</th><th>Gasto Meta</th><th>ROAS</th>'
             '</tr></thead><tbody>']
        rows = sorted(R["by_camp"].items(), key=lambda x: -x[1]["amount"])
        for key, c in rows:
            sp = R["camp_spend"].get(key)
            t.append("<tr>" + "".join(f"<td>{x}</td>" for x in [
                esc(c.get("label", key)), fnum(len(c["investors"]), 0), fnum(c["won"], 0),
                money(c["amount"], 0), money(sp, 0) if sp else "—",
                (fnum(div(c["amount"], sp), 2) + "×") if sp else "—"]) + "</tr>")
        t.append('<tr class="special">' + "".join(f"<td>{x}</td>" for x in [
            "Sin atribución de campaña en el CRM", "—", fnum(un["won"], 0),
            money(un["amount"], 0), "—", "—"]) + "</tr>")
        t.append("</tbody></table></div>")
        H.append("".join(t))
        H.append(f"<p class='sub'>Base de datos del cálculo: {fnum(R['n_contacts'], 0)} contactos "
                 f"y {fnum(R['n_opps'], 0)} opportunities descargadas de la ventana.</p>")

    # ---------------- Sección 7: eficiencia de las reuniones (solo meta_ads)
    M = k.get("meetings")
    if M:
        amt = M["amount"]
        n_appt, n_showed = len(M["with_appt"]), len(M["showed"])
        inv_appt, inv_showed = M["inv_with_appt"], M["inv_showed"]
        H.append(f"""<h2>7 · Eficiencia de las reuniones — solo contactos <code>meta_ads</code></h2>
<p class='sub'><b>Periodo: {M['first']:%d/%m/%Y} → {M['to']:%d/%m/%Y}</b> — NO es el rango
{esc(k['dfrom'])} → {esc(k['dto'])} de las secciones de arriba. Arranca en la primera cita que
existe en los calendarios: antes de esa fecha no hay ni un registro.
{fnum(M['n_events'], 0)} citas de {fnum(n_appt, 0)} personas distintas con etiqueta
<code>meta_ads</code>.</p>""")
        conv_appt = div(len(inv_appt), n_appt)
        conv_showed = div(len(inv_showed), n_showed)
        tiles = [
            (fnum(n_appt, 0), "Personas con reunión agendada"),
            (fnum(n_showed, 0), "Asistieron (marcadas Showed)"),
            (fnum(len(inv_appt), 0), "De los que agendaron, invirtieron"),
            (fpct(conv_appt) if conv_appt is not None else "—", "Conversión reunión → inversión"),
            (fpct(conv_showed) if conv_showed is not None else "—", "Conversión asistió → invirtió"),
            (money(amt(inv_appt), 0), "Capital de quienes pasaron por reunión"),
            (money(div(M["spend"], n_appt), 0) if n_appt else "—", "Coste por reunión agendada"),
            (money(div(M["spend"], len(inv_appt)), 0) if inv_appt else "—",
             "Coste por inversor vía reunión"),
            (fnum(M["lag"], 1) + " días" if M["lag"] is not None else "—",
             "Lag medio reunión → inversión"),
        ]
        H.append('<div class="tiles">' + "".join(
            f'<div class="tile"><div class="v">{v}</div><div class="l">{l}</div></div>'
            for v, l in tiles) + "</div>")

        # embudo
        t = ['<h3>Embudo de la reunión</h3><div class="tablewrap"><table><thead><tr>'
             '<th>Etapa</th><th>Personas</th><th>% de la anterior</th><th>Invirtieron</th>'
             '<th>% que invierte</th><th>Capital</th></tr></thead><tbody>']
        etapas = [("Leads meta_ads dados de alta en la ventana", M["leads"], None, None),
                  ("Agendaron reunión", n_appt, M["leads"], M["with_appt"]),
                  ("Asistieron (Showed)", n_showed, n_appt, M["showed"])]
        prev = None
        for lab, n, base, ids in etapas:
            inv = M["inv_with_appt"] if ids is M["with_appt"] else (
                M["inv_showed"] if ids is M["showed"] else None)
            t.append("<tr>" + "".join(f"<td>{x}</td>" for x in [
                esc(lab), fnum(n, 0), fpct(div(n, base)) if base else "—",
                fnum(len(inv), 0) if inv is not None else "—",
                fpct(div(len(inv), n)) if (inv is not None and n) else "—",
                money(amt(inv), 0) if inv is not None else "—"]) + "</tr>")
        t.append("</tbody></table></div>")
        H.append("".join(t))

        # desglose por estado de la cita
        t = ['<h3>¿Quién invierte, según cómo acabó su reunión?</h3>'
             '<div class="tablewrap"><table><thead><tr><th>Estado de la cita</th>'
             '<th>Personas</th><th>Invirtieron</th><th>Tasa</th><th>Capital</th>'
             '</tr></thead><tbody>']
        for lab, ids, inv in [
                ("Asistieron (Showed)", M["showed"], M["inv_showed"]),
                ("No se presentaron (No Show)", M["noshow"], M["inv_noshow"]),
                ("Sin marcar (siguen en Confirmed)", M["unmarked"], M["inv_unmarked"]),
                ("Cancelaron", M["cancelled"], set())]:
            t.append("<tr>" + "".join(f"<td>{x}</td>" for x in [
                esc(lab), fnum(len(ids), 0), fnum(len(inv), 0),
                fpct(div(len(inv), len(ids))) if ids else "—", money(amt(inv), 0)]) + "</tr>")
        t.append("</tbody></table></div>"
                 "<p class='sub'>Las filas cuentan personas, no citas, y <b>pueden solaparse</b>: "
                 "quien tuvo dos reuniones (una asistida y otra sin marcar) aparece en ambas. "
                 "Por eso la suma de la columna «Invirtieron» supera el total de inversores.</p>")
        H.append("".join(t))

        # ¿hace falta la reunión?
        nm = M["inv_no_meeting"]
        H.append(f"""<div class="card"><b>¿Hace falta pasar por una reunión para invertir?</b>
<p>En esta ventana hay <b>{fnum(len(M['inv_window']), 0)}</b> inversores
<code>meta_ads</code>. De ellos, <b>{fnum(len(inv_appt), 0)}</b> pasaron por al menos una
reunión ({money(amt(inv_appt), 0)}) y <b>{fnum(len(nm), 0)}</b> invirtieron
<b>sin ninguna reunión registrada</b> ({money(amt(nm), 0)}).</p>
<p class="muted">Este contraste solo es válido dentro de la ventana con datos de calendario.
Los inversores que cerraron antes del {M['first']:%d/%m/%Y} están excluidos a propósito:
no tener cita registrada entonces no significa que no la tuvieran.</p></div>""")

        # por gestor
        t = ['<h3>Por gestor</h3><p class="sub">Solo citas de contactos meta_ads.</p>'
             '<div class="tablewrap"><table><thead><tr><th>Gestor</th><th>Citas</th>'
             '<th>Personas</th><th>Asistieron</th><th>No Show</th><th>Invirtieron tras asistir</th>'
             '<th>Tasa de cierre</th></tr></thead><tbody>']
        for uid, u in sorted(M["by_user"].items(), key=lambda x: -x[1]["appts"]):
            name = M["users"].get(uid) or uid
            t.append("<tr>" + "".join(f"<td>{x}</td>" for x in [
                esc(name), fnum(u["appts"], 0), fnum(len(u["contacts"]), 0),
                fnum(len(u["showed"]), 0), fnum(u["noshow"], 0), fnum(len(u["invested"]), 0),
                fpct(div(len(u["invested"]), len(u["showed"]))) if u["showed"] else "—"])
                     + "</tr>")
        t.append("</tbody></table></div>")
        H.append("".join(t))
        H.append("<p class='sub'>Estados de las citas en esta ventana: " + esc(
            ", ".join(f"{s}: {n}" for s, n in M["status"].most_common())) + ".</p>")

    H.append(f"<footer>Generado el {k['ts']:%Y-%m-%d %H:%M} por dashboard.py · "
             f"Rango {esc(k['dfrom'])} → {esc(k['dto'])} · Sin llamadas de red: todos los "
             f"datos están embebidos en este archivo.</footer></main></body></html>")
    return "".join(H)


if __name__ == "__main__":
    main()
