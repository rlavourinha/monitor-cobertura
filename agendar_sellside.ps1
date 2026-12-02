# Horários de coleta do sell-side (Windows). FONTE ÚNICA desde 01/12/2026: os agendar_<casa>.ps1 criam a tarefa,
# mas os horários valem os daqui (rodar este depois de qualquer agendar_<casa>.ps1).
#
# Janelas pedidas em 01/12/2026: ~05h, ~08h30, ~10h (virou 09:20-09:45 + leitura 09:50), ~20h (+ meio-dia mantido nas gringas).
#   05:35-06:00  todo dia   logo DEPOIS do jornal (coleta 05:05 + leitura Opus 05:25, push ~05:31), sem disputar git/CPU
#   08:15-08:40  todo dia   antes da Leitura da manhã (08:48)
#   09:20-09:45  todo dia   antes da leitura pré-abertura (09:50); era 10:00-10:25 (mudado em 01/12/2026, mesma noite)
#   12:10-12:28  todo dia   gringas (como antes; BTG não tinha)
#   19:55-20:20  todo dia   antes da Leitura do dia (movida 19:04 -> 20:45)
# Tudo TODO DIA (pedido dele em 01/12/2026: nada só em dia útil). Leitura da madrugada 06:40 em agendar_leituras.ps1.
# Casas escalonadas de 5 em 5 min (coletores não rodam juntos; cada um faz commit no btg-research).
# BBA e BBI são tarefas do Claude (Chrome), ajustadas à parte (sessao-itau-bba, coleta-bradesco-bbi).
#   powershell -ExecutionPolicy Bypass -File .\agendar_sellside.ps1
$todos = "Sunday","Monday","Tuesday","Wednesday","Thursday","Friday","Saturday"
$uteis = "Monday","Tuesday","Wednesday","Thursday","Friday"
$grade = [ordered]@{
  "Monitor BTG relatorios"       = @(@("05:35",$todos), @("08:15",$todos), @("09:20",$todos),                     @("20:00",$todos))
  "Monitor JPM relatorios"       = @(@("05:40",$todos), @("08:20",$todos), @("09:25",$todos), @("12:15",$todos), @("20:05",$todos))
  "Monitor MS relatorios"        = @(@("05:45",$todos), @("08:25",$todos), @("09:30",$todos), @("12:20",$todos), @("20:10",$todos))
  "Monitor GS relatorios"        = @(@("05:50",$todos), @("08:30",$todos), @("09:35",$todos), @("12:25",$todos), @("20:15",$todos))
  "Monitor UBS relatorios"       = @(@("05:55",$todos), @("08:35",$todos), @("09:40",$todos), @("12:28",$todos), @("20:20",$todos))
  "Monitor Santander relatorios" = @(@("06:00",$todos), @("08:40",$todos), @("09:45",$todos), @("12:10",$todos), @("19:55",$todos))
  "Monitor leitura dia"          = @(,@("20:45",$todos))      # vírgula: senão o PowerShell achata o par
}
foreach ($nome in $grade.Keys) {
  $t = Get-ScheduledTask -TaskName $nome -ErrorAction SilentlyContinue
  if (-not $t) { "FALTA a tarefa '$nome' (rodar o agendar_<casa>.ps1 antes)"; continue }
  $gat = @($grade[$nome] | ForEach-Object { New-ScheduledTaskTrigger -Weekly -DaysOfWeek $_[1] -At $_[0] })
  $cfg = $t.Settings
  $cfg.WakeToRun = $true                       # 05:35 com o laptop dormindo: acorda (o jornal das 05:05 já acorda)
  Set-ScheduledTask -TaskName $nome -Trigger $gat -Settings $cfg | Out-Null
  "{0}: {1}" -f $nome, (($grade[$nome] | ForEach-Object { $_[0] + $(if ($_[1].Count -eq 7) { "*" } else { "" }) }) -join " ")
}
"(* = todo dia; sem * = dias úteis)"
