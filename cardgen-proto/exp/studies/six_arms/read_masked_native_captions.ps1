param(
    [Parameter(Mandatory)] [string]$CropDirectory,
    [Parameter(Mandatory)] [string]$PrivateOutput
)

$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$null = [Windows.Storage.StorageFile,Windows.Storage,ContentType=WindowsRuntime]
$null = [Windows.Storage.Streams.IRandomAccessStreamWithContentType,Windows.Storage.Streams,ContentType=WindowsRuntime]
$null = [Windows.Graphics.Imaging.BitmapDecoder,Windows.Graphics.Imaging,ContentType=WindowsRuntime]
$null = [Windows.Graphics.Imaging.SoftwareBitmap,Windows.Graphics.Imaging,ContentType=WindowsRuntime]
$null = [Windows.Media.Ocr.OcrEngine,Windows.Foundation,ContentType=WindowsRuntime]
$null = [Windows.Media.Ocr.OcrResult,Windows.Foundation,ContentType=WindowsRuntime]

$asTask = [System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq 'AsTask' -and $_.IsGenericMethod -and $_.GetGenericArguments().Count -eq 1 -and
    $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'
}
function Wait-WinRTResult($Operation, [Type]$ResultType) {
    $job = $asTask.MakeGenericMethod($ResultType).Invoke($null, @($Operation))
    if (-not $job.Wait(30000)) { throw 'WinRT result timeout' }
    $job.Result
}

$language = [Windows.Media.Ocr.OcrEngine]::AvailableRecognizerLanguages | Where-Object LanguageTag -eq 'zh-Hans-CN'
if (-not $language) { throw 'Offline recognizer unavailable' }
$engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage($language)
if (-not $engine) { throw 'Cannot start offline recognizer' }
$files = @(Get-ChildItem -LiteralPath $CropDirectory -File -Filter '*.png' | Sort-Object -Property Name)
if (-not $files.Count -or @($files | Where-Object { $_.BaseName -cnotmatch '^[0-9a-f]{16}$' }).Count) {
    throw 'Expected only anonymous PNG crop names'
}
$rows = foreach ($png in $files) {
    $hash = (Get-FileHash -Algorithm SHA256 -LiteralPath $png.FullName).Hash.ToLowerInvariant()
    $file = Wait-WinRTResult ([Windows.Storage.StorageFile]::GetFileFromPathAsync($png.FullName)) ([Windows.Storage.StorageFile])
    $stream = Wait-WinRTResult ($file.OpenReadAsync()) ([Windows.Storage.Streams.IRandomAccessStreamWithContentType])
    try {
        $decoder = Wait-WinRTResult ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
        $bitmap = Wait-WinRTResult ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
        try {
            $text = Wait-WinRTResult ($engine.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult])
            if ((Get-FileHash -Algorithm SHA256 -LiteralPath $png.FullName).Hash.ToLowerInvariant() -cne $hash) {
                throw 'Masked crop changed during OCR'
            }
            [ordered]@{
                id = $png.BaseName
                png_sha256 = $hash
                size = @($bitmap.PixelWidth, $bitmap.PixelHeight)
                lines = @($text.Lines | ForEach-Object { $_.Text })
            }
        } finally { $bitmap.Dispose() }
    } finally { $stream.Dispose() }
}
$receipt = [ordered]@{
    os = [Environment]::OSVersion.Version.ToString()
    language = $engine.RecognizerLanguage.LanguageTag
    rows = @($rows)
}
$bytes = [Text.UTF8Encoding]::new($false).GetBytes((ConvertTo-Json -Depth 6 -InputObject $receipt))
$dest = [IO.File]::Open([IO.Path]::GetFullPath($PrivateOutput), [IO.FileMode]::CreateNew, [IO.FileAccess]::Write)
try { $dest.Write($bytes, 0, $bytes.Length) } finally { $dest.Dispose() }
Write-Output ("Offline OCR recorded " + $rows.Count + " masked crops")
