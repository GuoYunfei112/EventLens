$ErrorActionPreference='Stop'
$workDir=Join-Path ([IO.Path]::GetTempPath()) ([Guid]::NewGuid().ToString())
New-Item -ItemType Directory -Path $workDir | Out-Null
Push-Location $PSScriptRoot
try {
    foreach ($step in 1..4) {
        & xelatex -jobname=study "-output-directory=$workDir" -interaction=nonstopmode -halt-on-error 项目报告.tex | Out-Null
        if ($LASTEXITCODE -ne 0) { throw "XeLaTeX失败，详见 $workDir/study.log" }
        if ($step -gt 1 -and -not (Select-String -LiteralPath (Join-Path $workDir 'study.log') -Pattern 'Label\(s\) may have changed|There were undefined references|Rerun to get cross-references right' -Quiet)) { break }
    }
    Copy-Item -LiteralPath (Join-Path $workDir 'study.pdf') -Destination '项目报告.pdf' -Force
    Write-Output "已编译；日志位于 $workDir"
} finally {Pop-Location}