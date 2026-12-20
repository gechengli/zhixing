param(
    [Parameter(Mandatory=$true)][string]$Dotnet,
    [Parameter(Mandatory=$true)][string]$Python,
    [string]$NuGetSource='https://api.nuget.org/v3/index.json'
)
$ErrorActionPreference='Stop'
$PSNativeCommandUseErrorActionPreference=$true
$root=Split-Path $PSScriptRoot
$out=Join-Path (Split-Path $root) 'native-build'
if(Test-Path -LiteralPath $out){throw "Choose a fresh source parent for the build. $out"}
New-Item -ItemType Directory $out | Out-Null
# Settings are scoped to this build process.
$env:DOTNET_CLI_HOME=$out
$env:DOTNET_NOLOGO='1'
$env:DOTNET_CLI_TELEMETRY_OPTOUT='1'
$env:DOTNET_SKIP_FIRST_TIME_EXPERIENCE='1'
$env:NUGET_PACKAGES=Join-Path $out 'packages'
$project=Join-Path $root 'desktop/Zhixing.csproj'
$publish=Join-Path $out 'publish'
& $Dotnet restore $project --source $NuGetSource -p:SelfContained=false -p:PublishSingleFile=false
& $Dotnet publish $project --no-restore -c Release -r win-x64 --self-contained false -p:PublishSingleFile=false -p:DebugType=none -p:DebugSymbols=false -o $publish
$notice=Join-Path $env:NUGET_PACKAGES 'microsoft.web.webview2/1.0.4402.50'
& $Python -I -B -X utf8 (Join-Path $PSScriptRoot 'native_package.py') $publish $notice
