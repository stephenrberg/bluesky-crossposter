param (
    [string]$AuthFilePath = ".\auth.py"
)

if (-not (Test-Path -Path $AuthFilePath)) {
    Write-Error "Could not find target file at $AuthFilePath"
    exit 1
}

$fileContent = Get-Content -Path $AuthFilePath -Raw

$threadsPattern = 'THREADS_ACCESS_TOKEN\s*=\s*["\x27]([^"\x27]+)["\x27]'
$igPattern = 'IG_ACCESS_TOKEN\s*=\s*["\x27]([^"\x27]+)["\x27]'

$threadsMatch = [regex]::Match($fileContent, $threadsPattern)
$igMatch = [regex]::Match($fileContent, $igPattern)

if (-not $threadsMatch.Success -or -not $igMatch.Success) {
    Write-Error "Failed to parse tokens"
    exit 1
}

$oldThreadsToken = $threadsMatch.Groups[1].Value
$oldIgToken = $igMatch.Groups[1].Value

try {
    Write-Host "Refreshing Threads token..." -ForegroundColor Cyan
    $threadsResponse = Invoke-RestMethod -Uri "https://graph.threads.net/refresh_access_token" -Method Get -Body @{
        grant_type   = "th_refresh_token"
        access_token = $oldThreadsToken
    }
    if ($threadsResponse.access_token) {
        $newThreadsToken = $threadsResponse.access_token
        Write-Host "Threads token refreshed!" -ForegroundColor Green
    }
    else {
        $newThreadsToken = $null
    }
}
catch {
    Write-Warning "Error refreshing Threads token: this might not have an expiry or be an invalid token"
    $newThreadsToken = $null
}

try {
    Write-Host "Refreshing Instagram token..." -ForegroundColor Cyan
    $igResponse = Invoke-RestMethod -Uri "https://graph.instagram.com/refresh_access_token" -Method Post -Body @{
        grant_type   = "ig_refresh_token"
        access_token = $oldIgToken
    }
    if ($igResponse.access_token) {
        $newIgToken = $igResponse.access_token
        Write-Host "Instagram token refreshed!" -ForegroundColor Green
    }
    else {
        $newIgToken = $null
    }
}
catch {
    Write-Warning "Error refreshing Instagram token: this might not have an expiry or be an invalid token"
    $newIgToken = $null
}

$updatedContent = $fileContent

if ($newThreadsToken) {
    $replacePattern = 'THREADS_ACCESS_TOKEN\s*=\s*["\x27][^"\x27]+["\x27]'
    $replacement = 'THREADS_ACCESS_TOKEN = "' + $newThreadsToken + '"'
    $updatedContent = [regex]::Replace($updatedContent, $replacePattern, $replacement)
}

if ($newIgToken) {
    $replacePattern = 'IG_ACCESS_TOKEN\s*=\s*["\x27][^"\x27]+["\x27]'
    $replacement = 'IG_ACCESS_TOKEN = "' + $newIgToken + '"'
    $updatedContent = [regex]::Replace($updatedContent, $replacePattern, $replacement)
}

if ($newThreadsToken -or $newIgToken) {
    Set-Content -Path $AuthFilePath -Value $updatedContent -NoNewline
    Write-Host "Updated $AuthFilePath" -ForegroundColor Green
}
else {
    Write-Warning "No tokens updated"
}
