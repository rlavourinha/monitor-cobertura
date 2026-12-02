# HORÁRIOS: valem os de agendar_sellside.ps1 (01/12/2026); este script cria a tarefa e chama aquele no fim.
# Agenda o coletor de research do Santander: dias úteis às 08:40, 12:10 e 18:35, antes das leituras
# (08:48, 12:33, 19:04). Usuário atual, sem admin. Sessão: python probe_gringas.py --login santander
#   powershell -ExecutionPolicy Bypass -File .\agendar_santander.ps1          # cria/atualiza
#   powershell -ExecutionPolicy Bypass -File .\agendar_santander.ps1 -Remover # remove
param([switch]$Remover)
$nome = "Monitor Santander relatorios"
$raiz = Split-Path -Parent $MyInvocation.MyCommand.Path
if ($Remover) { Unregister-ScheduledTask -TaskName $nome -Confirm:$false -ErrorAction SilentlyContinue; "removida"; exit }
$py = (& python -c "import sys; print(sys.executable)")   # caminho real (o alias da WindowsApps não serve ao Agendador)
$acao = New-ScheduledTaskAction -Execute $py -Argument "santander_relatorios.py" -WorkingDirectory $raiz
$dias = "Monday","Tuesday","Wednesday","Thursday","Friday"
$gatilhos = @(
  (New-ScheduledTaskTrigger -Weekly -DaysOfWeek $dias -At 08:40),
  (New-ScheduledTaskTrigger -Weekly -DaysOfWeek $dias -At 12:10),
  (New-ScheduledTaskTrigger -Weekly -DaysOfWeek $dias -At 18:35)
)
$cfg = New-ScheduledTaskSettingsSet -ExecutionTimeLimit (New-TimeSpan -Minutes 20) -MultipleInstances IgnoreNew -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
Register-ScheduledTask -TaskName $nome -Action $acao -Trigger $gatilhos -Settings $cfg -Force | Out-Null
"tarefa '$nome' registrada: dias úteis às 08:40, 12:10 e 18:35 ($py)"

& (Join-Path $raiz "agendar_sellside.ps1")   # aplica a grade única de horários
