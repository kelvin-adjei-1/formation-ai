param(
    [Parameter(Mandatory = $true)]
    [string] $RunId,
    [string] $ApiBase = "http://127.0.0.1:5080"
)

$parsedRunId = [guid]::Empty
if (-not [guid]::TryParse($RunId, [ref] $parsedRunId)) {
    throw "RunId must be a GUID."
}

$apiUri = $null
if (-not [uri]::TryCreate($ApiBase, [System.UriKind]::Absolute, [ref] $apiUri) -or
    -not $apiUri.IsLoopback -or
    $apiUri.Scheme -notin @("http", "https") -or
    $apiUri.AbsolutePath -ne "/" -or
    $apiUri.UserInfo -or $apiUri.Query -or $apiUri.Fragment) {
    throw "ApiBase must be a loopback HTTP or HTTPS URL without credentials or query parameters."
}
$ApiBase = $ApiBase.TrimEnd("/")

$password = $env:LOCAL_LOGIN_PASSWORD
if ([string]::IsNullOrWhiteSpace($password)) {
    throw "Set LOCAL_LOGIN_PASSWORD in this PowerShell session before running the worker."
}

$root = [System.IO.Path]::GetFullPath((Join-Path $PSScriptRoot ".."))
$originalOutputEncoding = $OutputEncoding
Push-Location $root
try {
    $webSession = New-Object Microsoft.PowerShell.Commands.WebRequestSession
    $headers = @{ "X-FormationAI-Request" = "1" }
    $loginBody = @{ password = $password } | ConvertTo-Json -Compress
    Invoke-RestMethod -Uri "$ApiBase/api/session" -Method Post -WebSession $webSession `
        -Headers $headers -ContentType "application/json" -Body $loginBody | Out-Null

    $preview = Invoke-RestMethod -Uri "$ApiBase/api/runs/$parsedRunId/preview" `
        -Method Get -WebSession $webSession
    if ($preview.runId -ne $parsedRunId.ToString() -or $preview.source -ne "fixture-template") {
        throw "The API returned an unexpected preview."
    }
    if ($preview.executionApproval -ne "Approved") {
        throw "The exact preview has not been approved for execution."
    }

    & docker build --tag formationai-runner:local --file services/runner/Dockerfile .
    if ($LASTEXITCODE -ne 0) {
        throw "Could not build the isolated runner image."
    }

    $previewJson = $preview | ConvertTo-Json -Depth 10 -Compress

    $OutputEncoding = New-Object System.Text.UTF8Encoding -ArgumentList $false
    $previewJson | & docker run --rm --interactive --network none --read-only `
        --cap-drop ALL --security-opt no-new-privileges --pids-limit 64 `
        --memory 256m --cpus 1 --tmpfs /tmp:rw,noexec,nosuid,size=64m `
        --user 10001:10001 formationai-runner:local
    if ($LASTEXITCODE -ne 0) {
        throw "The isolated runner failed with exit code $LASTEXITCODE."
    }
}
finally {
    $OutputEncoding = $originalOutputEncoding
    Pop-Location
}
