param(
    [Parameter(Mandatory=$true)][string]$InputDocx,
    [Parameter(Mandatory=$true)][string]$OutputPdf
)
$ErrorActionPreference='Stop'
$oceanSource=(Resolve-Path -LiteralPath $InputDocx).Path
$oceanPdf=[IO.Path]::GetFullPath($OutputPdf)
[IO.Directory]::CreateDirectory([IO.Path]::GetDirectoryName($oceanPdf)) | Out-Null
$oceanWord=$null
$oceanDoc=$null
try {
    $oceanWord=New-Object -ComObject Word.Application
    $oceanWord.Visible=$false
    $oceanWord.DisplayAlerts=0
    $oceanWord.AutomationSecurity=3
    $oceanWord.Options.SaveNormalPrompt=$false
    $oceanDoc=$oceanWord.Documents.Open($oceanSource,$false,$true)
    $oceanDoc.Repaginate()
    $oceanDoc.ExportAsFixedFormat($oceanPdf,17)
    @{pdf=$oceanPdf;renderer='Microsoft Word native fixed-format export';pageCountSource='Read the exported PDF'} | ConvertTo-Json
} finally {
    $oceanSaveNone=0
    try {
        if ($null -ne $oceanDoc) { $oceanDoc.Close([ref]$oceanSaveNone);[Runtime.InteropServices.Marshal]::FinalReleaseComObject($oceanDoc) | Out-Null }
    } finally {
        if ($null -ne $oceanWord) { $oceanWord.Quit([ref]$oceanSaveNone);[Runtime.InteropServices.Marshal]::FinalReleaseComObject($oceanWord) | Out-Null }
    }
}
