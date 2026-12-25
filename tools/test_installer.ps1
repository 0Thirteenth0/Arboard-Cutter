# This script installs real software. Run only on a fresh GitHub-hosted Windows VM.
param(
    [Parameter(Mandatory)][string]$PackageDirectory,
    [string]$ExpectedIconSHA256
)

$ErrorActionPreference = 'Stop'
if ($env:GITHUB_ACTIONS -ne 'true' -or $env:RUNNER_ENVIRONMENT -ne 'github-hosted' -or
    $env:RUNNER_OS -ne 'Windows' -or ![Environment]::Is64BitProcess) {
    throw 'Requires a disposable GitHub-hosted Windows x64 runner.'
}

$work = Join-Path $env:RUNNER_TEMP 'Artboard installation checks'
$proofDir = Join-Path $work 'Icon checks'
if (!$ExpectedIconSHA256) {
    $ExpectedIconSHA256 = (Get-FileHash -LiteralPath "$PSScriptRoot\..\assets\artboard_cutter.ico").Hash
}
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
New-Item -ItemType Directory -Path $work,$appDataDir,$proofDir -Force | Out-Null
$job = Join-Path $work 'Saved artwork.artboard-job'
$markedJob = Join-Path $work 'Marked artwork.artboard-job'
$ledJob = Join-Path $work 'Screen layout.artboard-job'
$manualJob = Join-Path $work 'Manual layout.artboard-job'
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
$artwork.cuts = @{screen = @{x=20; y=10; width=60; height=25; anchor=4}; pieces = @()}
@{version = 3; profiles = @($artwork)} | ConvertTo-Json -Depth 7 | Set-Content -LiteralPath $ledJob -Encoding ASCII
$artwork.cuts = @{screen = $null; pieces = @(
    @{x=0; y=0; width=50; height=45; group=1},
    @{x=50; y=0; width=50; height=10; group=2},
    @{x=50; y=35; width=50; height=10; group=2; anchor=8}
)}
@{version = 3; profiles = @($artwork)} | ConvertTo-Json -Depth 7 | Set-Content -LiteralPath $manualJob -Encoding ASCII
$canvasJob = Join-Path $work 'Shared canvas.artboard-job'
$second = Join-Path $work 'Second artwork.png'
Copy-Item -LiteralPath $source -Destination $second
$artwork.canvas_position = @(-12.5, 44)
$artwork.export_mode = 'PDF Preserve'
$other = @{
    file_path = $second; output_name = 'Second'; panel_widths = '60 40'; height_mm = '45'
    selected = $false; export_format = 'TIFF'; canvas_position = @(115, -9.25)
}
@{version = 3; profiles = @($artwork, $other)} | ConvertTo-Json -Depth 7 | Set-Content -LiteralPath $canvasJob -Encoding ASCII
$userFiles = Get-FileHash -LiteralPath $settings,$job,$markedJob,$ledJob,$manualJob,$source,$second,$canvasJob
$flags = '/VERYSILENT /SUPPRESSMSGBOXES /NORESTART /RESTARTEXITCODE=3010'
$portable = Get-Item -LiteralPath (Join-Path $PackageDirectory 'ArtboardCutter.exe')
$version = $portable.VersionInfo.ProductVersion
$setup = Get-Item -LiteralPath (Join-Path $PackageDirectory "ArtboardCutter-$version-Setup.exe")
if ($setup.VersionInfo.ProductVersion.TrimEnd(' ') -ne $version) { throw 'Wrong installer version.' }
$portableHash = (Get-FileHash -LiteralPath $portable.FullName).Hash
$previous = '1.7.2'
if ([version]$version -le [version]$previous) { throw 'The upgrade candidate must be newer than the baseline.' }
$previousHash = '855391B2A98D096564CFCF4DE4D17B316D14690CFBABC557EB0DA956F06B6BD5'
$previousIcon = '666AA6BFB37C16E6969F249610EF983C46B649939AF0A7E062EFBD8B7B402F98'
$previousSetup = Join-Path $work "ArtboardCutter-$previous-Setup.exe"
$downloads = @{
    "ArtboardCutter-$previous-Setup.exe" = 'B15AEAAD2E4EBC1DECAC9FC0A2DB77E28E02ECC0618D71339AFBF670C379737B'
    "ArtboardCutter-$previous-Licenses.zip" = 'BCBB439E1C74DD5C37171B52AA045BFC7073369B8DC44982741A2A00CF44DFC4'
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

# PyInstaller launches a second process that owns the desktop window. Normal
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
        $count = if ($document -eq $canvasJob) { 2 } else { 1 }
        if ($queue.profiles.Count -ne $count -or $row.file_path -ne $source -or !$row.selected -or $row.panel_widths -ne '50 50' -or
            $row.overlap_marks -ne ($document -ne $job) -or
            ($row.overlap_marks -and $row.overlap_mark_opacity -ne '37')) { throw "Wrong queue for $document" }
        if ($document -eq $ledJob -and ($queue.version -ne 3 -or $row.cuts.screen.width -ne 60 -or
            $row.cuts.screen.anchor -ne 4)) { throw 'Lost the LED opening.' }
        if ($document -eq $manualJob -and ($queue.version -ne 3 -or $row.cuts.pieces.Count -ne 3 -or
            $row.cuts.pieces[2].y -ne 35 -or $row.cuts.pieces[2].anchor -ne 8)) { throw 'Lost the Manual layout.' }
        if ($document -eq $canvasJob) {
            $otherRow = $queue.profiles[1]
            # The viewport recenters the scene on load. Test the actual offset between the two boards.
            if ($row.canvas_position.Count -ne 2 -or $otherRow.canvas_position.Count -ne 2 -or
                ($otherRow.canvas_position[0] - $row.canvas_position[0]) -ne 127.5 -or
                ($otherRow.canvas_position[1] - $row.canvas_position[1]) -ne -53.25 -or
                $otherRow.file_path -ne $second -or $otherRow.selected -ne $false -or
                !$row.preserve_vectors -or $otherRow.export_format -ne 'TIFF' -or
                $row.cuts.pieces.Count -ne 3) { throw 'Lost canvas positions, selection, layout or formats.' }
        }
        # Keep the script ASCII compatible with Windows PowerShell 5.1.
        $title = [IO.Path]::GetFileName($document) + ' ' + [char]0x2014 + ' Artboard Cutter'
        $window = [InstallerTest.Window]::FindWindow([NullString]::Value, $title)
        [uint32]$ownerId = 0
        if (!$window -or ![InstallerTest.Window]::GetWindowThreadProcessId($window, [ref]$ownerId) -or
            (Get-Process -Id $ownerId).Path -ne $exe) { throw 'Unexpected owner of the application window.' }
        # WM_CLOSE lets the desktop flush settings and release its recovery snapshot.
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

# Exercise the shell's icon cache, not just the target and IconLocation of each link.
Add-Type -TypeDefinition @'
using System;
using System.Drawing;
using System.Drawing.Imaging;
using System.Runtime.InteropServices;
using System.Security.Cryptography;

namespace InstallerTest {
    [ComImport, Guid("bcc18b79-ba16-442f-80c4-8a59c30c463b"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    interface IShellItemImageFactory {
        IntPtr GetImage(Size size, uint flags);
    }

    public static class ShellIcon {
        [DllImport("shell32.dll", CharSet = CharSet.Unicode, PreserveSig = false)]
        static extern void SHCreateItemFromParsingName(string path, IntPtr context, ref Guid iid,
            [MarshalAs(UnmanagedType.Interface)] out IShellItemImageFactory item);
        [DllImport("gdi32.dll")]
        static extern bool DeleteObject(IntPtr obj);

        public static string Read(string path, int pixels, string proof) {
            Guid iid = typeof(IShellItemImageFactory).GUID;
            IShellItemImageFactory item;
            SHCreateItemFromParsingName(path, IntPtr.Zero, ref iid, out item);
            IntPtr bitmap = IntPtr.Zero;
            try {
                bitmap = item.GetImage(new Size(pixels, pixels), 4); // SIIGBF_ICONONLY
                using (Bitmap image = Image.FromHbitmap(bitmap))
                using (var stream = new System.IO.MemoryStream())
                using (var sha = SHA256.Create()) {
                    if (image.Width != pixels || image.Height != pixels)
                        throw new InvalidOperationException("Wrong icon size for " + path);
                    image.Save(stream, ImageFormat.Png);
                    byte[] png = stream.ToArray();
                    if (!String.IsNullOrEmpty(proof)) System.IO.File.WriteAllBytes(proof, png);
                    return BitConverter.ToString(sha.ComputeHash(png)).Replace("-", "");
                }
            } finally {
                if (bitmap != IntPtr.Zero) DeleteObject(bitmap);
                Marshal.ReleaseComObject(item);
            }
        }
    }
}
'@ -ReferencedAssemblies System.Drawing

function Assert-ShellArtwork($icon, $link, $label) {
    $stage = if ($link -eq $desktop) { 'desktop' } else { 'start' }
    foreach ($pixels in 16,32,48,64,96) {
        $expectedImage = [InstallerTest.ShellIcon]::Read($icon, $pixels, '')
        $proof = Join-Path $proofDir "$label-$stage-$pixels.png"
        # Explorer can process the installer's shortcut notifications asynchronously.
        for ($i = 0; $i -lt 20; $i++) {
            $actual = [InstallerTest.ShellIcon]::Read($link, $pixels, $proof)
            if ($actual -eq $expectedImage) { break }
            Start-Sleep -Milliseconds 250
        }
        if ($actual -ne $expectedImage) { throw "Stale $pixels px icon for $link after $label" }
        if ($pixels -le 32 -and $label -notlike 'previous*') {
            $portableIcon = [InstallerTest.ShellIcon]::Read($portable.FullName, $pixels, '')
            if ($portableIcon -ne $expectedImage) { throw "Wrong portable icon at $pixels px" }
        }
    }
    Write-Output "PASS $label $stage shortcut matches installed artwork at 16, 32, 48, 64 and 96 px"
}

function Assert-Installed($dir, $expected, $hash, $hasDesktopIcon, $label) {
    Write-Output "Checking $expected in $dir, registration, shortcuts and notices"
    $exe = Join-Path $dir 'ArtboardCutter.exe'
    if ((Get-FileHash -LiteralPath $exe).Hash -ne $hash) { throw "Wrong executable at $exe" }
    if ((Get-Item -LiteralPath $exe).VersionInfo.ProductVersion -ne $expected) { throw "Wrong version at $exe" }
    $entry = Get-Item -LiteralPath $uninstall
    if ($entry.GetValue('DisplayVersion') -ne $expected -or
        $entry.GetValue('InstallLocation').TrimEnd('\') -ne $dir -or
        $entry.GetValue('UninstallString').Trim('"') -ne "$dir\unins000.exe") { throw 'Bad uninstall registration.' }
    if (@(Get-ChildItem -LiteralPath $dir -Filter 'unins*.exe').Count -ne 1) { throw 'Expected one uninstaller.' }
    $icon = $exe
    if ([version]$expected -ge [version]'1.5.0') {
        $icon = $entry.GetValue('DisplayIcon')
        if (!(Test-Path -LiteralPath $icon -PathType Leaf)) { throw "Missing installed icon at '$icon'." }
        $iconHash = if ($expected -eq $previous) { $previousIcon } else { $ExpectedIconSHA256 }
        if ((Get-FileHash -LiteralPath $icon).Hash -ne $iconHash) { throw 'Wrong installed artwork.' }
        $tag = $iconHash.Substring(0,12)
        if ($icon -ne "$dir\ArtboardCutter-$tag.ico") { throw "Icon path does not match the artwork at '$icon'." }
    }
    if ((Get-Item -LiteralPath $extension).GetValue('') -ne 'ArtboardCutter.Job' -or
        (Get-Item -LiteralPath "$jobClass\shell\open\command").GetValue('') -ne ('"' + $exe + '" "%1"') -or
        (Get-Item -LiteralPath "$jobClass\DefaultIcon").GetValue('') -ne "$icon,0") { throw 'Wrong file association.' }
    $shell = New-Object -ComObject WScript.Shell
    if ((Test-Path -LiteralPath $desktop) -ne $hasDesktopIcon) { throw "Desktop shortcut expected = $hasDesktopIcon" }
    $links = @($startMenu)
    if ($hasDesktopIcon) { $links += $desktop }
    foreach ($link in $links) {
        if (!(Test-Path -LiteralPath $link)) { throw "Missing shortcut at '$link'." }
        $shortcut = $shell.CreateShortcut($link)
        if ($shortcut.TargetPath -ne $exe) { throw "Wrong target for '$link'." }
        if ($icon -ne $exe -and $shortcut.IconLocation -ne "$icon,0") { throw "Wrong icon for '$link'." }
        if ($icon -ne $exe) { Assert-ShellArtwork $icon $link $label }
    }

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
Assert-Installed $defaultDir $version $portableHash $true 'clean'
Test-JobLaunch "$defaultDir\ArtboardCutter.exe" $markedJob $true
Test-Removal $defaultDir

Write-Output "Upgrade $previous with a cached desktop shortcut at the same location"
Invoke-CheckedProcess $previousSetup $flags -Installer
Assert-Installed $defaultDir $previous $previousHash $true 'previous'
$oldImage = [InstallerTest.ShellIcon]::Read($desktop, 48, "$proofDir\previous-desktop-48.png")
Invoke-CheckedProcess $setup.FullName $flags -Installer
Assert-Installed $defaultDir $version $portableHash $true 'upgrade'
if ($previousIcon -eq $ExpectedIconSHA256 -and $oldImage -ne [InstallerTest.ShellIcon]::Read($desktop, 48, '')) {
    throw 'The cached shortcut changed despite identical icon artwork.'
}
Write-Output 'PASS Windows displays the approved desktop artwork after upgrade'
Test-JobLaunch "$defaultDir\ArtboardCutter.exe" $ledJob $true
Test-JobLaunch "$defaultDir\ArtboardCutter.exe" $canvasJob $true
Test-Removal $defaultDir

Write-Output "Install $previous at a custom path and decline the desktop shortcut"
Invoke-CheckedProcess $previousSetup ($flags + ' /MERGETASKS="!desktopicon" /DIR="' + $customDir + '"') -Installer
Assert-Installed $customDir $previous $previousHash $false 'previous-custom'
foreach ($phase in 'Upgrade','Reinstall') {
    Write-Output "$phase to $version without overriding the saved path or tasks"
    Invoke-CheckedProcess $setup.FullName $flags -Installer
    Assert-Installed $customDir $version $portableHash $false "custom-$phase"
    if ($phase -eq 'Upgrade') { Test-JobLaunch "$customDir\ArtboardCutter.exe" $job $true }
    if (Test-Path -LiteralPath $defaultDir) { throw 'Duplicate installation.' }
}
Test-Removal $customDir
Invoke-CheckedProcess $portable.FullName '--self-test'
Test-JobLaunch $portable.FullName $markedJob $false
Test-JobLaunch $portable.FullName $manualJob $false
Test-JobLaunch $portable.FullName $canvasJob $false
Assert-NotInstalled
Write-Output 'PASS portable self-test with the installed application removed'
