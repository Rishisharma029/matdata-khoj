# Optional helper script: Install Tesseract-OCR + Hindi (hin.traineddata) for SCANNED image PDFs
# Run in PowerShell: powershell -ExecutionPolicy Bypass -File .\setup_ocr.ps1

$ErrorActionPreference = "Stop"

Write-Host "=== Setting up Hindi OCR (Tesseract) for Scanned Electoral Roll PDFs ===" -ForegroundColor Cyan

$tessExe = "C:\Program Files\Tesseract-OCR\tesseract.exe"
if (-not (Test-Path $tessExe)) {
    if (Get-Command winget -ErrorAction SilentlyContinue) {
        Write-Host "Installing UB-Mannheim.TesseractOCR via winget..." -ForegroundColor Yellow
        winget install --id UB-Mannheim.TesseractOCR -e --accept-source-agreements --accept-package-agreements
    } else {
        Write-Host "winget not found. Please install Tesseract manually from https://github.com/UB-Mannheim/tesseract/wiki" -ForegroundColor Red
        exit 1
    }
}

$tessData = "C:\Program Files\Tesseract-OCR\tessdata"
$localTessData = Join-Path $PSScriptRoot "data\tessdata"
$hinSys = Join-Path $tessData "hin.traineddata"
$hinLocal = Join-Path $localTessData "hin.traineddata"
$url = "https://github.com/tesseract-ocr/tessdata_fast/raw/main/hin.traineddata"

if (-not (Test-Path $hinSys) -and -not (Test-Path $hinLocal)) {
    Write-Host "Downloading Hindi traineddata (tessdata_fast)..." -ForegroundColor Yellow
    try {
        Invoke-WebRequest -Uri $url -OutFile $hinSys -ErrorAction Stop
        Write-Host "Downloaded hin.traineddata to $hinSys" -ForegroundColor Green
    } catch {
        Write-Host "No write access to Program Files; saving Hindi traineddata to $localTessData..." -ForegroundColor Yellow
        New-Item -ItemType Directory -Force -Path $localTessData | Out-Null
        if (Test-Path (Join-Path $tessData "eng.traineddata")) {
            Copy-Item (Join-Path $tessData "eng.traineddata") (Join-Path $localTessData "eng.traineddata") -Force
        }
        Invoke-WebRequest -Uri $url -OutFile $hinLocal -ErrorAction Stop
        Write-Host "Downloaded hin.traineddata to $hinLocal" -ForegroundColor Green
    }
} else {
    Write-Host "Hindi traineddata already installed." -ForegroundColor Green
}

Write-Host "Done! Restart Electoral Roll Finder to enable automatic Hindi OCR for scanned PDFs." -ForegroundColor Cyan
