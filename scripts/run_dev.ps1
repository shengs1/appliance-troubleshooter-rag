# scripts/run_dev.ps1
# ==============================================================================
# Windows Launcher cho He thong RAG Chatbot (FastAPI Backend + Chainlit UI)
# ==============================================================================

[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$env:PYTHONIOENCODING = "utf-8"

$apiHost = "127.0.0.1"
$chainlitHost = "127.0.0.1"

Write-Host "======================================================================" -ForegroundColor Cyan
Write-Host "  KHOI DONG HE THONG RAG CHATBOT DIEN TU GIA DUNG (VIETNAMESE)" -ForegroundColor Cyan
Write-Host "======================================================================" -ForegroundColor Cyan

# 1. Kiem tra uv va moi truong
Write-Host "`n[1/4] Kiem tra moi truong thuc thi..." -ForegroundColor Yellow
$uvInstalled = Get-Command "uv" -ErrorAction SilentlyContinue
if (-not $uvInstalled) {
    Write-Host "[LOI] Khong tim thay 'uv'. Vui long cai dat uv hoac kich hoat moi truong ao!" -ForegroundColor Red
    exit 1
}
Write-Host "  -> Da tim thay uv tai: $($uvInstalled.Source)" -ForegroundColor Green

# Load bien moi truong tu file .env neu ton tai
if (Test-Path .env) {
    Get-Content .env | ForEach-Object {
        $line = $_.Trim()
        if ($line -and -not $line.StartsWith("#") -and $line.Contains("=")) {
            $parts = $line.Split("=", 2)
            $varName = $parts[0].Trim()
            $varVal = $parts[1].Trim().Trim('"').Trim("'")
            if (-not [System.Environment]::GetEnvironmentVariable($varName, "Process")) {
                [System.Environment]::SetEnvironmentVariable($varName, $varVal, "Process")
            }
        }
    }
}

$apiPort = if ($env:API_PORT) { [int]$env:API_PORT } else { 8000 }
$chainlitPort = if ($env:CHAINLIT_PORT) { [int]$env:CHAINLIT_PORT } else { 8001 }
if ($apiPort -lt 1 -or $apiPort -gt 65535 -or $chainlitPort -lt 1 -or $chainlitPort -gt 65535 -or $apiPort -eq $chainlitPort) {
    Write-Error "API_PORT va CHAINLIT_PORT phai la hai cong khac nhau trong khoang 1-65535."
    exit 1
}

# 2. Kiem tra cong, giu nguyen cac tien trinh dang chay.
foreach ($port in @($apiPort, $chainlitPort)) {
    $listener = [System.Net.Sockets.TcpListener]::new([System.Net.IPAddress]::Loopback, $port)
    try {
        $listener.Start()
    } catch [System.Net.Sockets.SocketException] {
        Write-Error "Không thể mở cổng $port. Hãy kiểm tra dịch vụ đang dùng cổng."
        exit 1
    } finally {
        $listener.Stop()
    }
}

# 3. Kiem tra va khoi tao Database
Write-Host "`n[3/4] Khoi tao co so du lieu SQLite (neu chua ton tai)..." -ForegroundColor Yellow
& uv run --locked python -c "from rag_chatbot.database import init_db; init_db(); print('  -> SQLite Database da san sang.')"
if ($LASTEXITCODE -ne 0) {
    Write-Host "[LOI] Khoi tao co so du lieu that bai!" -ForegroundColor Red
    exit 1
}

# 4. Hien thi thong tin dich vu
$displayHost = "localhost"
Write-Host "`n[4/4] Cac dich vu va URL truy cap:" -ForegroundColor Yellow
Write-Host "  * Chainlit UI (Giao dien Chatbot duy nhat): http://$displayHost`:$chainlitPort" -ForegroundColor Cyan
Write-Host "  * Bang quan tri Admin chuyen dung:         http://$displayHost`:$chainlitPort/public/admin.html" -ForegroundColor Cyan
Write-Host "  * Trang Dang ky tai khoan moi:             http://$displayHost`:$chainlitPort/public/register.html" -ForegroundColor Cyan
Write-Host "  * Trang Quen mat khau:                     http://$displayHost`:$chainlitPort/public/forgot-password.html" -ForegroundColor Cyan
Write-Host "  * Trang Dat lai mat khau:                  http://$displayHost`:$chainlitPort/public/reset-password.html" -ForegroundColor Cyan
Write-Host "  * FastAPI Backend REST API / Swagger:       http://$displayHost`:$apiPort/docs" -ForegroundColor Cyan
Write-Host "  * Backend Health Check Endpoint:            http://$displayHost`:$apiPort/health" -ForegroundColor Cyan
Write-Host "`nNhan [Ctrl+C] de dung toan bo cac tien trinh." -ForegroundColor Gray
Write-Host "======================================================================" -ForegroundColor Cyan

# Khoi dong 2 tien trinh doc lap (Tat DEBUG flag cho Chainlit de khong spam websocket log)
$prevDebug = $env:DEBUG
$env:DEBUG = "false"
try {
    $fastApiProcess = Start-Process -FilePath "uv" -ArgumentList "run --locked uvicorn rag_chatbot.main:app --host $apiHost --port $apiPort" -PassThru -NoNewWindow
    $chainlitProcess = Start-Process -FilePath "uv" -ArgumentList "run --locked chainlit run src/rag_chatbot/chainlit_app.py --host $chainlitHost --port $chainlitPort -h" -PassThru -NoNewWindow
    $env:DEBUG = $prevDebug
    # Cho tien trinh hoat dong
    while ($true) {
        Start-Sleep -Seconds 2
        if ($fastApiProcess.HasExited) {
            Write-Host "[THONG BAO] FastAPI da dung (ExitCode: $($fastApiProcess.ExitCode))." -ForegroundColor Yellow
            break
        }
        if ($chainlitProcess.HasExited) {
            Write-Host "[THONG BAO] Chainlit da dung (ExitCode: $($chainlitProcess.ExitCode))." -ForegroundColor Yellow
            break
        }
    }
}
finally {
    $env:DEBUG = $prevDebug
    Write-Host "`nDang dung cac tien trinh nen..." -ForegroundColor Yellow
    if ($fastApiProcess -and -not $fastApiProcess.HasExited) {
        & taskkill /PID $fastApiProcess.Id /T /F 2>&1 | Out-Null
        Write-Host "  -> Da dung FastAPI (PID: $($fastApiProcess.Id))" -ForegroundColor Gray
    }
    if ($chainlitProcess -and -not $chainlitProcess.HasExited) {
        & taskkill /PID $chainlitProcess.Id /T /F 2>&1 | Out-Null
        Write-Host "  -> Da dung Chainlit (PID: $($chainlitProcess.Id))" -ForegroundColor Gray
    }
    Write-Host "He thong da tat hoan toan." -ForegroundColor Green
}
