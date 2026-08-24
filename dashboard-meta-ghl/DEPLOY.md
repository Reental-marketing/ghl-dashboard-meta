# Publicar en GitHub y Vercel

El repositorio ya está inicializado y con dos commits. Solo falta conectarlo.

## 1. Subir a GitHub (organización de Reental)

Crea un repositorio **privado** en la organización, sin README ni .gitignore (ya los
hay), y conéctalo:

```bash
cd /Users/andreu.matali/Documents/Claude_code/Reental/dashboard-meta-ghl
git remote add origin https://github.com/<ORG-REENTAL>/dashboard-meta-ghl.git
git branch -M main
git push -u origin main
```

Ya está auditado: **no hay ninguna credencial en el repositorio**. Los tokens viven en
`.env.local` fuera del proyecto, y `.gitignore` cubre `.env*`, `.cache/` y `output/`.

Sí van dentro los **nombres de los gestores** (en `data/report_*.json` y en la página),
razón de más para que el repositorio sea privado.

## 2. Conectar Vercel

En Vercel: **Add New → Project → Import Git Repository** y elige el repositorio.

Configuración, ya resuelta por `vercel.json`:

| Ajuste | Valor |
|---|---|
| Framework Preset | Other |
| Build Command | *(vacío)* |
| Output Directory | `public` |
| Install Command | *(vacío)* |

No hace falta configurar ninguna variable de entorno en Vercel: solo sirve un HTML
estático, sin JavaScript ni llamadas a ninguna API. Las credenciales nunca salen de tu
máquina ni de GitHub Actions.

## 3. Hacerlo privado

Es lo importante, porque la página lleva gasto, capital captado y nombres de personas.

En **Project → Settings → Deployment Protection**:

- **Vercel Authentication** (gratis, incluido en Hobby): solo entra quien tenga sesión en
  Vercel y acceso al proyecto. El CMO necesita que le invites al equipo.
- **Password Protection** (requiere plan Pro): una contraseña que compartes con quien
  quieras, sin que necesite cuenta de Vercel. Más cómodo para el CMO.

Si el equipo sigue en Hobby y no quieres pagar, la vía es invitar al CMO al equipo de
Vercel y usar Vercel Authentication.

## 4. Actualización automática semanal

`.github/workflows/weekly.yml` corre los **lunes a las 06:00 UTC** (y a demanda desde la
pestaña Actions). Regenera la página, pasa los invariantes y commitea `public/index.html`;
la integración de Vercel con GitHub despliega sola a partir de ese commit.

Antes de que funcione, añade en **Settings → Secrets and variables → Actions**:

| Secret | De dónde sale |
|---|---|
| `META_ACCESS_TOKEN` | el token de usuario de sistema (no caduca) |
| `META_AD_ACCOUNT_ID` | `act_6633565470069747` |
| `GOHIGHLEVEL_API_KEY` | Private Integration Token de GHL |
| `GOHIGHLEVEL_LOCATION_ID` | la location de Reental |

Los valores están en `reental-growth/.env.local`.

Da también permiso de escritura al workflow, para que pueda commitear la página
regenerada: **Settings → Actions → General → Workflow permissions → Read and write**.

## Comprobación

Si el build falla, el workflow **no despliega**: los invariantes bloquean la publicación
cuando una cifra no se sostiene (numerador mayor que denominador, tasas fuera de rango,
gasto por adset que no suma el total). Es deliberado: mejor quedarse con la página de la
semana pasada que publicar uno que miente.

Para probar en local antes de subir:

```bash
python3 -m rd.build --window 28d
open public/index.html
pytest tests/ -q
```
