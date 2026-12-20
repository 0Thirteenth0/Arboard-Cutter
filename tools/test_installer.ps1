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
foreach ($path in $work,$defaultDir,$extension,$jobClass,$uninstall,$startMenu,$desktop,$settings,
    'HKCU:\Software\Classes\.artboard-job','HKCU:\Software\Classes\ArtboardCutter.Job') {
    if (Test-Path -LiteralPath $path) { throw "Runner already has application state at $path" }
}
New-Item -ItemType Directory -Path $work,$appDataDir -Force | Out-Null
$job = Join-Path $work 'Saved artwork.artboard-job'
$markedJob = Join-Path $work 'Marked artwork.artboard-job'
$source = Join-Path $work 'Original artwork.png'
[IO.File]::WriteAllBytes($source, [Convert]::FromBase64String(
    'iVBORw0KGgoAAAANSUhEUgAAABgAAAAMCAIAAAD3UuoiAAAAH0lEQVR4nGOM6rnDQA3ARBVTGEYNIgaMBjZhMPjCCAAsqAHagAtRXgAAAABJRU5ErkJggg=='
))
Set-Content -LiteralPath $settings -Encoding ASCII -Value '{"dpi":"300","presets":{"Keep":{"bleed_mm":"5"}}}'
$artwork = @{
    file_path = $source; output_name = 'Test artwork'; panel_widths = '50 50'
    height_mm = '45'; bleed_mm = '5'; overlap_mm = '8'; selected = $true
}
@{version = 1; profiles = @($artwork)} | ConvertTo-Json -Depth 4 | Set-Content -LiteralPath $job -Encoding ASCII
$artwork.overlap_marks = $true
$artwork.overlap_mark_opacity = '37'
@{version = 2; profiles = @($artwork)} | ConvertTo-Json -Depth 4 | Set-Content -LiteralPath $markedJob -Encoding ASCII
$userFiles = Get-FileHash -LiteralPath $settings,$job,$markedJob,$source
$flags = '/VERYSILENT /SUPPRESSMSGBOXES /NORESTART /RESTARTEXITCODE=3010'
$portable = Get-Item -LiteralPath (Join-Path $PackageDirectory 'ArtboardCutter.exe')
$version = $portable.VersionInfo.ProductVersion
$setup = Get-Item -LiteralPath (Join-Path $PackageDirectory "ArtboardCutter-$version-Setup.exe")
if ($setup.VersionInfo.ProductVersion.TrimEnd(' ') -ne $version) { throw 'Wrong installer version.' }
$portableHash = (Get-FileHash -LiteralPath $portable.FullName).Hash
$previous = '1.3.0'
if ([version]$version -le [version]$previous) { throw 'The upgrade candidate must be newer than the baseline.' }
$previousHash = '03582796da4028bcc6b50ebf9d53bbe36e1778f90f3e32f88ab41a833f2b7f96'
$previousSetup = Join-Path $work "ArtboardCutter-$previous-Setup.exe"
$downloads = @{
    "ArtboardCutter-$previous-Setup.exe" = 'a3bcc43a892b12e01437879cbc32dd839a3a806144044dda1b29534b764200ec'
    "ArtboardCutter-$previous-Licenses.zip" = 'e5837e84e6b6a94c3663385f8e6f083aa9ba2a0e95afa248242186cb9e23e564'
}
$ProgressPreference = 'SilentlyContinue'
foreach ($name in $downloads.Keys) {
    $file = Join-Path $work $name
    $url = "https://github.com/0Thirteenth0/Artboard-Cutter/releases/download/v$previous/$name"
    Invoke-WebRequest -UseBasicParsing -Uri $url -OutFile $file -TimeoutSec 120
    if ((Get-FileHash -LiteralPath $file).Hash -ne $downloads[$name]) { throw "Checksum failure for $name" }
    Write-Output "Verified $name SHA256 $($downloads[$name])"
}
Expand-Archive -LiteralPath "$work\ArtboardCutter-$previous-Licenses.zip" -DestinationPath "$work\$previous"
$noticeArchive = Join-Path $PackageDirectory "ArtboardCutter-$version-Licenses.zip"
Expand-Archive -LiteralPath $noticeArchive -DestinationPath "$work\$version"
Write-Output "Verified previous release $previous and identified candidate $version on $env:ImageOS $env:ImageVersion"
Write-Output "Candidate setup SHA256 $((Get-FileHash -LiteralPath $setup.FullName).Hash)"
Write-Output "Portable SHA256 $portableHash"
Write-Output "Candidate notices SHA256 $((Get-FileHash -LiteralPath $noticeArchive).Hash)"

function Invoke-CheckedProcess($file, $arguments, [switch]$Installer, [int]$TimeoutSeconds = 120) {
    $log = Join-Path $work 'packaged-self-test-error.log'
    if ($Installer) {
        $log = Join-Path $work ("inno-" + [guid]::NewGuid() + ".log")
        $arguments += ' /LOG="' + $log + '"'
    }
    # Start-Process -Wait can block on unrelated long-lived descendants.
    # Wait for the launcher and verify the actual installed state separately.
    Write-Output "Starting $file $arguments"
    $process = Start-Process -FilePath $file -ArgumentList $arguments -WorkingDirectory $work -WindowStyle Hidden -PassThru
    try {
        if (!$process.WaitForExit($TimeoutSeconds * 1000)) {
            if (!$process.HasExited) { $process.Kill() }
            throw "$file timed out after $TimeoutSeconds seconds (PID $($process.Id))"
        }
        if ($process.ExitCode -ne 0) { throw "$file exited with $($process.ExitCode)" }
        Write-Output "Completed $file (exit 0)"
    } catch {
        if (Test-Path -LiteralPath $log) {
            Get-Content -LiteralPath $log -Tail 40 -ErrorAction Continue
        }
        throw
    } finally {
        $process.Dispose()
    }
}

function Assert-UserData {
    foreach ($file in $userFiles) {
        if ((Get-FileHash -LiteralPath $file.Path).Hash -ne $file.Hash) { throw "User file changed at $($file.Path)" }
    }
}

# PyInstaller launches a second process that owns the Tk window. Normal
# Process.CloseMainWindow() cannot find a hidden top-level window.
Add-Type -Namespace InstallerTest -Name Window -MemberDefinition @'
    [DllImport("user32.dll", CharSet = CharSet.Unicode)]
    public static extern IntPtr FindWindow(string className, string title);
    [DllImport("user32.dll")]
    public static extern uint GetWindowThreadProcessId(IntPtr hwnd, out uint processId);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)]
    public static extern bool PostMessage(IntPtr hwnd, uint message, IntPtr wParam, IntPtr lParam);
'@

function Test-JobLaunch($exe, $document, [bool]$associated) {
    # Closing the GUI legitimately updates settings. Isolate these edits
    # from the byte-for-byte checks on the user's files.
    $originalData = $env:LOCALAPPDATA
    $app = $null
    $env:LOCALAPPDATA = Join-Path $work ([guid]::NewGuid().ToString())
    try {
        $data = Join-Path $env:LOCALAPPDATA 'ArtboardCutter'
        New-Item -ItemType Directory -Path $data -Force | Out-Null
        $copy = Join-Path $data 'settings.json'
        Copy-Item -LiteralPath $settings -Destination $copy
        if ($associated) {
            $app = Start-Process -FilePath $document -Verb Open -WorkingDirectory $work -WindowStyle Hidden -PassThru
        } else {
            $app = Start-Process -FilePath $exe -ArgumentList ('"' + $document + '"') -WorkingDirectory $work -WindowStyle Hidden -PassThru
        }
        if (!$app) { throw "Could not start the launcher for $document" }
        $deadline = [DateTime]::UtcNow.AddSeconds(60)
        do {
            if ($app.HasExited) { throw "Application closed before loading $document" }
            Start-Sleep -Milliseconds 250
            $snapshot = Get-ChildItem -LiteralPath $data -File -Filter 'session-recovery-*.artboard-job.json'
        } until ($snapshot -or [DateTime]::UtcNow -gt $deadline)
        if (!$snapshot -or @($snapshot).Count -ne 1) { throw "No unique loaded queue for $document" }
        $queue = Get-Content -LiteralPath $snapshot.FullName -Raw -Encoding UTF8 | ConvertFrom-Json
        $row = $queue.profiles[0]
        if ($queue.profiles.Count -ne 1 -or $row.file_path -ne $source -or $row.panel_widths -ne '50 50' -or
            $row.overlap_marks -ne ($document -eq $markedJob) -or
            ($row.overlap_marks -and $row.overlap_mark_opacity -ne '37')) { throw "Wrong queue for $document" }
        $window = [InstallerTest.Window]::FindWindow('TkTopLevel', 'Artboard Cutter')
        [uint32]$ownerId = 0
        if (!$window -or ![InstallerTest.Window]::GetWindowThreadProcessId($window, [ref]$ownerId) -or
            (Get-Process -Id $ownerId).Path -ne $exe) { throw 'Unexpected owner of the application window.' }
        # WM_CLOSE allows Tk to flush the settings and remove the recovery snapshot.
        if (![InstallerTest.Window]::PostMessage($window, 0x10, [IntPtr]::Zero, [IntPtr]::Zero) -or
            !$app.WaitForExit(30000) -or $app.ExitCode -ne 0 -or (Test-Path -LiteralPath $snapshot.FullName)) {
            throw 'Application did not close cleanly.'
        }
        $saved = Get-Content -LiteralPath $copy -Raw -Encoding UTF8 | ConvertFrom-Json
        if ($saved.presets.Keep.bleed_mm -ne '5') { throw 'Saved preset lost on GUI exit.' }
        Assert-UserData
        Write-Output "PASS opened $document in $exe, checked queue, preset and normal exit"
    } finally {
        $env:LOCALAPPDATA = $originalData
        if ($app) { $app.Dispose() }
    }
}

function Assert-Installed($dir, $expected, $hash, $hasDesktopIcon) {
    Write-Output "Checking $expected in $dir, registration, shortcuts and notices"
    $exe = Join-Path $dir 'ArtboardCutter.exe'
    if ((Get-FileHash -LiteralPath $exe).Hash -ne $hash) { throw "Wrong executable at $exe" }
    if ((Get-Item -LiteralPath $exe).VersionInfo.ProductVersion -ne $expected) { throw "Wrong version at $exe" }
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
    foreach ($file in (Get-ChildItem -LiteralPath "$dir\licenses" -File -Recurse)) {
        $relative = $file.FullName.Substring($dir.Length + 1)
        if (!(Test-Path -LiteralPath "$noticeDir\$relative")) { throw "Stale license after install at $relative" }
    }
    Invoke-CheckedProcess $exe '--self-test'
    Assert-UserData
    Write-Output "PASS $expected in $dir, executable, registration, shortcuts, $($notices.Count) notices, self-test and user files"
}

function Assert-NotInstalled {
    foreach ($path in $defaultDir,$customDir,$jobClass,$extension,$uninstall,$startMenu,$desktop) {
        if (Test-Path -LiteralPath $path) { throw "Unexpected installed state at $path" }
    }
    Assert-UserData
}

function Test-Removal($dir) {
    Invoke-CheckedProcess "$dir\unins000.exe" '/VERYSILENT /SUPPRESSMSGBOXES /NORESTART' -Installer
    # The temporary uninstaller can finish removing files after its launcher exits.
    for ($i = 0; $i -lt 120 -and (Test-Path -LiteralPath $dir); $i++) { Start-Sleep -Milliseconds 250 }
    Assert-NotInstalled
    Write-Output 'PASS removal of application directory, file association, uninstall entry and shortcuts, user files preserved'
}

Invoke-CheckedProcess $portable.FullName '--self-test'
Assert-NotInstalled
Write-Output 'PASS portable self-test before installation, no shortcuts or registrations created'

Write-Output 'Clean installation at the default path with the default desktop shortcut'
Invoke-CheckedProcess $setup.FullName $flags -Installer
Assert-Installed $defaultDir $version $portableHash $true
Test-JobLaunch "$defaultDir\ArtboardCutter.exe" $markedJob $true
Test-Removal $defaultDir

Write-Output "Install $previous at a custom path and decline the desktop shortcut"
Invoke-CheckedProcess $previousSetup ($flags + ' /MERGETASKS="!desktopicon" /DIR="' + $customDir + '"') -Installer
Assert-Installed $customDir $previous $previousHash $false
foreach ($phase in 'Upgrade','Reinstall') {
    Write-Output "$phase to $version without overriding the saved path or tasks"
    Invoke-CheckedProcess $setup.FullName $flags -Installer
    Assert-Installed $customDir $version $portableHash $false
    if ($phase -eq 'Upgrade') { Test-JobLaunch "$customDir\ArtboardCutter.exe" $job $true }
    if (Test-Path -LiteralPath $defaultDir) { throw 'Duplicate installation.' }
}
Test-Removal $customDir
Invoke-CheckedProcess $portable.FullName '--self-test'
Test-JobLaunch $portable.FullName $markedJob $false
Assert-NotInstalled
Write-Output 'PASS portable self-test with the installed application removed'
