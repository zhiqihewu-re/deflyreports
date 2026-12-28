param(
    [ValidateSet('development', 'production')][string]$Environment,
    [ValidateSet('Config', 'Up', 'Status', 'Logs', 'Down')][string]$Action = 'Status',
    [string]$LanAddress,
    [string]$OfflineFrontend
)

$ErrorActionPreference = 'Stop'
$workspace = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '../..')).Path
if (!(Test-Path -LiteralPath (Join-Path $workspace 'worktrees') -PathType Container)) {
    throw 'Run this script from a worktree inside the project workspace.'
}

$currentBranch = git -C $PSScriptRoot symbolic-ref --short HEAD
if ($LASTEXITCODE -ne 0 -or $currentBranch -notin 'main', 'dev') { throw 'Run from the main or dev worktree.' }
$worktreeEnvironment = if ($currentBranch -eq 'main') { 'production' } else { 'development' }
if ($Environment -and $Environment -ne $worktreeEnvironment) { throw 'Selected environment does not match this worktree.' }
$Environment = $worktreeEnvironment
$dataRoot = Join-Path $workspace "data/$Environment"
$port = if ($Environment -eq 'production') { '8001' } else { '8002' }
$composeName = if ($Environment -eq 'production') { 'docker-compose.yml' } else { 'docker-compose.dev.yml' }
$envName = if ($Environment -eq 'production') { '.env' } else { '.env.dev' }
$localConfig = Join-Path $PSScriptRoot $envName
if (!(Test-Path -LiteralPath $localConfig -PathType Leaf)) { throw "Create $envName from $envName.example first." }

$overrides = @{}
if ($LanAddress) {
    $parsedIp = [Net.IPAddress]::Parse($LanAddress)
    if ($parsedIp.AddressFamily -ne [Net.Sockets.AddressFamily]::InterNetwork -or [Net.IPAddress]::IsLoopback($parsedIp)) {
        throw 'Use the host LAN IPv4 address for LanAddress.'
    }
    $overrides['DEFLY_STACK_LAN_IP'] = $parsedIp.ToString()
}
if ($Environment -eq 'production' -and $Action -eq 'Up') {
    $revision = git -C $PSScriptRoot rev-parse --verify --short HEAD
    if ($LASTEXITCODE -ne 0) { throw 'Production requires a committed revision.' }
    $changes = git -C $PSScriptRoot status --porcelain
    if ($LASTEXITCODE -ne 0 -or $changes) { throw 'Production requires a clean main worktree.' }
    $overrides['DEFLY_STACK_IMAGE'] = "defly:main-$revision"
}

function Initialize-EnvironmentData {
    foreach ($folder in 'runtime', 'logs', 'secrets', 'standards/source', 'standards/validated') {
        [void][IO.Directory]::CreateDirectory((Join-Path $dataRoot $folder))
    }
    foreach ($secret in 'owner', 'pg', 'bootstrap', 'redis', 'std-ro') {
        $file = Join-Path $dataRoot "secrets/$secret.secret"
        if (!(Test-Path -LiteralPath $file -PathType Leaf)) {
            $credential = [byte[]]::new(32)
            $generator = [Security.Cryptography.RandomNumberGenerator]::Create()
            try { $generator.GetBytes($credential) } finally { $generator.Dispose() }
            $stream = [IO.File]::Open($file, [IO.FileMode]::CreateNew)
            try {
                $encoded = [Text.Encoding]::ASCII.GetBytes([BitConverter]::ToString($credential).Replace('-', ''))
                $stream.Write($encoded, 0, $encoded.Length)
            } finally { $stream.Dispose() }
        }
    }
}

$compose = @('compose', '--project-name', "defly-$Environment", '--project-directory', $PSScriptRoot,
    '--env-file', $localConfig, '--file', (Join-Path $PSScriptRoot $composeName))

$compose += @('--file', (Join-Path $PSScriptRoot 'compose.integration.yaml'))

$previous = @{}
foreach ($key in $overrides.Keys) {
    $previous[$key] = [Environment]::GetEnvironmentVariable($key, 'Process')
    [Environment]::SetEnvironmentVariable($key, $overrides[$key], 'Process')
}

function Invoke-Compose {
    docker @compose @args
    if ($LASTEXITCODE -ne 0) { throw "Docker Compose failed (exit $LASTEXITCODE)." }
}

try {
    $config = Invoke-Compose config --format json | ConvertFrom-Json
    $api = $config.services.api
    if ($Environment -eq 'production' -and $Action -eq 'Up') {
        foreach ($name in 'INTEGRATION_API_KEY','JWT_SECRET','INTEGRATION_CLIENT_NAME','INTEGRATION_ENDPOINTS','INTEGRATION_ORG_ID') {
            if ([string]::IsNullOrWhiteSpace($api.environment.$name)) { throw "Missing production setting: $name" }
            if ($config.services.worker.environment.$name) { throw "API credential found on worker: $name" }
        }
        if ([Text.Encoding]::UTF8.GetByteCount($api.environment.JWT_SECRET.Trim()) -lt 16) {
            throw 'Production JWT_SECRET must be at least 16 bytes.'
        }
    }
    $expectedRuntime = [IO.Path]::GetFullPath((Join-Path $dataRoot 'runtime'))
    foreach ($service in $api, $config.services.worker) {
        $mounts = @($service.volumes | Where-Object target -eq '/opt/hj/.runtime')
        if ($mounts.Count -ne 1 -or [IO.Path]::GetFullPath($mounts[0].source) -ne $expectedRuntime) {
            throw 'Runtime mount does not match this environment.'
        }
    }
    if ($config.name -ne "defly-$Environment" -or $api.environment.DEFLY_SESSION_COOKIE -ne "defly_${Environment}_session" -or
        @($api.ports | Where-Object published -ne $port).Count -or @($api.ports).Count -ne 2 -or
        $config.services.postgres.ports -or $config.services.redis.ports -or $api.image -ne $config.services.worker.image) {
        throw 'Compose project, ports, cookie or application image do not match this environment.'
    }
    switch ($Action) {
        'Config' { "Validated $($config.name) using $envName and $composeName" }
        'Up' {
            Initialize-EnvironmentData
            if ($OfflineFrontend) {
                $dist = (Resolve-Path -LiteralPath $OfflineFrontend).Path
                if (!(Test-Path -LiteralPath (Join-Path $dist 'index.html') -PathType Leaf)) { throw 'Missing built frontend index.html.' }
                docker build --network none --build-context "built_frontend=$dist" --build-arg FRONTEND_STAGE=frontend-local --build-arg RUNTIME_STAGE=runtime-local --tag $api.image $PSScriptRoot
                if ($LASTEXITCODE -ne 0) { throw 'Offline application build failed.' }
            } else {
                Invoke-Compose build api
            }
            Invoke-Compose up -d --no-build --wait --wait-timeout 120
            "http://127.0.0.1:$port/"
            "http://$($api.environment.DEFLY_LAN_IP):$port/"
        }
        'Status' { Invoke-Compose ps }
        'Logs' {
            $log = Join-Path $dataRoot 'logs/compose.log'
            Invoke-Compose logs --no-color | Set-Content -LiteralPath $log -Encoding utf8
            $log
        }
        'Down' { Invoke-Compose down }
    }
} finally {
    foreach ($key in $previous.Keys) {
        [Environment]::SetEnvironmentVariable($key, $previous[$key], 'Process')
    }
}
