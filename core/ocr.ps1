# Qingxin Translator - Windows OCR Script
# Uses Windows.Media.Ocr (built-in, zero dependencies)
# Usage:
#   powershell -NoProfile -ExecutionPolicy Bypass -File ocr.ps1 -ImagePath "xxx.png"
#   powershell -NoProfile -ExecutionPolicy Bypass -File ocr.ps1 -Server
# Output: __OCR_BASE64__:<base64(utf8 text)>  or  __OCR_ERROR__:<base64(msg)>  or  __OCR_EMPTY__
# Server mode: prints __OCR_READY__ once, then reads image paths line by line from stdin.

param(
    [string]$ImagePath,
    [switch]$Server
)

$ErrorActionPreference = "Stop"

try {
    $utf8 = New-Object System.Text.UTF8Encoding($false)
    [Console]::InputEncoding = $utf8
    [Console]::OutputEncoding = $utf8
} catch {}

Add-Type -AssemblyName System.Runtime.WindowsRuntime

[Windows.Media.Ocr.OcrEngine,Windows.Foundation,ContentType=WindowsRuntime] | Out-Null
[Windows.Globalization.Language,Windows.Globalization,ContentType=WindowsRuntime] | Out-Null
[Windows.Storage.StorageFile,Windows.Storage,ContentType=WindowsRuntime] | Out-Null
[Windows.Graphics.Imaging.BitmapDecoder,Windows.Foundation,ContentType=WindowsRuntime] | Out-Null
[Windows.Graphics.Imaging.SoftwareBitmap,Windows.Foundation,ContentType=WindowsRuntime] | Out-Null
[Windows.Storage.Streams.IRandomAccessStream,Windows.Foundation,ContentType=WindowsRuntime] | Out-Null

# Async-to-sync helper
$asTaskGeneric = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and
    $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'
})[0]

function Await {
    param($WinRtTask, $ResultType)
    $asTask = $asTaskGeneric.MakeGenericMethod($ResultType)
    $netTask = $asTask.Invoke($null, @($WinRtTask))
    $netTask.Wait(-1) | Out-Null
    return $netTask.Result
}

function Write-OcrError {
    param([string]$Message)
    $msgBytes = [System.Text.Encoding]::UTF8.GetBytes($Message)
    [Console]::Out.WriteLine("__OCR_ERROR__:" + [Convert]::ToBase64String($msgBytes))
    [Console]::Out.Flush()
}

function Write-OcrResult {
    param([string]$Text)
    if ($Text) {
        $bytes = [System.Text.Encoding]::UTF8.GetBytes($Text)
        [Console]::Out.WriteLine("__OCR_BASE64__:" + [Convert]::ToBase64String($bytes))
    } else {
        [Console]::Out.WriteLine("__OCR_EMPTY__")
    }
    [Console]::Out.Flush()
}

function Get-OcrEngines {
    $engines = @()
    $seenTags = @{}
    foreach ($tag in @("zh-CN", "zh-Hans", "en-US")) {
        try {
            $lang = New-Object Windows.Globalization.Language($tag)
            $eng = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage($lang)
            if ($eng) {
                $recognizedTag = $eng.RecognizerLanguage.LanguageTag
                if (-not $seenTags.ContainsKey($recognizedTag)) {
                    $seenTags[$recognizedTag] = $true
                    $engines += $eng
                }
            }
        } catch {}
    }
    $profileEngine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages()
    if ($profileEngine) {
        $recognizedTag = $profileEngine.RecognizerLanguage.LanguageTag
        if (-not $seenTags.ContainsKey($recognizedTag)) {
            $seenTags[$recognizedTag] = $true
            $engines += $profileEngine
        }
    }
    return ,$engines
}

$script:engines = Get-OcrEngines

function Invoke-OcrFile {
    param([string]$Path)
    $stream = $null
    $bitmap = $null
    try {
        $file = Await ([Windows.Storage.StorageFile]::GetFileFromPathAsync($Path)) ([Windows.Storage.StorageFile])
        if (-not $file) {
            throw "cannot open image file"
        }
        $stream = Await ($file.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream])
        $decoder = Await ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
        $bitmap = Await ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])

        $text = ""
        foreach ($engine in $script:engines) {
            try {
                $result = Await ($engine.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult])
                if ($result) {
                    $lines = @()
                    if ($result.Lines) {
                        foreach ($line in $result.Lines) {
                            if ($line.Text -and $line.Text.Trim()) {
                                $lines += $line.Text.Trim()
                            }
                        }
                    }
                    if ($lines.Count -gt 0) {
                        $text = ($lines -join "`n")
                        break
                    }
                    if ($result.Text) {
                        $text = $result.Text
                        break
                    }
                }
            } catch {}
        }
        return $text
    } finally {
        if ($bitmap) { try { $bitmap.Dispose() } catch {} }
        if ($stream) { try { $stream.Dispose() } catch {} }
    }
}

if ($Server) {
    if ($script:engines.Count -eq 0) {
        Write-OcrError "no OCR language pack available"
        exit 1
    }
    [Console]::Out.WriteLine("__OCR_READY__")
    [Console]::Out.Flush()
    while ($true) {
        $line = [Console]::In.ReadLine()
        if ($null -eq $line) { break }
        $line = $line.Trim()
        if ($line -eq "__EXIT__") { break }
        if (-not $line) { continue }
        try {
            $text = Invoke-OcrFile $line
            Write-OcrResult $text
        } catch {
            Write-OcrError $_.Exception.Message
        }
    }
    exit 0
}

if (-not $ImagePath) {
    Write-OcrError "image path is required"
    exit 1
}
if ($script:engines.Count -eq 0) {
    Write-OcrError "no OCR language pack available"
    exit 1
}
try {
    $text = Invoke-OcrFile $ImagePath
    Write-OcrResult $text
} catch {
    Write-OcrError $_.Exception.Message
    exit 1
}
