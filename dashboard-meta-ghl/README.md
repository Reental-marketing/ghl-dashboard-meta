# Dashboard Meta Ads × GoHighLevel — Reental

Página estática que cruza el gasto de Meta con los leads, citas y ventas reales del CRM.
Se regenera cada lunes y se publica en Vercel.

```bash
python3 -m rd.build                                  # últimos 28 días
python3 -m rd.build --from 2026-08-01 --to 2026-08-31
python3 -m rd.build --window 28d --no-cache --report data/report_$(date -I).json
```

Salida: `public/index.html` (sin JavaScript, sin llamadas de red) y opcionalmente el
report en JSON, que es el mismo dato en crudo y sirve de histórico.

## Qué mide y qué no

**Meta es la fuente del gasto. GHL es la fuente de todo lo demás.** Meta no ve los
calendarios sin píxel ni las citas creadas a mano, y además imputa sus conversiones a la
fecha del clic, no a la de la cita.

**Captación nueva y cartera preexistente se muestran por separado y nunca se suman en una
misma ratio.** El CRM se migró el 7 de abril de 2026 y arrastra una cartera de inversores
sin origen registrable (altas manuales e importación CSV) que concentra la mayor parte del
capital. Dividir ese capital entre el gasto publicitario daría un rendimiento falso.

**No se calcula ROAS.** `monetaryValue` es el capital que aporta el cliente, no el ingreso
de Reental. La métrica se llama *capital captado por euro invertido* y se muestra en €/€.

**El embudo usa solo hechos verificables**: lead creado → cita en el calendario → cita
asistida → venta cerrada. Las etapas del pipeline no se usan como medida de conversión,
porque GHL no expone el historial de cambios de etapa y deducirlo de la etapa actual
produce conversiones del 100 % que no existen.

**Ninguna ratio se publica con menos de 10 observaciones.** En su lugar aparece
`n=4 · muestra insuficiente`. Los conteos absolutos y el gasto nunca se suprimen: son
hechos, no estimaciones.

## Dónde vive la atribución en GHL

No está en los custom fields. Está en `opportunity.attributions[]`,
`contact.attributionSource` (primer toque) y `contact.lastAttributionSource` (último).

El fbclid existe en GHL pero la API de Insights de Meta no lo devuelve por lead, así que
no hay clave común. El cruce se hace con el id numérico que GHL guarda en `utm_term` /
`utm_id`, que verificado **es el adset_id**, no el ad_id: se puede atribuir hasta conjunto
de anuncios, nunca hasta creatividad concreta.

## Arquitectura

```
rd/
├── build.py       CLI: fetch → model → report → validate → render
├── config.py      constantes verificadas (MIGRATION_CUTOVER, MIN_N, META_SOURCES)
├── http.py        GET/POST con backoff (Cloudflare bloquea el UA de Python en GHL)
├── cache.py       caché con TTL; --no-cache invalida por clave, nunca por glob
├── clients/       MetaClient, GHLClient
├── extract.py     descarga en bloque, sin lógica
├── attribution.py origen y clasificación captación / cartera
├── model.py       Person · Appointment · Sale · AdsetSpend
├── metrics/       stats (supresión), core, adsets, quality, windows
├── report.py      build_report + validate_report (invariantes)
└── render/        page, sections, components, charts, fmt, style.css
```

El **Report es JSON puro**: sin sets, sin datetimes, sin closures. Por eso se puede
cachear, exportar, testear y comparar entre semanas con un `git diff`.

## Verificación

```bash
pytest tests/ -q
```

`tests/test_model.py` reproduce contra la caché real las cifras verificadas a mano:
93,8 % de atribución en leads de formulario, la proporción cartera/captación, y que no
haya ventas anteriores a la fecha de migración.

`tests/test_invariants.py` comprueba el report generado: subconjunto ≤ superconjunto,
ninguna tasa fuera de [0,1], embudo monótono, suma de gasto por adset = gasto total,
cada ratio con su linaje de poblaciones, y serializabilidad. **Si algo falla, `rd.build`
sale con código 2 y el workflow no despliega.**

## Credenciales

Se leen primero de `os.environ` y si no de `.env` / `.env.local`. En CI son GitHub Actions
Secrets; en Vercel **no se configura ninguna**, porque Vercel solo sirve un HTML estático.

| Variable | Uso |
|---|---|
| `META_ACCESS_TOKEN` | Meta Marketing API |
| `META_AD_ACCOUNT_ID` | opcional, por defecto la cuenta de Reental |
| `GOHIGHLEVEL_API_KEY` | Private Integration Token |
| `GOHIGHLEVEL_LOCATION_ID` | location de Reental |

Todas las llamadas son de lectura: la herramienta no modifica nada en Meta ni en GHL.

## Despliegue

`.github/workflows/weekly.yml` corre los lunes a las 06:00 UTC y a demanda. Genera la
página, pasa los invariantes, commitea el report como histórico y despliega en Vercel.
Conviene proteger la URL con contraseña o SSO: contiene cifras de negocio.
