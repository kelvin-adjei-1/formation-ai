$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot -Parent
$target = Join-Path $root '.env.phase2'
if (Test-Path $target) { throw '.env.phase2 already exists. Edit it manually; this script will not overwrite it.' }

function Read-Secret([string]$prompt) {
    $secure = Read-Host $prompt -AsSecureString
    $ptr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secure)
    try { return [Runtime.InteropServices.Marshal]::PtrToStringBSTR($ptr) }
    finally { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($ptr) }
}

$password = Read-Secret 'Create a local workspace password (16+ letters, numbers, underscores, or hyphens)'
if ($password -cnotmatch '^[A-Za-z0-9_-]{16,}$') {
    throw 'Password must be at least 16 characters and contain only letters, numbers, underscores, or hyphens.'
}
$key = Read-Secret 'OpenAI API key (leave empty to use the mock provider)'
if ($key -and $key -cnotmatch '^[A-Za-z0-9_-]+$') { throw 'The API key contains unsupported characters.' }
$provider = 'mock'
$model = ''
if ($key) {
    $provider = 'openai'
    $model = Read-Host 'OpenAI model ID (for example, gpt-4o-mini)'
    if ($model -cnotmatch '^[A-Za-z0-9._-]+$') { throw 'Provide a valid model ID.' }
}
$bytes = New-Object byte[] 32
$rng = [Security.Cryptography.RandomNumberGenerator]::Create()
try { $rng.GetBytes($bytes) } finally { $rng.Dispose() }
$plannerToken = [Convert]::ToBase64String($bytes).Replace('+','-').Replace('/','_').TrimEnd('=')
$workerBytes = New-Object byte[] 32
$workerRng = [Security.Cryptography.RandomNumberGenerator]::Create()
try { $workerRng.GetBytes($workerBytes) } finally { $workerRng.Dispose() }
$workerToken = [Convert]::ToBase64String($workerBytes).Replace('+','-').Replace('/','_').TrimEnd('=')
$lines = @(
    "LOCAL_LOGIN_PASSWORD=$password",
    "INTERNAL_PLANNER_TOKEN=$plannerToken",
    "JOB_WORKER_TOKEN=$workerToken",
    "PLANNER_PROVIDER=$provider",
    "OPENAI_API_KEY=$key",
    "OPENAI_MODEL=$model"
)
[IO.File]::WriteAllLines($target, $lines, (New-Object Text.UTF8Encoding($false)))
Write-Host 'Created .env.phase2. Keep it private and do not upload it.'
