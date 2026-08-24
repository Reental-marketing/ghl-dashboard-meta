"""CLI y orquestación.

    python -m rd.build                          # últimos 28 días
    python -m rd.build --from 2026-08-01 --to 2026-08-20
    python -m rd.build --window 28d --no-cache

Flujo: fetch_raw → build_model → build_report → validate_report → render → write.
"""

import argparse
import json
import logging
import re
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .cache import CacheStore
from .clients.ghl import GHLClient
from .clients.meta import MetaClient
from .env import load_env
from .extract import fetch_raw
from .model import build_model
from .metrics.windows import make_windows
from .report import build_report, validate_report

ROOT = Path(__file__).resolve().parent.parent
log = logging.getLogger("rd.build")


def parse_window(spec: str) -> int:
    m = re.fullmatch(r"(\d+)d", spec.strip().lower())
    if not m:
        raise argparse.ArgumentTypeError("usa por ejemplo 28d")
    return int(m.group(1))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Dashboard Meta × GHL — Reental")
    ap.add_argument("--from", dest="dfrom", help="YYYY-MM-DD")
    ap.add_argument("--to", dest="dto", help="YYYY-MM-DD")
    ap.add_argument("--window", type=parse_window, default=28,
                    help="tamaño de ventana si no se dan fechas (por defecto 28d)")
    ap.add_argument("--out", default=str(ROOT / "public" / "index.html"))
    ap.add_argument("--report", help="ruta donde volcar el report JSON")
    ap.add_argument("--history-days", type=int, default=365,
                    help="cuánto histórico se descarga para poder fechar ventas antiguas")
    ap.add_argument("--no-cache", action="store_true")
    ap.add_argument("--cache-ttl", type=int, default=6 * 3600)
    ap.add_argument("--env")
    args = ap.parse_args(argv)

    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s")
    t0 = time.time()

    if args.dfrom and args.dto:
        dt_from = datetime.fromisoformat(args.dfrom).replace(tzinfo=timezone.utc)
        dt_to = (datetime.fromisoformat(args.dto).replace(tzinfo=timezone.utc)
                 + timedelta(days=1) - timedelta(seconds=1))
    else:
        today = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0,
                                                   microsecond=0)
        dt_to = today - timedelta(seconds=1)
        dt_from = today - timedelta(days=args.window)
    w = make_windows(dt_from, dt_to, history_days=args.history_days)
    log.info("Ventana: %s → %s (%d días) · anterior: %s → %s",
             w["from"].date(), w["to"].date(), w["days"],
             w["prev_from"].date(), w["prev_to"].date())

    env = load_env(args.env)
    meta = MetaClient(env["META_ACCESS_TOKEN"], env["META_AD_ACCOUNT_ID"])
    ghl = GHLClient(env["GOHIGHLEVEL_API_KEY"], env["GOHIGHLEVEL_LOCATION_ID"])
    cache = CacheStore(ROOT / ".cache", ttl_s=0 if args.no_cache else args.cache_ttl,
                       enabled=True)

    raw = fetch_raw(meta, ghl, w, cache)
    model = build_model(raw)
    rep = build_report(model, w, data_as_of=cache.oldest_fetch())

    errs = validate_report(rep)
    if errs:
        log.error("INVARIANTES VIOLADOS — no se publica:")
        for e in errs:
            log.error("  · %s", e)
        return 2
    log.info("Invariantes: OK")

    if args.report:
        Path(args.report).parent.mkdir(parents=True, exist_ok=True)
        Path(args.report).write_text(json.dumps(rep, indent=1, ensure_ascii=False))
        log.info("Report JSON: %s", args.report)

    from .render.page import render
    html = render(rep)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(html, encoding="utf-8")
    log.info("HTML: %s (%d KB) en %.0fs", out, len(html) // 1024, time.time() - t0)
    print(f"\n✅ {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
