# As vozes neurais da Leitura (Kokoro e Piper) neste computador: cria o ambiente que o backend.py
# da Leitura usa — %USERPROFILE%\fluxa-vozes, ou onde FLUXA_VOZES disser — com o Python 3.12, o torch
# só de CPU, o Kokoro e o Piper, e baixa os modelos para modelos\ (cerca de 1 GB ao todo). Depois
# disso, nada mais sai da máquina: o vozes.py roda com o Hugging Face desligado.
#
#     powershell -ExecutionPolicy Bypass -File instalar.ps1
#
# Rodar de novo não estraga nada: o que já está instalado ou baixado fica. Depois, feche e abra o
# editor: as vozes aparecem na lista de vozes da Leitura. Para tirar, apague a pasta fluxa-vozes.

$pasta = if ($env:FLUXA_VOZES) { $env:FLUXA_VOZES } else { Join-Path $env:USERPROFILE "fluxa-vozes" }
$venv = Join-Path $pasta ".venv"
$py = Join-Path $venv "Scripts\python.exe"
$programa = Join-Path $PSScriptRoot "vozes.py"

function Falhou([string]$o) {
    Write-Host "Não deu certo: $o" -ForegroundColor Red
    exit 1
}

New-Item -ItemType Directory -Force -Path $pasta | Out-Null

if (-not (Test-Path $py)) {
    # o Kokoro 0.9 não roda no Python 3.13 em diante
    & py -3.12 -c "pass"
    if ($LASTEXITCODE -ne 0) { Falhou "falta o Python 3.12 (winget install Python.Python.3.12) e rode de novo." }
    Write-Host "Criando o ambiente em $venv…"
    & py -3.12 -m venv $venv
    if ($LASTEXITCODE -ne 0) { Falhou "o ambiente não foi criado." }
}

Write-Host "Instalando o torch (só de CPU)…"
& $py -m pip install --disable-pip-version-check --quiet torch --index-url https://download.pytorch.org/whl/cpu
if ($LASTEXITCODE -ne 0) { Falhou "o torch não foi instalado." }

Write-Host "Instalando o Kokoro e o Piper…"
& $py -m pip install --disable-pip-version-check --quiet "kokoro==0.9.4" "piper-tts==1.9.1" num2words
if ($LASTEXITCODE -ne 0) { Falhou "o Kokoro e o Piper não foram instalados." }

Write-Host "Baixando os modelos e conferindo cada voz…"
$env:FLUXA_VOZES = $pasta
& $py $programa --baixar
if ($LASTEXITCODE -ne 0) { Falhou "os modelos não foram baixados." }

Write-Host "Pronto. Feche e abra o Fluxa Code: as vozes estão na lista de vozes da Leitura." -ForegroundColor Green
