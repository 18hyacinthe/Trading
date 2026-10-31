# Installe (ou supprime) le lancement automatique du robot dans le Planificateur de tâches Windows.
#   Installer : powershell -ExecutionPolicy Bypass -File .\planificateur.ps1
#   Supprimer : powershell -ExecutionPolicy Bypass -File .\planificateur.ps1 -Supprimer
param([switch]$Supprimer)

$nom = "Robot Trading EXAONE"
$racine = $PSScriptRoot

if ($Supprimer) {
    Unregister-ScheduledTask -TaskName $nom -Confirm:$false -ErrorAction SilentlyContinue
    Write-Host "Tâche « $nom » supprimée." -ForegroundColor Yellow
    return
}

New-Item -ItemType Directory -Force (Join-Path $racine "resultats\logs") | Out-Null
$action = New-ScheduledTaskAction -Execute (Join-Path $racine "lancer_robot.bat") -WorkingDirectory $racine

# Tous les jours, toutes les 30 minutes : le robot ne travaille que dans sa fenêtre.
$trigger = New-ScheduledTaskTrigger -Daily -At "00:00"
$trigger.Repetition = (New-ScheduledTaskTrigger -Once -At "00:00" `
    -RepetitionInterval (New-TimeSpan -Minutes 30) -RepetitionDuration (New-TimeSpan -Hours 23 -Minutes 59)).Repetition

$settings = New-ScheduledTaskSettingsSet -WakeToRun -StartWhenAvailable `
    -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -ExecutionTimeLimit (New-TimeSpan -Hours 2) -MultipleInstances IgnoreNew

Register-ScheduledTask -TaskName $nom -Action $action -Trigger $trigger -Settings $settings `
    -Description "Robot TradingAgents x EXAONE sur compte Alpaca Paper" -Force | Out-Null

Write-Host "Tâche « $nom » installée : passage toutes les 30 min, travail une fois par jour avant la clôture de New York." -ForegroundColor Green
Write-Host "Le PC doit être allumé (ou en veille) et ta session ouverte." -ForegroundColor Cyan
