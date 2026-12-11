$ErrorActionPreference = "Stop"

# --- CONFIGURACIÓN ---
$RepoUrl    = "https://github.com/InsuarCorp/Spl3d.git"
$EntryPoint = "app.py"
$Port       = 8080
# ---------------------

$AppDir   = "$env:TEMP\spl3d-runtime"
$VenvDir  = "$env:LOCALAPPDATA\spl3d-venv"
$HashFile = "$VenvDir\req.hash"

Write-Host "Iniciando SPL3D (InsuarCorp)..." -ForegroundColor Cyan

# 1. Verificar Git y Python
if (-not (Get-Command git -ErrorAction SilentlyContinue)) {
    Write-Warning "No se encontró Git instalado. Instalalo con: winget install Git.Git"
    return
}
if (-not (Get-Command python -ErrorAction SilentlyContinue)) {
    Write-Warning "No se encontró Python instalado. Instalalo con: winget install Python.Python.3.12"
    return
}

# 2. Clonar siempre la última versión
if (Test-Path $AppDir) { Remove-Item -Recurse -Force $AppDir }
Write-Host "Descargando última versión desde GitHub..." -ForegroundColor DarkGray
git clone --depth 1 --quiet $RepoUrl $AppDir
Set-Location $AppDir

# 3. Crear entorno virtual permanente solo la primera vez
if (-not (Test-Path "$VenvDir\Scripts\python.exe")) {
    Write-Host "Preparando entorno por primera vez..." -ForegroundColor Yellow
    python -m venv $VenvDir
}

# 4. Instalar dependencias solo si cambió requirements.txt
$ReqPath = Join-Path $AppDir "requirements.txt"
if (Test-Path $ReqPath) {
    $CurrentHash = (Get-FileHash $ReqPath -Algorithm SHA256).Hash
    $SavedHash   = if (Test-Path $HashFile) { Get-Content $HashFile } else { "" }

    if ($CurrentHash -ne $SavedHash) {
        Write-Host "Instalando librerías necesarias..." -ForegroundColor Yellow
        & "$VenvDir\Scripts\python.exe" -m pip install --upgrade pip --quiet
        & "$VenvDir\Scripts\pip.exe" install -r $ReqPath --quiet
        Set-Content -Path $HashFile -Value $CurrentHash
    } else {
        Write-Host "Librerías al día. Omitiendo instalación." -ForegroundColor Green
    }
}

# 5. Iniciar servidor y abrir navegador limpio
$Server = Start-Process -FilePath "$VenvDir\Scripts\python.exe" -ArgumentList $EntryPoint -PassThru -WindowStyle Hidden
Start-Sleep -Seconds 2

$Url = "http://127.0.0.1:$Port"
$ProfileDir = "$env:TEMP\spl3d-browser-profile"
$BrowserExe = @("msedge.exe", "chrome.exe") | Where-Object { Get-Command $_ -ErrorAction SilentlyContinue } | Select-Object -First 1

if ($BrowserExe) {
    Write-Host "Abriendo SPL3D. Cerrá la ventana para finalizar y limpiar archivos..." -ForegroundColor Cyan
    Start-Process $BrowserExe -ArgumentList "--app=$Url --user-data-dir=$ProfileDir" -Wait
} else {
    Start-Process $Url
    Read-Host "Presioná ENTER aquí cuando termines para cerrar el servidor y limpiar"
}

# 6. Limpieza total al salir
Stop-Process -Id $Server.Id -Force -ErrorAction SilentlyContinue
Set-Location $env:TEMP
Remove-Item -Recurse -Force $AppDir -ErrorAction SilentlyContinue
Remove-Item -Recurse -Force $ProfileDir -ErrorAction SilentlyContinue
Write-Host "Sesión cerrada y archivos temporales eliminados." -ForegroundColor DarkGray
