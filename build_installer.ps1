param(
    [Parameter(Mandatory = $true)]
    [string]$InnoCompiler
)

$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
$python = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
$bootstrapper = Join-Path $PSScriptRoot 'tools\MicrosoftEdgeWebview2Setup.exe'
if (-not (Test-Path -LiteralPath $python)) { throw 'Create the project Python environment first.' }
if (-not (Test-Path -LiteralPath $InnoCompiler)) { throw 'Inno Setup ISCC.exe was not found.' }
if (-not (Test-Path -LiteralPath $bootstrapper)) { throw 'Download the Microsoft WebView2 bootstrapper to tools\MicrosoftEdgeWebview2Setup.exe first.' }
& $python '.\tools\download_models.py'
if ($LASTEXITCODE -ne 0) { throw 'Local AI models could not be prepared.' }
$signature = Get-AuthenticodeSignature -LiteralPath $bootstrapper
if ($signature.Status -ne 'Valid' -or $signature.SignerCertificate.Subject -notmatch 'Microsoft') {
    throw 'The WebView2 bootstrapper does not have a valid Microsoft signature.'
}

& $python -m PyInstaller --noconfirm PhotoOrganizer.spec
if ($LASTEXITCODE -ne 0) { throw 'Application build failed.' }
& $InnoCompiler /Qp '.\installer\PhotoOrganizer.iss'
if ($LASTEXITCODE -ne 0) { throw 'Installer build failed.' }
Write-Host 'Installer created in installer-output\PhotoOrganizer-Setup-1.1.1.exe'
