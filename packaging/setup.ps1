$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
$OutputEncoding = [Console]::OutputEncoding
$root = Split-Path -LiteralPath $PSScriptRoot
$base = Join-Path $root '.runtime'
$runtime = Join-Path $base 'cpython-3.12.16-20261215'
$python = Join-Path $runtime 'python.exe'
$url = 'https://github.com/astral-sh/python-build-standalone/releases/download/20261215/cpython-3.12.16%2B20261215-x86_64-pc-windows-msvc-install_only.tar.gz'
$digest = 'b5bd28026facbca690b9bd546d98e638a1fa9351298de0896f0d31073c4e7a81'
$archive = Join-Path $base 'cpython-3.12.16-20261215.tar.gz'
$stamp = Join-Path $runtime '.sha256'

function Test-FolioArchive {
    $sha = [Security.Cryptography.SHA256]::Create()
    try {
        $stream = [IO.File]::OpenRead($archive)
        try {
            $actual = [BitConverter]::ToString($sha.ComputeHash($stream)).Replace('-', '')
            return $actual -eq $digest
        } finally {
            $stream.Dispose()
        }
    } finally {
        $sha.Dispose()
    }
}

function Test-FolioRuntime {
    return ([IO.File]::Exists($python) -and
            [IO.FileInfo]::new($python).Length -eq 91648 -and
            [IO.File]::Exists("$runtime\python312.dll") -and
            [IO.FileInfo]::new("$runtime\python312.dll").Length -eq 6970880 -and
            [IO.File]::Exists($stamp) -and [IO.File]::ReadAllText($stamp).Trim() -eq $digest)
}

function Install-FolioRuntime {
    if (-not [Environment]::Is64BitOperatingSystem) {
        throw 'FolioLingo requires 64-bit Windows.'
    }
    $system = if ([Environment]::Is64BitProcess) { "$env:SystemRoot\System32" } else { "$env:SystemRoot\Sysnative" }
    $curl = Join-Path $system 'curl.exe'
    $tar = Join-Path $system 'tar.exe'
    if (-not (Test-Path -LiteralPath $curl) -or -not (Test-Path -LiteralPath $tar)) {
        throw 'The Windows curl and tar utilities are required. Update Windows 10 or 11.'
    }
    Write-Output 'FOLIO python 0'
    [IO.Directory]::CreateDirectory($base) | Out-Null
    if ((Get-Item -LiteralPath $base -Force).Attributes -band [IO.FileAttributes]::ReparsePoint) {
        throw 'The private runtime directory cannot be a link.'
    }
    $lock = [IO.File]::Open((Join-Path $base 'python.lock'), 'OpenOrCreate', 'ReadWrite', 'None')
    try {
        if (Test-FolioRuntime) { return }
        if ((Test-Path -LiteralPath $archive) -and -not (Test-FolioArchive)) {
            Remove-Item -LiteralPath $archive -Force
        }
        if (-not (Test-Path -LiteralPath $archive)) {
            $info = [Diagnostics.ProcessStartInfo]::new()
            $info.FileName = $curl
            $info.WorkingDirectory = $base
            $info.UseShellExecute = $false
            $info.CreateNoWindow = $true
            $info.Arguments = "-q --proto =https --proto-redir =https -fLsS --retry 3 --connect-timeout 30 --max-time 900 --output cpython-3.12.16-20261215.tar.gz $url"
            $download = [Diagnostics.Process]::Start($info)
            $last = 0
            while (-not $download.WaitForExit(300)) {
                if (Test-Path -LiteralPath $archive) {
                    $percent = [Math]::Min(95, [int](95 * (Get-Item -LiteralPath $archive).Length / 47572318))
                    if ($percent -gt $last) {
                        Write-Output "FOLIO python $percent"
                        $last = $percent
                    }
                }
            }
            if ($download.ExitCode -ne 0) { throw "Python download failed (curl $($download.ExitCode))." }
        }
        if (-not (Test-FolioArchive)) {
            Remove-Item -LiteralPath $archive -Force
            throw 'The Python archive failed SHA-256 verification. Retry setup.'
        }
        Write-Output 'FOLIO python 96'
        $stage = Join-Path $base ('extract-' + [Guid]::NewGuid().ToString('N'))
        [IO.Directory]::CreateDirectory($stage) | Out-Null
        & $tar -xzf $archive -C $stage
        if ($LASTEXITCODE -ne 0) { throw 'Failed to extract the verified Python archive.' }
        $fresh = Join-Path $stage 'python'
        if (-not (Test-Path -LiteralPath "$fresh\python.exe" -PathType Leaf)) {
            throw 'The Python archive contains no interpreter.'
        }
        Set-Content -LiteralPath (Join-Path $fresh '.sha256') -Value $digest -Encoding Ascii
        if (Test-Path -LiteralPath $runtime) {
            if ((Get-Item -LiteralPath $runtime -Force).Attributes -band [IO.FileAttributes]::ReparsePoint) {
                throw 'The private Python interpreter cannot be a link.'
            }
            Rename-Item -LiteralPath $runtime -NewName ('recovery-' + [Guid]::NewGuid().ToString('N'))
        }
        Move-Item -LiteralPath $fresh -Destination $runtime
        [IO.Directory]::Delete($stage)
        Remove-Item -LiteralPath $archive
        Write-Output 'FOLIO python 100'
    } finally {
        $lock.Dispose()
    }
}

try {
    foreach ($directory in @($base, $runtime)) {
        if ((Test-Path -LiteralPath $directory) -and
            ((Get-Item -LiteralPath $directory -Force).Attributes -band [IO.FileAttributes]::ReparsePoint)) {
            throw 'The private Python directory cannot be a link.'
        }
    }
    if (-not (Test-FolioRuntime)) {
        if ($args -contains '--check') { throw 'Private Python is missing. Start FolioLingo to complete setup.' }
        Install-FolioRuntime
    }
    & $python -I -X utf8 -u "$PSScriptRoot\bootstrap.py" @args
    exit $LASTEXITCODE
} catch {
    [Console]::Error.WriteLine($_.Exception.Message)
    exit 1
}
