$ErrorActionPreference = "Stop"

# --- CONFIGURACIÓN ---
$ZipUrl     = "https://github.com/InsuarCorp/Spl3d/archive/refs/heads/main.zip"
$EntryPoint = "app.py"
$Port       = 8080
# ---------------------
Start-Process -FilePath $BrowserPath -ArgumentList "--app=$Url --user-data-dir=$ProfileDir --ignore-gpu-blocklist" -Wait
$AppDir   = "$env:TEMP\spl3d-runtime"
$ZipPath  = "$env:TEMP\spl3d-main.zip"
$VenvDir  = "$env:LOCALAPPDATA\spl3d-venv"
$HashFile = "$VenvDir\req.hash"

Write-Host "Iniciando SPL3D (InsuarCorp)..." -ForegroundColor Cyan

function Refresh-EnvPath {
    $env:Path = [System.Environment]::GetEnvironmentVariable("Path", "Machine") + ";" +
                [System.Environment]::GetEnvironmentVariable("Path", "User")
}

function Stop-Spl3dServer {
    # Detiene cualquier proceso Python que esté corriendo app.py o desde spl3d-venv
    Get-CimInstance Win32_Process -Filter "Name = 'python.exe'" -ErrorAction SilentlyContinue |
        Where-Object { $_.CommandLine -like "*spl3d*" -or $_.CommandLine -like "*$EntryPoint*" } |
        ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
    Start-Sleep -Milliseconds 400
}

# 1. Asegurar que no haya una instancia previa bloqueando archivos
Stop-Spl3dServer

# 2. Verificar o instalar Python automáticamente
$PythonCmd = Get-Command python -ErrorAction SilentlyContinue
if ($PythonCmd -and $PythonCmd.Source -like "*WindowsApps*") { $PythonCmd = $null }

if (-not $PythonCmd) {
    Write-Host "Python no está instalado. Instalando automáticamente con winget..." -ForegroundColor Yellow
    if (Get-Command winget -ErrorAction SilentlyContinue) {
        winget install -e --id Python.Python.3.12 --silent --accept-package-agreements --accept-source-agreements
        Refresh-EnvPath
        $PythonCmd = Get-Command python -ErrorAction SilentlyContinue
    }
    if (-not $PythonCmd) {
        Write-Warning "No se pudo instalar Python automáticamente. Descargalo desde https://www.python.org/downloads/ y volvé a ejecutar."
        return
    }
}

# 3. Descargar y descomprimir siempre la última versión desde GitHub
Set-Location $env:TEMP
if (Test-Path $AppDir)  { Remove-Item -Recurse -Force $AppDir }
if (Test-Path $ZipPath) { Remove-Item -Force $ZipPath }

Write-Host "Descargando última versión desde GitHub..." -ForegroundColor DarkGray
Invoke-WebRequest -Uri $ZipUrl -OutFile $ZipPath
Expand-Archive -Path $ZipPath -DestinationPath $AppDir -Force
Remove-Item -Force $ZipPath

$CodeDir = Get-ChildItem -Path $AppDir -Directory | Select-Object -First 1 -ExpandProperty FullName
Set-Location $CodeDir

# 4. Crear entorno virtual permanente solo la primera vez
if (-not (Test-Path "$VenvDir\Scripts\python.exe")) {
    Write-Host "Preparando entorno Python por primera vez..." -ForegroundColor Yellow
    python -m venv $VenvDir
}

# 5. Instalar dependencias solo la 1.ª vez o si cambió requirements.txt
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

# 6. Iniciar servidor
$Server = Start-Process -FilePath "$VenvDir\Scripts\python.exe" -ArgumentList $EntryPoint -WorkingDirectory $CodeDir -PassThru -WindowStyle Hidden
Start-Sleep -Seconds 2

# 7. Buscar Edge o Chrome en rutas estándar de Windows
$Url = "http://127.0.0.1:$Port"
$ProfileDir = "$env:TEMP\spl3d-browser-profile"
$CandidateBrowsers = @(
    "${env:ProgramFiles(x86)}\Microsoft\Edge\Application\msedge.exe",
    "$env:ProgramFiles\Microsoft\Edge\Application\msedge.exe",
    "$env:ProgramFiles\Google\Chrome\Application\chrome.exe",
    "${env:ProgramFiles(x86)}\Google\Chrome\Application\chrome.exe",
    "$env:LOCALAPPDATA\Google\Chrome\Application\chrome.exe"
)
$BrowserPath = $CandidateBrowsers | Where-Object { Test-Path $_ } | Select-Object -First 1

if ($BrowserPath) {
    Write-Host "Abriendo SPL3D en $Url (cerrá la ventana para salir y limpiar)..." -ForegroundColor Cyan
    Start-Process -FilePath $BrowserPath -ArgumentList "--app=$Url --user-data-dir=$ProfileDir" -Wait
} else {
    Start-Process $Url
    Read-Host "Presioná ENTER aquí cuando termines para cerrar el servidor y limpiar"
}

# 8. Detener servidor y eliminar todo excepto las librerías ($VenvDir)
Stop-Spl3dServer
Set-Location $env:TEMP
Remove-Item -Recurse -Force $AppDir -ErrorAction SilentlyContinue
Remove-Item -Recurse -Force $ProfileDir -ErrorAction SilentlyContinue
Write-Host "Sesión cerrada y archivos temporales eliminados." -ForegroundColor DarkGray
