$ErrorActionPreference = "Stop"

# --- CONFIGURACIÓN ---
$ZipUrl     = "https://github.com/InsuarCorp/Spl3d/archive/refs/heads/main.zip"
$EntryPoint = "app.py"
$Port       = 8080
# ---------------------

$AppDir   = "$env:TEMP\spl3d-runtime"
$ZipPath  = "$env:TEMP\spl3d-main.zip"
$VenvDir  = "$env:LOCALAPPDATA\spl3d-venv"
$HashFile = "$VenvDir\req.hash"

Write-Host "Iniciando SPL3D (InsuarCorp)..." -ForegroundColor Cyan

# Función para refrescar variables de entorno tras instalar programas
function Refresh-EnvPath {
    $env:Path = [System.Environment]::GetEnvironmentVariable("Path", "Machine") + ";" +
                [System.Environment]::GetEnvironmentVariable("Path", "User")
}

# 1. Verificar o instalar Python automáticamente (Git ya no es necesario)
$PythonCmd = Get-Command python -ErrorAction SilentlyContinue
# Evitar el alias falso de Microsoft Store en Windows 10/11
if ($PythonCmd -and $PythonCmd.Source -like "*WindowsApps*") { $PythonCmd = $null }

if (-not $PythonCmd) {
    Write-Host "Python no está instalado. Instalando automáticamente con winget..." -ForegroundColor Yellow
    if (Get-Command winget -ErrorAction SilentlyContinue) {
        winget install -e --id Python.Python.3.12 --silent --accept-package-agreements --accept-source-agreements
        Refresh-EnvPath
        $PythonCmd = Get-Command python -ErrorAction SilentlyContinue
    }
    if (-not $PythonCmd) {
        Write-Warning "No se pudo instalar Python automáticamente. Descargalo desde https://www.python.org/downloads/ (marcando 'Add Python to PATH') y volvé a ejecutar."
        return
    }
}

# 2. Descargar y descomprimir siempre la última versión desde GitHub (sin requerir Git)
if (Test-Path $AppDir)  { Remove-Item -Recurse -Force $AppDir }
if (Test-Path $ZipPath) { Remove-Item -Force $ZipPath }

Write-Host "Descargando última versión desde GitHub..." -ForegroundColor DarkGray
Invoke-WebRequest -Uri $ZipUrl -OutFile $ZipPath
Expand-Archive -Path $ZipPath -DestinationPath $AppDir -Force
Remove-Item -Force $ZipPath

# GitHub descomprime dentro de una subcarpeta "Spl3d-main"
$CodeDir = Get-ChildItem -Path $AppDir -Directory | Select-Object -First 1 -ExpandProperty FullName
Set-Location $CodeDir

# 3. Crear entorno virtual permanente solo la primera vez
if (-not (Test-Path "$VenvDir\Scripts\python.exe")) {
    Write-Host "Preparando entorno Python por primera vez..." -ForegroundColor Yellow
    python -m venv $VenvDir
}

# 4. Instalar dependencias solo la 1.ª vez o si cambió requirements.txt
$ReqPath = Join-Path $CodeDir "requirements.txt"
if (Test-Path $ReqPath) {
    $CurrentHash = (Get-FileHash $ReqPath -Algorithm SHA256).Hash
    $SavedHash   = if (Test-Path $HashFile) { Get-Content $HashFile } else { "" }

    if ($CurrentHash -ne $SavedHash) {
        Write-Host "Instalando librerías necesarias (solo esta vez)..." -ForegroundColor Yellow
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
    Write-Host "Abriendo SPL3D en http://127.0.0.1:$Port (cerrá la ventana para salir y limpiar)..." -ForegroundColor Cyan
    Start-Process $BrowserExe -ArgumentList "--app=$Url --user-data-dir=$ProfileDir" -Wait
} else {
    Start-Process $Url
    Read-Host "Presioná ENTER aquí cuando termines para cerrar el servidor y limpiar"
}

# 6. Limpieza total al cerrar (conservando solo $VenvDir con las librerías)
Stop-Process -Id $Server.Id -Force -ErrorAction SilentlyContinue
Set-Location $env:TEMP
Remove-Item -Recurse -Force $AppDir -ErrorAction SilentlyContinue
Remove-Item -Recurse -Force $ProfileDir -ErrorAction SilentlyContinue
Write-Host "Sesión cerrada y archivos temporales eliminados." -ForegroundColor DarkGray
