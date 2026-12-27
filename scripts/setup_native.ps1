param(
    [string]$Python = "",
    [string]$PgserverIndexUrl = "https://pypi.org/simple",
    [int]$Seed = 20260317,
    [switch]$SkipSeed
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

if (-not $Python) {
    if (Get-Command py -ErrorAction SilentlyContinue) {
        $cand = & py -3.12 -c "import sys; print(sys.executable)" 2>$null
        if ($LASTEXITCODE -eq 0 -and $cand) { $Python = ($cand | Select-Object -First 1).Trim() }
    }
    if (-not $Python) {
        foreach ($name in @("python3.12", "python")) {
            $cmd = Get-Command $name -ErrorAction SilentlyContinue
            if ($cmd) {
                $v = & $cmd.Source -c "import sys; print(f'{sys.version_info[0]}.{sys.version_info[1]}')" 2>$null
                if ($LASTEXITCODE -eq 0 -and $v.Trim() -eq "3.12") { $Python = $cmd.Source; break }
            }
        }
    }
}
if (-not $Python) {
    throw "Python 3.12 not found. pgserver==0.1.4 ships wheels for CPython 3.9-3.12; pass -Python <path-to-python3.12>."
}
$ver = & $Python -c "import sys; print(f'{sys.version_info[0]}.{sys.version_info[1]}')" 2>$null
if ($LASTEXITCODE -ne 0 -or $ver.Trim() -ne "3.12") {
    throw "Python 3.12 is required (found '$ver'). pgserver==0.1.4 has no wheel for newer Python versions."
}

Write-Host "[1/5] Creating .venv-native with $Python"
& $Python -m venv .venv-native
if ($LASTEXITCODE -ne 0) { throw "venv creation failed" }
$Vpy = Join-Path $Root ".venv-native\Scripts\python.exe"

Write-Host "[2/5] Installing Python dependencies (Django, DRF, psycopg, pgserver)"
& $Vpy -m pip install --upgrade pip
& $Vpy -m pip install -r requirements.txt
if ($LASTEXITCODE -ne 0) { throw "pip install requirements failed" }
& $Vpy -m pip install --index-url $PgserverIndexUrl pgserver==0.1.4
if ($LASTEXITCODE -ne 0) { throw "pip install pgserver failed" }

Write-Host "[3/5] Starting native PostgreSQL 16 via pgserver"
New-Item -ItemType Directory -Force -Path (Join-Path $Root ".native") | Out-Null
& $Vpy scripts\native_pg.py --data-dir .native\pgdata --output .native\database_url.txt
if ($LASTEXITCODE -ne 0) { throw "native PostgreSQL start failed" }
$AdminUrl = (Get-Content .native\database_url.txt -Raw).Trim()
$AppUrl = $AdminUrl -replace '/postgres(\?|$)', '/order_recon$1'
Set-Content -Path .native\order_recon_url.txt -Value $AppUrl -Encoding ascii

Write-Host "[4/5] Creating database (if missing) and migrating initial workspace"
& $Vpy scripts\ensure_database.py --admin-url $AdminUrl --name order_recon
if ($LASTEXITCODE -ne 0) { throw "create database failed" }
$env:DATABASE_URL = $AppUrl
& $Vpy initial\manage.py migrate --noinput
if ($LASTEXITCODE -ne 0) { throw "migrate failed" }

if (-not $SkipSeed) {
    Write-Host "[5/5] Seeding fixed dataset (seed=$Seed)"
    & $Vpy initial\manage.py seed_data --seed $Seed
    if ($LASTEXITCODE -ne 0) { throw "seed failed" }
} else {
    Write-Host "[5/5] Seed skipped"
}

Write-Host ""
Write-Host "ADMIN_DATABASE_URL=$AdminUrl"
Write-Host "DATABASE_URL=$AppUrl"
Write-Host "Run verification with: powershell -File scripts\run_verifier.ps1 -SolutionDir reference"