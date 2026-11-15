param([switch]$Neon)

$ErrorActionPreference = 'Stop'
Push-Location (Split-Path $PSScriptRoot -Parent)
try {
    $project = (Invoke-RestMethod http://127.0.0.1:5080/api/projects)[0]
    $body = @{projectId=$project.id; description='Verify a saved task survives an API restart.'} | ConvertTo-Json
    $created = Invoke-RestMethod http://127.0.0.1:5080/api/tasks -Method Post -ContentType application/json -Body $body
    $plan = Invoke-RestMethod "http://127.0.0.1:5080/api/runs/$($created.runId)/plan"
    $decision = @{planVersion=$plan.version; artifactHash=$plan.artifactHash; approved=$true} | ConvertTo-Json
    Invoke-RestMethod "http://127.0.0.1:5080/api/runs/$($created.runId)/plan-approval" -Method Post -ContentType application/json -Body $decision | Out-Null
    if ($Neon) {
        docker compose --env-file .env --env-file .env.neon -f infra/compose.yaml -f infra/compose.neon.yaml restart api
    } else {
        docker compose --env-file .env -f infra/compose.yaml restart api
    }
    if ($LASTEXITCODE -ne 0) { throw 'API restart failed.' }
    $ready = $false
    for ($attempt=0; $attempt -lt 30; $attempt++) {
        try {
            $run = Invoke-RestMethod "http://127.0.0.1:5080/api/runs/$($created.runId)"
            $recoveredPlan = Invoke-RestMethod "http://127.0.0.1:5080/api/runs/$($created.runId)/plan"
            if ($run.runId -ne $created.runId -or $run.status -ne 'PlanApproved' -or $recoveredPlan.artifactHash -ne $plan.artifactHash) { throw 'Run or plan changed after restart.' }
            $ready = $true
            break
        } catch { Start-Sleep -Seconds 1 }
    }
    if (-not $ready) { throw 'Run was not recovered after restart.' }
    Write-Host 'PASS: saved task, plan and decision survived API restart.'
} finally { Pop-Location }
