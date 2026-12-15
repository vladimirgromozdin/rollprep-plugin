# Build the same interpreter as the macOS tests. Nothing here ships.
$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $true
$work = New-Item -ItemType Directory -Path (Join-Path $env:RUNNER_TEMP "rollprep-lua-$([guid]::NewGuid())")
Push-Location $work
try {
    curl.exe --fail --silent --show-error --retry 3 --max-time 60 https://www.lua.org/ftp/lua-5.1.5.tar.gz -o lua.tar.gz
    if ((Get-FileHash lua.tar.gz).Hash -ne '2640fc56a795f29d28ef15e13c34a47e223960b0240e8cb0a82d9b0738695333') {
        throw 'Lua 5.1.5 SHA-256 mismatch'
    }
    tar.exe -xzf lua.tar.gz
    $sources = (Get-ChildItem lua-5.1.5/src/*.c -Exclude luac.c,print.c).FullName
    gcc -O2 -std=gnu99 -o lua.exe $sources
    ./lua.exe -v
    $work.FullName | Out-File -Append -Encoding utf8 $env:GITHUB_PATH
} finally {
    Pop-Location
}
