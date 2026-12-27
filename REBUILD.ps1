$container = "bluesky-crossposter"
$baseDir = "T:\bluesky-crossposter"
$stagingDir = Join-Path $env:TEMP "crossposter-restore-$(Get-Date -Format yyyyMMdd-HHmmss)"

# Paths relative to the project root. The same relative path is used inside the container.
$keepItems = @(
    "db\database.json",
    "db\database.bak",
    "db\mentions.json",
    "settings\auth.py",
    "settings\paths.py",
    "cookies.json"
)

function Get-ContainerId {
    Set-Location $baseDir
    docker compose ps -q crossposter | Select-Object -First 1
}

$oldId = Get-ContainerId
if (-not $oldId) {
    Write-Error "Container $container is not running, so its files can't be grabbed. Start it first."
    exit 1
}

New-Item -ItemType Directory -Path $stagingDir -Force | Out-Null

Write-Host "Grabbing files from container..." -ForegroundColor Cyan
foreach ($item in $keepItems) {
    $source = "${oldId}:/$($item -replace '\\', '/')"
    $localDest = Join-Path $stagingDir $item
    New-Item -ItemType Directory -Path (Split-Path $localDest -Parent) -Force | Out-Null

    Write-Host "  $item"
    docker cp $source $localDest
    if ($LASTEXITCODE -ne 0) {
        throw "Failed to copy $item from the container. Nothing was rebuilt."
    }
}

Set-Location $baseDir
Write-Host "`nRebuilding with docker compose..." -ForegroundColor Magenta
docker compose up -d --build
if ($LASTEXITCODE -ne 0) {
    throw "docker compose up failed. Grabbed files are kept in $stagingDir"
}

$newId = Get-ContainerId
if (-not $newId) {
    throw "Rebuilt container $container is not running. Grabbed files are kept in $stagingDir"
}

Write-Host "`nStopping container while restoring files..." -ForegroundColor Magenta
docker stop $newId | Out-Null
if ($LASTEXITCODE -ne 0) {
    throw "Failed to stop rebuilt container. Grabbed files are kept in $stagingDir"
}

Write-Host "`nRestoring files into new container..." -ForegroundColor Cyan
foreach ($item in $keepItems) {
    $localSource = Join-Path $stagingDir $item
    $dest = "${newId}:/$($item -replace '\\', '/')"

    Write-Host "  $item"
    docker cp $localSource $dest
    if ($LASTEXITCODE -ne 0) {
        throw "Failed to restore $item. Grabbed files are kept in $stagingDir"
    }
}

Write-Host "`nStarting container with restored files..." -ForegroundColor Magenta
docker start $newId | Out-Null
if ($LASTEXITCODE -ne 0) {
    throw "Failed to start rebuilt container with restored files. Grabbed files are kept in $stagingDir"
}

docker exec $newId sh -c "test -f /db/mentions.json"
if ($LASTEXITCODE -ne 0) {
    throw "Restored mentions.json is missing from the rebuilt container. Grabbed files are kept in $stagingDir"
}

Remove-Item -Path $stagingDir -Recurse -Force
Write-Host "Rebuild and restore complete!" -ForegroundColor Green
