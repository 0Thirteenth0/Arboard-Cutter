param(
    [string]$CertificateThumbprint = $env:ARTBOARD_CUTTER_CERT_THUMBPRINT
)

$ErrorActionPreference = "Stop"
$ProjectRoot = Split-Path -Parent $PSScriptRoot
$Executable = Join-Path $ProjectRoot "dist\ArtboardCutter.exe"
$InstallerScript = Join-Path $ProjectRoot "installer\ArtboardCutter.iss"
$ReleaseDir = Join-Path $ProjectRoot "release"

# The release command must produce both binaries. Fail before rebuilding the
# standalone executable if a required tool is missing.
$Compiler = Get-Command ISCC.exe -CommandType Application -ErrorAction SilentlyContinue
if ($Compiler) {
    $Inno = $Compiler.Source
} else {
    $Inno = @(
        "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe"
        "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe"
        "$env:ProgramFiles\Inno Setup 6\ISCC.exe"
    ) | Where-Object { Test-Path -LiteralPath $_ -PathType Leaf } | Select-Object -First 1
}
if (-not $Inno) {
    throw "Inno Setup 6 is required for a release. For the portable application alone, run build_exe.bat."
}

Push-Location $ProjectRoot
try {
    & .\build_exe.bat
    if ($LASTEXITCODE -ne 0) { throw "Executable build failed." }
    $Version = & .\.venv\Scripts\python.exe -c "from src.artboard_cutter_core.version import APP_VERSION; print(APP_VERSION)"
    if ($LASTEXITCODE -ne 0 -or (Get-Item -LiteralPath $Executable).VersionInfo.ProductVersion -ne $Version) {
        throw "Executable version check failed."
    }
    $Check = Start-Process -FilePath $Executable -ArgumentList '--self-test' -WindowStyle Hidden -Wait -PassThru
    if ($Check.ExitCode -ne 0) { throw "Packaged application self-test failed." }

    $SignTool = Get-Command signtool.exe -ErrorAction SilentlyContinue
    if ($CertificateThumbprint) {
        if (-not $SignTool) { throw "signtool.exe is required when a certificate thumbprint is supplied." }
        & $SignTool.Source sign /sha1 $CertificateThumbprint /fd SHA256 /tr http://timestamp.digicert.com /td SHA256 $Executable
        if ($LASTEXITCODE -ne 0) { throw "Executable signing failed." }
    }

    & $Inno $InstallerScript
    if ($LASTEXITCODE -ne 0) { throw "Installer build failed." }

    $Setup = Get-Item -LiteralPath (Join-Path $ReleaseDir "ArtboardCutter-$Version-Setup.exe")
    # Inno Setup pads the text version resource with spaces.
    if ($Setup.VersionInfo.ProductVersion.TrimEnd(' ') -ne $Version) { throw "Installer version check failed." }
    if ($CertificateThumbprint) {
        & $SignTool.Source sign /sha1 $CertificateThumbprint /fd SHA256 /tr http://timestamp.digicert.com /td SHA256 $Setup.FullName
        if ($LASTEXITCODE -ne 0) { throw "Installer signing failed." }
    }
    Write-Output "Installer built at $($Setup.FullName). See docs/releasing.md to assemble the full distribution."
}
finally {
    Pop-Location
}
