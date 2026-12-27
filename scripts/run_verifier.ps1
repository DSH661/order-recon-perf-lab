param(
    [Parameter(Mandatory = $true)][string]$SolutionDir,
    [string]$OutputJson = "",
    [string]$LogDir = "",
    [string]$Python = "",
    [string]$AdminDatabaseUrl = ""
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

if (-not $Python) {
    $candidates = @(
        (Join-Path $Root ".venv-native\Scripts\python.exe"),
        (Join-Path $Root ".venv\Scripts\python.exe"),
        "python"
    )
    foreach ($candidate in $candidates) {
        if ($candidate -eq "python" -or (Test-Path $candidate)) { $Python = $candidate; break }
    }
}

if (-not $AdminDatabaseUrl) { $AdminDatabaseUrl = $env:VERIFIER_ADMIN_DATABASE_URL }
if (-not $AdminDatabaseUrl) {
    $nativeUrlFile = Join-Path $Root ".native\database_url.txt"
    if (Test-Path $nativeUrlFile) { $AdminDatabaseUrl = (Get-Content $nativeUrlFile -Raw).Trim() }
}
if (-not $AdminDatabaseUrl) {
    $AdminDatabaseUrl = "postgresql://postgres:postgres@127.0.0.1:5432/postgres"
}

if (-not $OutputJson) { $OutputJson = Join-Path $Root "verifier\evidence\verify_result.json" }
if (-not $LogDir) { $LogDir = Join-Path $Root "verifier\evidence\logs" }

$Arguments = @(
    (Join-Path $Root "verifier\run_verifier.py"),
    "--solution-dir", $SolutionDir,
    "--database-admin-url", $AdminDatabaseUrl,
    "--output-json", $OutputJson,
    "--log-dir", $LogDir
)
& $Python @Arguments
exit $LASTEXITCODE