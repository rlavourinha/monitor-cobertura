# Agenda o alerta de documentos da cobertura (fato relevante/comunicado CVM via RAD + filings SEC) por Telegram.
#   "Monitor documentos CVM SEC"       a cada 10 min, todos os dias (fato relevante sai de madrugada, à noite e no fim de semana)
#   "Monitor documentos CVM SEC IPE"   1x/dia 07:05, rodada completa com o índice IPE do dados abertos (pega o que o RAD não listou)
# Usuário atual, sem admin. Só roda com o computador ligado.
#   powershell -ExecutionPolicy Bypass -File .\agendar_documentos.ps1          # cria/atualiza
#   powershell -ExecutionPolicy Bypass -File .\agendar_documentos.ps1 -Remover # remove
param([switch]$Remover)
$rapida = "Monitor documentos CVM SEC"
$completa = "Monitor documentos CVM SEC IPE"
$raiz = Split-Path -Parent $MyInvocation.MyCommand.Path
if ($Remover) {
    foreach ($n in $rapida, $completa) { Unregister-ScheduledTask -TaskName $n -Confirm:$false -ErrorAction SilentlyContinue }
    "removidas"; exit
}
$py = (& python -c "import sys; print(sys.executable)")
$cfg = New-ScheduledTaskSettingsSet -ExecutionTimeLimit (New-TimeSpan -Minutes 8) -MultipleInstances IgnoreNew -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries

$acao = New-ScheduledTaskAction -Execute $py -Argument "documentos_alerta.py" -WorkingDirectory $raiz
$gat = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(2) -RepetitionInterval (New-TimeSpan -Minutes 10) -RepetitionDuration (New-TimeSpan -Days 3650)
Register-ScheduledTask -TaskName $rapida -Action $acao -Trigger $gat -Settings $cfg -Force | Out-Null

$acao2 = New-ScheduledTaskAction -Execute $py -Argument "documentos_alerta.py --ipe" -WorkingDirectory $raiz
$gat2 = New-ScheduledTaskTrigger -Daily -At "07:05"
Register-ScheduledTask -TaskName $completa -Action $acao2 -Trigger $gat2 -Settings $cfg -Force | Out-Null
"tarefas registradas: '$rapida' (10 em 10 min) e '$completa' (07:05) ($py)"
