# HORÁRIOS: valem os de agendar_sellside.ps1 (01/12/2026); este script cria a tarefa e chama aquele no fim.
# Agenda o coletor de relatórios do BTG: dias úteis às 07:40, 12:40 e 18:40 (usuário atual, sem admin).
#   powershell -ExecutionPolicy Bypass -File .\agendar_btg.ps1          # cria/atualiza
#   powershell -ExecutionPolicy Bypass -File .\agendar_btg.ps1 -Remover # remove
param([switch]$Remover)
$nome = "Monitor BTG relatorios"
$raiz = Split-Path -Parent $MyInvocation.MyCommand.Path
if ($Remover) { Unregister-ScheduledTask -TaskName $nome -Confirm:$false -ErrorAction SilentlyContinue; "removida"; exit }
$py = (& python -c "import sys; print(sys.executable)")   # caminho real (o alias da WindowsApps não serve ao Agendador)
# 12/12/2026: o portal passou a barrar o navegador sem janela (Access Denied). A coleta roda pelo Chrome logado do
# usuário (btg_rotina.py -> Claude no Chrome -> btg_chrome_rotina.js -> btg_receptor.py). Depende de: Chrome aberto no
# perfil Default, tarefa "Monitor BTG receptor", permissão do Chrome para www.btgpactual.com falar com 127.0.0.1 e a
# exceção "BTG report collection" em autoMode.allow do settings.json do usuário (gravada por ele).
$acao = New-ScheduledTaskAction -Execute $py -Argument "btg_rotina.py" -WorkingDirectory $raiz
$dias = "Monday","Tuesday","Wednesday","Thursday","Friday"
$gatilhos = @(
  (New-ScheduledTaskTrigger -Weekly -DaysOfWeek $dias -At 08:15),
  (New-ScheduledTaskTrigger -Weekly -DaysOfWeek $dias -At 09:45),
  (New-ScheduledTaskTrigger -Weekly -DaysOfWeek $dias -At 18:45)
)
$cfg = New-ScheduledTaskSettingsSet -ExecutionTimeLimit (New-TimeSpan -Minutes 20) -MultipleInstances IgnoreNew -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
Register-ScheduledTask -TaskName $nome -Action $acao -Trigger $gatilhos -Settings $cfg -Force | Out-Null
"tarefa '$nome' registrada: dias úteis às 07:40, 12:40 e 18:40 ($py)"

& (Join-Path $raiz "agendar_sellside.ps1")   # aplica a grade única de horários
