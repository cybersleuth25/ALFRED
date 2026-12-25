@echo off
:: Builds JARVIS.exe with the C# compiler that comes with Windows. Only needed once, or after
:: changing launcher\JarvisLauncher.cs or the icon: his own code is not inside it.
cd /d "%~dp0"
"%WINDIR%\Microsoft.NET\Framework64\v4.0.30319\csc.exe" /nologo /target:winexe /platform:anycpu /optimize+ /win32icon:assets\jarvis.ico /reference:System.Windows.Forms.dll /out:JARVIS.exe launcher\JarvisLauncher.cs
if errorlevel 1 exit /b 1
if "%1"=="--install" "%~dp0JARVIS.exe" --install
echo Built JARVIS.exe
