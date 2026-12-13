# The stand-in XPLM_64.dll for tests/t_plugin.py (never goes near X-Plane).
param([Parameter(Mandatory)][string]$Sdk, [Parameter(Mandatory)][string]$Work)
New-Item -ItemType Directory -Force $Work | Out-Null
$env:PATH += ";${env:ProgramFiles(x86)}\Microsoft Visual Studio\Installer"
$vs = & vswhere.exe -latest -products * -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath
$d = ("XPLM200","XPLM210","XPLM300","XPLM301","XPLM303","XPLM400","XPLM410" | ForEach-Object { "/D$_=1" }) -join " "
Set-Content -Encoding ascii "$Work\b.cmd" "@echo off`r`ncall `"$vs\VC\Auxiliary\Build\vcvars64.bat`" >nul`r`ncl /nologo /std:c++17 /O1 /EHsc /MT /D_CRT_SECURE_NO_WARNINGS /DIBM=1 /DLIN=0 /DAPL=0 $d /I`"$Sdk\CHeaders\XPLM`" `"$PSScriptRoot\fake_xplm.cpp`" /Fo`"$Work\\`" /LD /link /NOLOGO /OUT:`"$Work\XPLM_64.dll`" /IMPLIB:`"$Work\fake.lib`""
& cmd.exe /c "$Work\b.cmd"
exit $LASTEXITCODE
