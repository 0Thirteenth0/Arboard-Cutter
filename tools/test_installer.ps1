# This script installs real software. Run only on a fresh GitHub-hosted Windows VM.
param([Parameter(Mandatory)][string]$PackageDirectory)

$ErrorActionPreference = 'Stop'
if ($env:GITHUB_ACTIONS -ne 'true' -or $env:RUNNER_ENVIRONMENT -ne 'github-hosted' -or
    $env:RUNNER_OS -ne 'Windows' -or ![Environment]::Is64BitProcess) {
    throw 'Requires a disposable GitHub-hosted Windows x64 runner.'
}

$work = Join-Path $env:RUNNER_TEMP 'Artboard installation checks'
$defaultDir = Join-Path $env:ProgramFiles 'Artboard Cutter'
$customDir = Join-Path $work 'Custom app directory'
$extension = 'HKLM:\Software\Classes\.artboard-job'
$jobClass = 'HKLM:\Software\Classes\ArtboardCutter.Job'
$uninstall = 'HKLM:\Software\Microsoft\Windows\CurrentVersion\Uninstall\{A75D242E-FE4F-4F65-A90D-12F43A7EA644}_is1'
$startMenu = Join-Path ([Environment]::GetFolderPath('CommonPrograms')) 'Artboard Cutter.lnk'
$desktop = Join-Path ([Environment]::GetFolderPath('CommonDesktopDirectory')) 'Artboard Cutter.lnk'
$appDataDir = Join-Path $env:LOCALAPPDATA 'ArtboardCutter'
# Earlier self-tests can already have written logs in the application data directory.
$settings = Join-Path $appDataDir 'settings.json'
foreach ($path in $work,$defaultDir,$extension,$jobClass,$uninstall,$startMenu,$desktop,$settings) {
    if (Test-Path -LiteralPath $path) { throw "Runner already has application state at $path" }
}
New-Item -ItemType Directory -Path $work,$appDataDir -Force | Out-Null
$job = Join-Path $work 'Saved artwork.artboard-job'
Set-Content -LiteralPath $settings -Encoding ASCII -Value '{"dpi":"300","presets":{"Keep":{"bleed_mm":"5"}}}'
Set-Content -LiteralPath $job -Encoding ASCII -Value '{"version":1,"profiles":[]}'
$settingsHash = (Get-FileHash -LiteralPath $settings).Hash
$jobHash = (Get-FileHash -LiteralPath $job).Hash
$flags = '/VERYSILENT /SUPPRESSMSGBOXES /NORESTART /RESTARTEXITCODE=3010'
$portable = Get-Item -LiteralPath (Join-Path $PackageDirectory 'ArtboardCutter.exe')
$version = $portable.VersionInfo.ProductVersion
$setup = Get-Item -LiteralPath (Join-Path $PackageDirectory "ArtboardCutter-$version-Setup.exe")
if ($setup.VersionInfo.ProductVersion.TrimEnd(' ') -ne $version) { throw 'Wrong installer version.' }
$portableHash = (Get-FileHash -LiteralPath $portable.FullName).Hash
$previous = '1.2.4'
$previousHash = '0ba8afcb2a14655d0f83436c07cbe8219edcf6ebc7ecb5e4c72db04fc44882ba'
$previousSetup = Join-Path $work "ArtboardCutter-$previous-Setup.exe"
$downloads = @{
    "ArtboardCutter-$previous-Setup.exe" = 'f2a7747714322605d1e0ef58b43d15daee639e226b3514e3c1bbfaed22466dbc'
    "ArtboardCutter-$previous-Licenses.zip" = '39a66eb5b08533d3332ce5e9568fa337e4273ad9604ba1a2828361c3b7d48108'
}
$ProgressPreference = 'SilentlyContinue'
foreach ($name in $downloads.Keys) {
    $file = Join-Path $work $name
    $url = "https://github.com/0Thirteenth0/Arboard-Cutter/releases/download/v$previous/$name"
    Invoke-WebRequest -UseBasicParsing -Uri $url -OutFile $file -TimeoutSec 120
    if ((Get-FileHash -LiteralPath $file).Hash -ne $downloads[$name]) { throw "Checksum failure for $name" }
}
Expand-Archive -LiteralPath "$work\ArtboardCutter-$previous-Licenses.zip" -DestinationPath "$work\$previous"
Expand-Archive -LiteralPath "$PackageDirectory\ArtboardCutter-$version-Licenses.zip" -DestinationPath "$work\$version"
Write-Output "Verified previous release $previous and identified candidate $version on $env:ImageOS $env:ImageVersion"
Write-Output "Candidate setup SHA256 $((Get-FileHash -LiteralPath $setup.FullName).Hash)"
Write-Output "Portable SHA256 $portableHash"

function Invoke-CheckedProcess($file, $arguments) {
    $process = Start-Process -FilePath $file -ArgumentList $arguments -WorkingDirectory $work -WindowStyle Hidden -Wait -PassThru
    if ($process.ExitCode -ne 0) { throw "$file exited with $($process.ExitCode)" }
}

function Assert-UserData {
    if ((Get-FileHash -LiteralPath $settings).Hash -ne $settingsHash -or
        (Get-FileHash -LiteralPath $job).Hash -ne $jobHash) { throw 'User files changed.' }
}

function Assert-Installed($dir, $expected, $hash, $hasDesktopIcon) {
    $exe = Join-Path $dir 'ArtboardCutter.exe'
    if ((Get-FileHash -LiteralPath $exe).Hash -ne $hash) { throw "Wrong executable at $exe" }
    $entry = Get-Item -LiteralPath $uninstall
    if ($entry.GetValue('DisplayVersion') -ne $expected -or
        $entry.GetValue('InstallLocation').TrimEnd('\') -ne $dir -or
        $entry.GetValue('UninstallString').Trim('"') -ne "$dir\unins000.exe") { throw 'Bad uninstall registration.' }
    if (@(Get-ChildItem -LiteralPath $dir -Filter 'unins*.exe').Count -ne 1) { throw 'Expected one uninstaller.' }
    if ((Get-Item -LiteralPath $extension).GetValue('') -ne 'ArtboardCutter.Job' -or
        (Get-Item -LiteralPath "$jobClass\shell\open\command").GetValue('') -ne ('"' + $exe + '" "%1"') -or
        (Get-Item -LiteralPath "$jobClass\DefaultIcon").GetValue('') -ne "$exe,0") { throw 'Wrong file association.' }
    $shell = New-Object -ComObject WScript.Shell
    $target = $shell.CreateShortcut($startMenu).TargetPath
    if ($target -ne $exe) { throw "Start menu shortcut points to '$target', expected '$exe'." }
    if ((Test-Path -LiteralPath $desktop) -ne $hasDesktopIcon) { throw "Desktop shortcut expected = $hasDesktopIcon" }
    if ($hasDesktopIcon -and $shell.CreateShortcut($desktop).TargetPath -ne $exe) { throw 'Wrong desktop shortcut target.' }

    $noticeDir = "$work\$expected"
    $notices = Get-ChildItem -LiteralPath $noticeDir -Recurse -File
    foreach ($file in $notices) {
        $name = $file.FullName.Substring($noticeDir.Length + 1)
        if ((Get-FileHash -LiteralPath "$dir\$name").Hash -ne (Get-FileHash -LiteralPath $file.FullName).Hash) {
            throw "Wrong notice contents at $name"
        }
    }
    Invoke-CheckedProcess $exe '--self-test'
    Assert-UserData
    Write-Output "PASS $expected in $dir, executable, registration, shortcuts, $($notices.Count) notices, self-test and user files"
    foreach ($file in (Get-ChildItem -LiteralPath "$dir\licenses" -File -Recurse)) {
        $relative = $file.FullName.Substring($dir.Length + 1)
        if (!(Test-Path -LiteralPath "$noticeDir\$relative")) { throw "Stale license after install at $relative" }
    }
}

function Test-Removal($dir) {
    Invoke-CheckedProcess "$dir\unins000.exe" '/VERYSILENT /SUPPRESSMSGBOXES /NORESTART'
    for ($i = 0; $i -lt 40 -and (Test-Path -LiteralPath $dir); $i++) { Start-Sleep -Milliseconds 250 }
    foreach ($path in $dir,$jobClass,$extension,$uninstall,$startMenu,$desktop) {
        if (Test-Path -LiteralPath $path) { throw "Left behind after uninstall at $path" }
    }
    Assert-UserData
    Write-Output 'PASS removal of application directory, file association, uninstall entry and shortcuts, user files preserved'
}

Write-Output 'Clean installation at the default path with the default desktop shortcut'
Invoke-CheckedProcess $setup.FullName $flags
Assert-Installed $defaultDir $version $portableHash $true
Test-Removal $defaultDir

Write-Output "Install $previous at a custom path and decline the desktop shortcut"
Invoke-CheckedProcess $previousSetup ($flags + ' /MERGETASKS="!desktopicon" /DIR="' + $customDir + '"')
Assert-Installed $customDir $previous $previousHash $false
foreach ($phase in 'Upgrade','Reinstall') {
    Write-Output "$phase to $version without overriding the saved path or tasks"
    Invoke-CheckedProcess $setup.FullName $flags
    Assert-Installed $customDir $version $portableHash $false
    if (Test-Path -LiteralPath $defaultDir) { throw 'Duplicate installation.' }
}
Test-Removal $customDir
Invoke-CheckedProcess $portable.FullName '--self-test'
Assert-UserData
Write-Output 'PASS portable self-test with the installed application removed'
