<#
Demo del portal desde esta PC, publicada con ngrok (HTTPS con dominio fijo).

Uso (desde la carpeta del portal):
    powershell -ExecutionPolicy Bypass -File scripts\demo-ngrok.ps1             # levanta todo
    powershell -ExecutionPolicy Bypass -File scripts\demo-ngrok.ps1 -Reiniciar  # además vacía la base y recarga los ejemplos

Necesita en .env:  NGROK_DOMINIO=xxxx.ngrok-free.app   (el dominio fijo gratis de tu cuenta de ngrok)
El .env queda como está: BASE_URL se pisa solo para este proceso, así el login local por localhost sigue andando.
Se corta con Ctrl+C: el script cierra también ngrok, y desde ese momento el portal deja de verse desde afuera.
#>
param(
    [switch]$Reiniciar
)

# Continue y no Stop: en Windows PowerShell 5.1 redirigir el stderr de un programa (docker, alembic) con Stop corta el
# script aunque el programa termine bien. Los errores se controlan con $LASTEXITCODE.
$ErrorActionPreference = "Continue"
$raiz = Split-Path -Parent $PSScriptRoot
Set-Location $raiz
$python = Join-Path $raiz ".venv\Scripts\python.exe"

function Detener-Con([string]$mensaje) {
    Write-Host ""
    Write-Host "ERROR: $mensaje" -ForegroundColor Red
    exit 1
}

function Leer-Env([string]$nombre) {
    $linea = Get-Content (Join-Path $raiz ".env") | Where-Object { $_ -match "^\s*$nombre\s*=" } | Select-Object -Last 1
    if (-not $linea) { return "" }
    return ($linea -split "=", 2)[1].Trim().Trim('"').Trim("'")
}

# ── Verificaciones ──────────────────────────────────────────────────────────
if (-not (Test-Path (Join-Path $raiz ".env"))) { Detener-Con "falta el archivo .env (copiar .env.example y completarlo)." }
if (-not (Test-Path $python)) { Detener-Con "falta el entorno virtual .venv (ver README)." }
if (-not (Get-Command ngrok -ErrorAction SilentlyContinue)) { Detener-Con "ngrok no está instalado (winget install ngrok.ngrok)." }
if (-not (Get-Command docker -ErrorAction SilentlyContinue)) { Detener-Con "Docker no está instalado." }

$dominio = (Leer-Env "NGROK_DOMINIO") -replace "^https?://", "" -replace "/+$", ""
if (-not $dominio) { Detener-Con "falta NGROK_DOMINIO en .env (por ejemplo NGROK_DOMINIO=xxxx.ngrok-free.app)." }
if ((Leer-Env "PORTAL_ENTORNO") -eq "prod") { Detener-Con "la demo corre con PORTAL_ENTORNO=dev (los datos de ejemplo solo se cargan en desarrollo)." }

if (Get-NetTCPConnection -LocalPort 8000 -State Listen -ErrorAction SilentlyContinue) {
    Detener-Con "el puerto 8000 está ocupado: ¿quedó otro servidor del portal abierto?"
}

docker info *> $null
if ($LASTEXITCODE -ne 0) { Detener-Con "Docker no responde: abrí Docker Desktop y esperá a que diga 'running'." }

# ── Base de datos ───────────────────────────────────────────────────────────
Write-Host "Levantando PostgreSQL..." -ForegroundColor Cyan
docker compose up -d
if ($LASTEXITCODE -ne 0) { Detener-Con "no se pudo levantar la base con docker compose." }

$lista = $false
for ($i = 0; $i -lt 30; $i++) {
    docker compose exec -T db pg_isready -U luna -d luna_portal *> $null
    if ($LASTEXITCODE -eq 0) { $lista = $true; break }
    Start-Sleep -Seconds 1
}
if (-not $lista) { Detener-Con "PostgreSQL no respondió en 30 segundos." }

Write-Host "Aplicando migraciones..." -ForegroundColor Cyan
& $python -m alembic upgrade head
if ($LASTEXITCODE -ne 0) { Detener-Con "fallaron las migraciones." }

if ($Reiniciar) {
    Write-Host "Reiniciando los datos de la demo..." -ForegroundColor Cyan
    & $python -m app.cli demo --reiniciar
    if ($LASTEXITCODE -ne 0) { Detener-Con "no se pudieron recargar los datos de ejemplo." }
}

# ── ngrok + servidor ────────────────────────────────────────────────────────
$urlPublica = "https://$dominio"
Write-Host "Abriendo el túnel de ngrok en $urlPublica ..." -ForegroundColor Cyan
$ngrok = Start-Process ngrok -ArgumentList "http", "--url=$urlPublica", "8000" -PassThru -WindowStyle Minimized
Start-Sleep -Seconds 2
if ($ngrok.HasExited) { Detener-Con "ngrok se cerró al arrancar. Probá a mano: ngrok http --url=$urlPublica 8000" }

Write-Host ""
Write-Host "==============================================================" -ForegroundColor Green
Write-Host " Portal:          $urlPublica" -ForegroundColor Green
Write-Host " Panel de Luna:   $urlPublica/admin/login" -ForegroundColor Green
Write-Host " Para terminar:   Ctrl+C (cierra también ngrok)" -ForegroundColor Green
Write-Host "==============================================================" -ForegroundColor Green
Write-Host ""

# BASE_URL solo para este proceso: Google vuelve a $urlPublica/auth/callback.
# python-dotenv no pisa variables ya definidas, así que el .env no se toca.
$env:BASE_URL = $urlPublica
try {
    # Sin --reload y en 127.0.0.1 (lo de uvicorn por defecto): solo ngrok llega desde afuera, y uvicorn toma la IP
    # real del X-Forwarded-For porque viene de 127.0.0.1 (el límite de intentos ve a cada visitante, no a ngrok).
    & $python -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --workers 1 --log-config logging.json
}
finally {
    if ($ngrok -and -not $ngrok.HasExited) {
        Stop-Process -Id $ngrok.Id -Force -ErrorAction SilentlyContinue
    }
    Remove-Item Env:BASE_URL -ErrorAction SilentlyContinue
    Write-Host "Demo detenida: ngrok cerrado, el portal ya no se ve desde afuera." -ForegroundColor Yellow
}
