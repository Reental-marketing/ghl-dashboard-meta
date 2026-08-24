"""Constantes de negocio verificadas contra las APIs. Nada de credenciales aquí."""

from datetime import date

DEFAULT_AD_ACCOUNT = "act_6633565470069747"  # Reental Co (EUR)
PIPELINE_NAME_PREFIX = "Sale"  # acepta "Sale" y "Sales"

# Primera opportunity del pipeline Sales (verificado 2026-08-21: 2.255 opps creadas ese
# día = migración del CRM anterior). Todo contacto anterior es cartera preexistente.
# tests/test_model.py::test_migration_cutover comprueba que sigue siendo esta fecha.
MIGRATION_CUTOVER = date(2026, 4, 7)

# Valores reales observados de utm_source para tráfico de Meta (ig 240, meta 127,
# facebook 127, fb 86, instagram 3 en la caché de 2026).
META_SOURCES = {"fb", "facebook", "meta", "ig", "instagram", "an", "msg", "fb_ig"}

# medium de attributionSource que delatan alta no-web
MANUAL_MEDIUMS = {"csv_import", "manual"}

# IDs numéricos de Meta en utm_term/utm_id (adset_id: 18 dígitos; también hay 15-17)
MIN_META_ID_DIGITS = 14

# Muestra mínima para publicar cualquier ratio
MIN_N = 10

# Umbral de "cita pasada sin resolver" que dispara la alerta operativa
UNRESOLVED_ALERT_PCT = 0.30

UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/126.0 Safari/537.36")
GHL_BASE = "https://services.leadconnectorhq.com"
META_BASE = "https://graph.facebook.com/v21.0"
