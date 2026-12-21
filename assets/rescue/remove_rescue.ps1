# Syntra 解除安裝：移除 Windows 修復畫面裡的「Syntra 救援」與 ProgramData\Syntra\Rescue。
# 由解除安裝程式以系統管理員身分執行。來救不是來傷：修改修復環境前先備份，失敗就放回原本的映像並重新啟用。
param([string]$ResultFile = "")
$ErrorActionPreference = "Stop"
$log = New-Object System.Collections.Generic.List[string]
$root = Join-Path $env:ProgramData "Syntra\Rescue"
$state = Join-Path $root "winre_state.json"
$winreLocal = Join-Path $env:SystemRoot "System32\Recovery\Winre.wim"

function Test-WinRE { $o = (& reagentc /info) -join "`n"; return ($o -match '\\\\\?\\GLOBALROOT\\device\\harddisk\d+\\partition\d+') }

$installed = $false
try { $installed = ((Get-Content $state -Raw -Encoding UTF8 | ConvertFrom-Json).installed -eq $true) } catch {}

if ($installed -and (Test-WinRE)) {
    $mount = Join-Path $env:TEMP ("syntra_rm_" + [guid]::NewGuid().ToString("N"))
    $backup = Join-Path $env:TEMP ("syntra_winre_backup_" + [guid]::NewGuid().ToString("N") + ".wim")
    New-Item -ItemType Directory -Path $mount | Out-Null
    $mounted = $false
    try {
        $info = (& reagentc /info) -join "`n"
        $loc = [regex]::Match($info, '\\\\\?\\GLOBALROOT\\device\\harddisk\d+\\partition\d+\\\S*').Value
        Copy-Item -LiteralPath ($loc.TrimEnd('\') + "\winre.wim") -Destination $backup
        & reagentc /disable | Out-Null
        if (-not (Test-Path $winreLocal)) { throw "Winre.wim not found after disable" }
        & dism /Mount-Image "/ImageFile:$winreLocal" /Index:1 "/MountDir:$mount" | Out-Null
        if ($LASTEXITCODE -ne 0) { throw "mount failed" }
        $mounted = $true
        $tools = Join-Path $mount "Sources\Recovery\Tools"
        $cfg = Join-Path $tools "WinREConfig.xml"
        if ((Test-Path $cfg) -and ((Get-Content $cfg -Raw) -match "SyntraRescue\.exe")) {
            Remove-Item -LiteralPath $cfg -Force
            Remove-Item -LiteralPath (Join-Path $tools "SyntraRescue.exe") -Force -ErrorAction SilentlyContinue
        }
        & dism /Unmount-Image "/MountDir:$mount" /Commit | Out-Null
        if ($LASTEXITCODE -ne 0) { throw "commit failed" }
        $mounted = $false
        & reagentc /enable | Out-Null
        if (-not (Test-WinRE)) { throw "enable failed" }
        $log.Add("removed Syntra Rescue from Windows Recovery")
    } catch {
        $log.Add("winre removal failed: " + $_.Exception.Message)
        if ($mounted) { & dism /Unmount-Image "/MountDir:$mount" /Discard | Out-Null }
        if (-not (Test-WinRE)) {
            if (Test-Path $backup) { Copy-Item -LiteralPath $backup -Destination $winreLocal -Force }
            & reagentc /enable | Out-Null
        }
        $log.Add("winre enabled: " + (Test-WinRE))
    } finally {
        Remove-Item -LiteralPath $mount -Recurse -Force -ErrorAction SilentlyContinue
        Remove-Item -LiteralPath $backup -Force -ErrorAction SilentlyContinue
    }
}

if (Test-Path $root) {
    try {
        & takeown /F $root /R /D Y | Out-Null
        & icacls $root /reset /T /C /Q | Out-Null
        Remove-Item -LiteralPath $root -Recurse -Force
        $log.Add("removed $root")
    } catch { $log.Add("remove $root failed: " + $_.Exception.Message) }
}
if ($ResultFile) { $log -join "`r`n" | Set-Content -LiteralPath $ResultFile -Encoding UTF8 }
