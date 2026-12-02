# Convert the approved PNG into Windows icon resources without changing its design.
param(
    [string]$Source = (Join-Path $PSScriptRoot '..\pa_agent\gui\assets\pa-agent.png'),
    [string]$Output = (Join-Path $PSScriptRoot '..\pa_agent\gui\assets\pa-agent.ico')
)
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Drawing
$paSizes = @(16, 20, 24, 32, 40, 48, 64, 128, 256)
$paSourceImage = [Drawing.Bitmap]::FromFile([IO.Path]::GetFullPath($Source))
$paImages = [Collections.Generic.List[byte[]]]::new()
try {
    if ($paSourceImage.Width -ne $paSourceImage.Height) { throw 'The source icon must be square.' }
    foreach ($paSize in $paSizes) {
        $paBitmap = [Drawing.Bitmap]::new($paSize, $paSize, [Drawing.Imaging.PixelFormat]::Format32bppArgb)
        $paGraphics = [Drawing.Graphics]::FromImage($paBitmap)
        $paMemory = [IO.MemoryStream]::new()
        try {
            $paGraphics.CompositingMode = [Drawing.Drawing2D.CompositingMode]::SourceCopy
            $paGraphics.InterpolationMode = [Drawing.Drawing2D.InterpolationMode]::HighQualityBicubic
            $paGraphics.PixelOffsetMode = [Drawing.Drawing2D.PixelOffsetMode]::HighQuality
            $paGraphics.DrawImage($paSourceImage, [Drawing.Rectangle]::new(0, 0, $paSize, $paSize))
            $paBitmap.Save($paMemory, [Drawing.Imaging.ImageFormat]::Png)
            $paImages.Add($paMemory.ToArray())
        } finally {
            $paMemory.Dispose()
            $paGraphics.Dispose()
            $paBitmap.Dispose()
        }
    }
} finally {
    $paSourceImage.Dispose()
}
$paStream = [IO.File]::Create([IO.Path]::GetFullPath($Output))
$paWriter = [IO.BinaryWriter]::new($paStream)
try {
    $paWriter.Write([uint16]0)
    $paWriter.Write([uint16]1)
    $paWriter.Write([uint16]$paSizes.Count)
    $paOffset = 6 + 16 * $paSizes.Count
    for ($paIndex = 0; $paIndex -lt $paSizes.Count; $paIndex++) {
        $paDimension = if ($paSizes[$paIndex] -eq 256) { 0 } else { $paSizes[$paIndex] }
        $paWriter.Write([byte]$paDimension)
        $paWriter.Write([byte]$paDimension)
        $paWriter.Write([byte]0)
        $paWriter.Write([byte]0)
        $paWriter.Write([uint16]1)
        $paWriter.Write([uint16]32)
        $paWriter.Write([uint32]$paImages[$paIndex].Length)
        $paWriter.Write([uint32]$paOffset)
        $paOffset += $paImages[$paIndex].Length
    }
    foreach ($paImage in $paImages) { $paWriter.Write([byte[]]$paImage) }
} finally {
    $paWriter.Dispose()
}
Write-Output ("Created Windows ICO sizes: " + ($paSizes -join ', '))
