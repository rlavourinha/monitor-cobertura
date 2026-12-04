# Agenda a "Agenda" (agenda.py): calendário macro (BCB, IBGE, Fed, BLS, BEA) + micro (datas da cobertura nos documentos
# da CVM/SEC lidos pelo Opus, Yahoo como estimativa) -> data/agenda.json -> aba Agenda do celular (publica pelo
# documentos_alerta.py, 10 em 10 min).
#   "Monitor agenda"   06:10, 12:10 e 18:10, todo dia (documento novo de evento aparece a qualquer hora)
# Usuário atual, sem admin. Depois de criar: ..\_rotinas\envelopar_tarefas.ps1 (log diário).
#   powershell -ExecutionPolicy Bypass -File .\agendar_agenda.ps1          # cria/atualiza
#   powershell -ExecutionPolicy Bypass -File .\agendar_agenda.ps1 -Remover # remove
param([switch]$Remover)
$nome = "Monitor agenda"
$raiz = Split-Path -Parent $MyInvocation.MyCommand.Path
if ($Remover) { Unregister-ScheduledTask -TaskName $nome -Confirm:$false -ErrorAction SilentlyContinue; "removida"; exit }
$py = (& python -c "import sys; print(sys.executable)")
$cfg = New-ScheduledTaskSettingsSet -ExecutionTimeLimit (New-TimeSpan -Minutes 30) -MultipleInstances IgnoreNew -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
$acao = New-ScheduledTaskAction -Execute $py -Argument "agenda.py" -WorkingDirectory $raiz
$gats = @("06:10", "12:10", "18:10") | ForEach-Object { New-ScheduledTaskTrigger -Daily -At $_ }
Register-ScheduledTask -TaskName $nome -Action $acao -Trigger $gats -Settings $cfg -Force | Out-Null
"tarefa registrada: '$nome' (06:10, 12:10, 18:10) ($py)"
