<#
.SYNOPSIS
  Smart Hospital - idempotent Azure deployment (PowerShell equivalent of deploy.sh).
.EXAMPLE
  ./infra/scripts/deploy.ps1
  ./infra/scripts/deploy.ps1 -Full
  ./infra/scripts/deploy.ps1 -Only appointment-service,gateway -SkipBuild
.NOTES
  Env overrides: RG, LOC, IMAGE_TAG, SMOKE_USER, SMOKE_PASSWORD, USE_SERVICEBUS, USE_APIM (true|false).
  Without USE_SERVICEBUS / USE_APIM the resource-provider registration decides (same rule as deploy.sh).
#>
[CmdletBinding()]
param(
    [string]$ResourceGroup = $(if ($env:RG) { $env:RG } else { 'rg-smarthospital-dev' }),
    [string]$Location = $(if ($env:LOC) { $env:LOC } else { 'centralindia' }),
    [string]$ImageTag = $env:IMAGE_TAG,
    [switch]$Full,
    [switch]$SkipBuild,
    [string[]]$Only = @()
)
$ErrorActionPreference = 'Stop'
$Root = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
Set-Location $Root
if (-not $ImageTag) { $ImageTag = (git rev-parse --short=12 HEAD).Trim() }

function Write-Step([string]$m) { Write-Host "`n==> $m" -ForegroundColor Cyan }
function Invoke-Az {
    # Runs az and throws on a non-zero exit code.
    $out = & az @args
    if ($LASTEXITCODE -ne 0) { throw "az $($args -join ' ') failed ($LASTEXITCODE)" }
    return $out
}
function New-Secret {
    $bytes = New-Object byte[] 36
    [System.Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($bytes)
    return ([Convert]::ToBase64String($bytes) -replace '[+/=]', 'x')
}
function Test-Selected([string]$name) { return ($Only.Count -eq 0) -or ($Only -contains $name) }

$Components = Get-Content "$Root/infra/scripts/components.txt" |
    Where-Object { $_ -and -not $_.StartsWith('#') } |
    ForEach-Object { $p = $_.Split('|'); [pscustomobject]@{ Name = $p[0]; Dockerfile = $p[1] } }

Write-Step "Resource group $ResourceGroup ($Location)"
$existingLocation = az group show -n $ResourceGroup --query location -o tsv 2>$null
if ($LASTEXITCODE -eq 0 -and $existingLocation) {
    $Location = "$existingLocation".Trim()   # existing group: deploy in its region, leave its tags alone
    Write-Host "Using existing resource group $ResourceGroup in $Location"
}
else {
    Invoke-Az group create -n $ResourceGroup -l $Location --tags project=smart-hospital data=synthetic-only -o none | Out-Null
}

# ---- secrets: reuse Key Vault values, generate on first run
$kv = az keyvault list -g $ResourceGroup --query "[?starts_with(name,'kv-smarthosp')].name | [0]" -o tsv 2>$null
function Get-KvSecret([string]$name) {
    if (-not $kv) { return $null }
    $v = az keyvault secret show --vault-name $kv -n $name --query value -o tsv 2>$null
    if ($LASTEXITCODE -ne 0) { return $null } else { return $v }
}
$pgPassword = Get-KvSecret 'pg-admin-password';      if (-not $pgPassword) { $pgPassword = New-Secret }
$jwtSecret  = Get-KvSecret 'jwt-secret';             if (-not $jwtSecret)  { $jwtSecret  = New-Secret }
$hmacKey    = Get-KvSecret 'patient-ref-hmac-key';   if (-not $hmacKey)    { $hmacKey    = New-Secret }

$deployerId = az ad signed-in-user show --query id -o tsv 2>$null
$deployerType = 'User'
if (-not $deployerId) {
    $deployerId = az ad sp show --id (az account show --query user.name -o tsv) --query id -o tsv 2>$null
    $deployerType = 'ServicePrincipal'
}

$secretParams = New-TemporaryFile
@{
    '$schema'      = 'https://schema.management.azure.com/schemas/2019-04-01/deploymentParameters.json#'
    contentVersion = '1.0.0.0'
    parameters     = @{
        pgAdminPassword       = @{ value = $pgPassword }
        jwtSecret             = @{ value = $jwtSecret }
        patientRefHmacKey     = @{ value = $hmacKey }
        deployerPrincipalId   = @{ value = "$deployerId" }
        deployerPrincipalType = @{ value = $deployerType }
    }
} | ConvertTo-Json -Depth 5 | ForEach-Object { [IO.File]::WriteAllText($secretParams.FullName, $_, (New-Object System.Text.UTF8Encoding $false)) }

# Service Bus / API Management need their resource providers registered on the subscription. Lab subscriptions
# sometimes lack them and the deployer cannot register them (needs subscription scope): then the platform broker
# runs as a container app and the gateway is the public entry point. Override with USE_SERVICEBUS / USE_APIM.
function Test-ProviderRegistered([string]$namespace) {
    $state = az provider show -n $namespace --query registrationState -o tsv 2>$null
    return ($LASTEXITCODE -eq 0 -and "$state".Trim() -eq 'Registered')
}
function Resolve-Flag([string]$override, [string]$namespace) {
    if ($override) {
        if ($override -notin @('true', 'false')) { throw "expected true or false, got '$override'" }
        return $override
    }
    if (Test-ProviderRegistered $namespace) { return 'true' } else { return 'false' }
}
$useServiceBus = Resolve-Flag $env:USE_SERVICEBUS 'Microsoft.ServiceBus'
$useApim = Resolve-Flag $env:USE_APIM 'Microsoft.ApiManagement'
Write-Step "Service Bus: $useServiceBus   API Management: $useApim"
# broker image / container app only exist without Service Bus
function Test-Deployable([string]$name) { return -not ($name -eq 'broker' -and $useServiceBus -eq 'true') }

function Invoke-BicepDeploy([string]$name, [string]$deployApps) {
    Invoke-Az deployment group create -g $ResourceGroup -n $name `
        -f infra/bicep/main.bicep `
        -p '@infra/bicep/main.parameters.json' -p "@$secretParams" `
        -p location=$Location deployApps=$deployApps imageTag=$ImageTag useServiceBus=$useServiceBus useApim=$useApim -o none | Out-Null
}
function Get-Output([string]$key) {
    return (Invoke-Az deployment group show -g $ResourceGroup -n sh-foundation --query "properties.outputs.$key.value" -o tsv)
}

try {
    Write-Step 'Stage 1/4: foundation (Bicep, deployApps=false)'
    Invoke-BicepDeploy 'sh-foundation' 'false'
    $acr = Get-Output 'acrName'
    Write-Host "ACR=$acr KV=$(Get-Output 'keyVaultName') SB=$(Get-Output 'serviceBusNamespace')"

    if (-not $SkipBuild) {
        Write-Step "Stage 2/4: az acr build (tag $ImageTag)"
        foreach ($c in $Components) {
            if (-not (Test-Selected $c.Name) -or -not (Test-Deployable $c.Name)) { continue }
            Write-Host "-- $($c.Name)"
            Invoke-Az acr build -r $acr -t "$($c.Name):$ImageTag" -t "$($c.Name):latest" -f $c.Dockerfile . --no-logs -o none | Out-Null
        }
    }

    if (Test-Path "$Root/scripts/migrate.py") {
        Write-Step 'Stage 3/4: database migrations'
        $py = if ($env:PY) { $env:PY } else { 'python' }
        & $py scripts/migrate.py --env azure --resource-group $ResourceGroup
        if ($LASTEXITCODE -ne 0) { throw 'migrations failed' }
    }

    az containerapp show -g $ResourceGroup -n gateway -o none 2>$null
    $appsExist = ($LASTEXITCODE -eq 0)
    if ($Full -or -not $appsExist) {
        Write-Step 'Stage 4/4: container apps + alerts via Bicep (deployApps=true)'
        Invoke-BicepDeploy 'sh-apps' 'true'
    }
    else {
        Write-Step 'Stage 4/4: new revisions via az containerapp update'
        $suffix = "r$((Get-Date).ToUniversalTime().ToString('MMddHHmm'))-$($ImageTag.Substring(0,7))"
        foreach ($c in $Components) {
            if (-not (Test-Selected $c.Name) -or -not (Test-Deployable $c.Name)) { continue }
            Write-Host "-- $($c.Name) -> $suffix"
            Invoke-Az containerapp update -g $ResourceGroup -n $c.Name --image "$acr.azurecr.io/$($c.Name):$ImageTag" --revision-suffix $suffix -o none | Out-Null
            Invoke-Az containerapp ingress traffic set -g $ResourceGroup -n $c.Name --revision-weight latest=100 -o none | Out-Null
        }
    }

    $gatewayUrl = Get-Output 'gatewayUrl'
    $apimUrl = Get-Output 'apimUrl'
    Write-Step 'Smoke test'
    bash infra/scripts/smoke-test.sh $gatewayUrl
    if ($LASTEXITCODE -ne 0) { throw 'smoke test failed' }
    if ($apimUrl) {
        $env:MODE = 'apim'
        try { bash infra/scripts/smoke-test.sh $apimUrl } finally { Remove-Item Env:MODE -ErrorAction SilentlyContinue }
        if ($LASTEXITCODE -ne 0) { Write-Warning 'smoke test through APIM failed (check policy / named values)' }
    }
    else {
        Write-Host 'API Management not deployed (useApim=false); the gateway is the entry point'
    }
    Write-Step "Done. Gateway: $gatewayUrl  APIM: $apimUrl"
}
finally {
    Remove-Item $secretParams -Force -ErrorAction SilentlyContinue
}
