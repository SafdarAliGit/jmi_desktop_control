# Start the Control Board GUI (uses ..\jobmarketintel\.jmi_dev when next to a development checkout).
. "$PSScriptRoot\common.ps1"
$exe = Join-Path $Root ".venv\Scripts\jmi-control.exe"
if (-not (Test-Path $exe)) { "First start: running setup."; & "$PSScriptRoot\setup.ps1" }
$a = @()
$project = Join-Path (Split-Path -Parent $Root) "jobmarketintel"
if (-not $env:JMI_HOME -and (Test-Path "$project\backend\manage.py")) {
  $env:JMI_HOME = "$project\.jmi_dev"
  if (-not (Test-Path "$env:JMI_HOME\config\config.toml")) { $a += @("--project", $project) }
  "Using development project $project (data: $env:JMI_HOME)"
}
Step "Starting the Control Board"
& $exe @a @args; Check "Control Board"
