# Agenda o vigia dos sites de RI (ri_eventos.py): evento novo na página de eventos de uma empresa da cobertura ->
# Telegram sem som + aba Agenda do celular.
#   "Monitor RI eventos"   de 2 em 2 horas, 07:00-21:00, todo dia
# Usuário atual, sem admin. Depois de criar: ..\_rotinas\envelopar_tarefas.ps1 (log diário).
#   powershell -ExecutionPolicy Bypass -File .\agendar_ri_eventos.ps1          # cria/atualiza
#   powershell -ExecutionPolicy Bypass -File .\agendar_ri_eventos.ps1 -Remover # remove
param([switch]$Remover)
$nome = "Monitor RI eventos"
$raiz = Split-Path -Parent $MyInvocation.MyCommand.Path
if ($Remover) { Unregister-ScheduledTask -TaskName $nome -Confirm:$false -ErrorAction SilentlyContinue; "removida"; exit }
$py = (& python -c "import sys; print(sys.executable)")
$cfg = New-ScheduledTaskSettingsSet -ExecutionTimeLimit (New-TimeSpan -Minutes 40) -MultipleInstances IgnoreNew -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
$acao = New-ScheduledTaskAction -Execute $py -Argument "ri_eventos.py" -WorkingDirectory $raiz
$gat = New-ScheduledTaskTrigger -Daily -At "07:00"
$gat.Repetition = (New-ScheduledTaskTrigger -Once -At "07:00" -RepetitionInterval (New-TimeSpan -Hours 2) -RepetitionDuration (New-TimeSpan -Hours 14)).Repetition
Register-ScheduledTask -TaskName $nome -Action $acao -Trigger $gat -Settings $cfg -Force | Out-Null
"tarefa registrada: '$nome' (2 em 2 h, 07:00-21:00) ($py)"
