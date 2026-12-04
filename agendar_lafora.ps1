# Agenda o "Lá fora" (lafora.py): movimento fora do padrão nos mercados globais + porquê pelo Opus, Telegram sem som.
#   "Monitor la fora"   a cada 15 min, 06:00-19:00 (o script pula sábado e domingo)
# Usuário atual, sem admin. Só roda com o computador ligado. Depois de criar: ..\_rotinas\envelopar_tarefas.ps1 (log diário).
#   powershell -ExecutionPolicy Bypass -File .\agendar_lafora.ps1          # cria/atualiza
#   powershell -ExecutionPolicy Bypass -File .\agendar_lafora.ps1 -Remover # remove
param([switch]$Remover)
$nome = "Monitor la fora"
$raiz = Split-Path -Parent $MyInvocation.MyCommand.Path
if ($Remover) { Unregister-ScheduledTask -TaskName $nome -Confirm:$false -ErrorAction SilentlyContinue; "removida"; exit }
$py = (& python -c "import sys; print(sys.executable)")
$cfg = New-ScheduledTaskSettingsSet -ExecutionTimeLimit (New-TimeSpan -Minutes 14) -MultipleInstances IgnoreNew -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
$acao = New-ScheduledTaskAction -Execute $py -Argument "lafora.py" -WorkingDirectory $raiz
$gat = New-ScheduledTaskTrigger -Daily -At "06:00"
$rep = (New-ScheduledTaskTrigger -Once -At "06:00" -RepetitionInterval (New-TimeSpan -Minutes 15) -RepetitionDuration (New-TimeSpan -Hours 13)).Repetition
$gat.Repetition = $rep
Register-ScheduledTask -TaskName $nome -Action $acao -Trigger $gat -Settings $cfg -Force | Out-Null
"tarefa registrada: '$nome' (15 em 15 min, 06:00-19:00) ($py)"
