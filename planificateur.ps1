# Installe (ou supprime) le lancement automatique du robot dans le Planificateur de tâches Windows.
#   Installer : powershell -ExecutionPolicy Bypass -File .\planificateur.ps1
#   Supprimer : powershell -ExecutionPolicy Bypass -File .\planificateur.ps1 -Supprimer
#   Sans session (en administrateur) : powershell -ExecutionPolicy Bypass -File .\planificateur.ps1 -SansSession
#     le robot tourne aussi quand personne n'a ouvert de session Windows (après un redémarrage de Windows Update,
#     une coupure de courant), sans enregistrer ton mot de passe (ouverture de session « S4U »).
param([switch]$Supprimer, [switch]$SansSession)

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

# lancement raté : 3 nouvelles tentatives à 5 min d'intervalle, sans attendre le réveil suivant
$settings = New-ScheduledTaskSettingsSet -WakeToRun -StartWhenAvailable `
    -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -ExecutionTimeLimit (New-TimeSpan -Hours 2) -MultipleInstances IgnoreNew `
    -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 5)

$options = @{}
if ($SansSession) {
    $admin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole(
        [Security.Principal.WindowsBuiltInRole]::Administrator)
    if (-not $admin) {
        Write-Host "-SansSession demande une fenêtre PowerShell ouverte en administrateur." -ForegroundColor Red
        exit 1
    }
    $options.Principal = New-ScheduledTaskPrincipal -UserId "$env:USERDOMAIN\$env:USERNAME" -LogonType S4U -RunLevel Limited
}

Register-ScheduledTask -TaskName $nom -Action $action -Trigger $trigger -Settings $settings `
    -Description "Robot TradingAgents x EXAONE sur compte Alpaca Paper" -Force @options | Out-Null

Write-Host "Tâche « $nom » installée : passage toutes les 30 min, travail une fois par jour avant la clôture de New York." -ForegroundColor Green
if ($SansSession) {
    Write-Host "Le robot tourne même sans session ouverte. Le PC doit rester allumé." -ForegroundColor Cyan
} else {
    Write-Host "Le PC doit être allumé et ta session ouverte (-SansSession, en administrateur, lève cette condition)." -ForegroundColor Cyan
}
