param([switch]$Neon)

$ErrorActionPreference = 'Stop'
Push-Location (Split-Path $PSScriptRoot -Parent)
try {
    if (-not $env:LOCAL_LOGIN_PASSWORD) { throw 'Set LOCAL_LOGIN_PASSWORD in this PowerShell process before running this check.' }
    $headers = @{'X-FormationAI-Request'='1'}
    $session = New-Object Microsoft.PowerShell.Commands.WebRequestSession
    $login = @{password=$env:LOCAL_LOGIN_PASSWORD} | ConvertTo-Json
    Invoke-RestMethod http://127.0.0.1:5080/api/session -Method Post -ContentType application/json -Headers $headers -Body $login -WebSession $session | Out-Null
    $project = (Invoke-RestMethod http://127.0.0.1:5080/api/projects -WebSession $session)[0]
    $body = @{projectId=$project.id; description='Verify a saved task survives an API restart.'} | ConvertTo-Json
    $created = Invoke-RestMethod http://127.0.0.1:5080/api/tasks -Method Post -ContentType application/json -Headers $headers -Body $body -WebSession $session
    $plan = Invoke-RestMethod "http://127.0.0.1:5080/api/runs/$($created.runId)/plan" -WebSession $session
    $decision = @{planVersion=$plan.version; artifactHash=$plan.artifactHash; baseCommit=$plan.baseCommit; approved=$true} | ConvertTo-Json
    Invoke-RestMethod "http://127.0.0.1:5080/api/runs/$($created.runId)/plan-approval" -Method Post -ContentType application/json -Headers $headers -Body $decision -WebSession $session | Out-Null
    if ($Neon) {
        docker compose --env-file .env --env-file .env.neon --env-file .env.phase2 -f infra/compose.yaml -f infra/compose.neon.yaml restart api
    } else {
        docker compose --env-file .env --env-file .env.phase2 -f infra/compose.yaml restart api
    }
    if ($LASTEXITCODE -ne 0) { throw 'API restart failed.' }
    $ready = $false
    for ($attempt=0; $attempt -lt 30; $attempt++) {
        try {
            Invoke-RestMethod http://127.0.0.1:5080/api/session -Method Post -ContentType application/json -Headers $headers -Body $login -WebSession $session | Out-Null
            $run = Invoke-RestMethod "http://127.0.0.1:5080/api/runs/$($created.runId)" -WebSession $session
            $recoveredPlan = Invoke-RestMethod "http://127.0.0.1:5080/api/runs/$($created.runId)/plan" -WebSession $session
            if ($run.runId -ne $created.runId -or $run.status -ne 'PlanApproved' -or $recoveredPlan.artifactHash -ne $plan.artifactHash) { throw 'Run or plan changed after restart.' }
            $ready = $true
            break
        } catch { Start-Sleep -Seconds 1 }
    }
    if (-not $ready) { throw 'Run was not recovered after restart.' }
    Write-Host 'PASS: saved task, plan and decision survived API restart.'
} finally { Pop-Location }
