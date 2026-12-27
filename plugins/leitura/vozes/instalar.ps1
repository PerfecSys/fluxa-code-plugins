# Leitura's neural voices (Kokoro and Piper) on this computer: makes the environment Leitura's
# backend.py uses — %USERPROFILE%\fluxa-vozes, or where FLUXA_VOZES says — with Python 3.12, torch for
# the CPU only, Kokoro and Piper, and downloads the models into modelos\ (about 1 GB in all). After
# that, nothing leaves the machine: vozes.py runs with Hugging Face switched off.
#
#     powershell -ExecutionPolicy Bypass -File instalar.ps1
#
# Running it again does no harm: what is already installed or downloaded stays. Then close and open the
# editor: the voices show in Leitura's list of voices. To remove them, delete the fluxa-vozes folder.

$pasta = if ($env:FLUXA_VOZES) { $env:FLUXA_VOZES } else { Join-Path $env:USERPROFILE "fluxa-vozes" }
$venv = Join-Path $pasta ".venv"
$py = Join-Path $venv "Scripts\python.exe"
$programa = Join-Path $PSScriptRoot "vozes.py"

# What the person reads: in Portuguese on a Portuguese Windows, else in English
$pt = (Get-UICulture).TwoLetterISOLanguageName -eq "pt"
$env:FLUXA_VOZES_LANG = if ($pt) { "pt" } else { "en" }
function Said([string]$portuguese, [string]$english) { if ($pt) { $portuguese } else { $english } }
function Fail([string]$portuguese, [string]$english) {
    Write-Host (Said "Não deu certo: $portuguese" "It didn't work: $english") -ForegroundColor Red
    exit 1
}

New-Item -ItemType Directory -Force -Path $pasta | Out-Null

if (-not (Test-Path $py)) {
    # Kokoro 0.9 doesn't run on Python 3.13 or later
    & py -3.12 -c "pass"
    if ($LASTEXITCODE -ne 0) { Fail "falta o Python 3.12 (winget install Python.Python.3.12). Instale e rode de novo." "Python 3.12 is missing (winget install Python.Python.3.12). Install it and run this again." }
    Write-Host (Said "Criando o ambiente em $venv…" "Making the environment in $venv…")
    & py -3.12 -m venv $venv
    if ($LASTEXITCODE -ne 0) { Fail "o ambiente não foi criado." "the environment was not made." }
}

Write-Host (Said "Instalando o torch (só de CPU)…" "Installing torch (CPU only)…")
& $py -m pip install --disable-pip-version-check --quiet torch --index-url https://download.pytorch.org/whl/cpu
if ($LASTEXITCODE -ne 0) { Fail "o torch não foi instalado." "torch was not installed." }

Write-Host (Said "Instalando o Kokoro e o Piper…" "Installing Kokoro and Piper…")
& $py -m pip install --disable-pip-version-check --quiet "kokoro==0.9.4" "piper-tts==1.9.1" num2words
if ($LASTEXITCODE -ne 0) { Fail "o Kokoro e o Piper não foram instalados." "Kokoro and Piper were not installed." }

Write-Host (Said "Baixando os modelos e conferindo cada voz…" "Downloading the models and checking each voice…")
$env:FLUXA_VOZES = $pasta
& $py $programa --baixar
if ($LASTEXITCODE -ne 0) { Fail "os modelos não foram baixados." "the models were not downloaded." }

Write-Host (Said "Pronto. Feche e abra o Fluxa Code: as vozes estão na lista de vozes da Leitura." "Done. Close and open Fluxa Code: the voices are in the Reading extension's list of voices.") -ForegroundColor Green
