# Horários de coleta do sell-side (Windows). FONTE ÚNICA desde 01/12/2026: os agendar_<casa>.ps1 criam a tarefa,
# mas os horários valem os daqui (rodar este depois de qualquer agendar_<casa>.ps1).
#
# Janelas pedidas em 01/12/2026: ~05h, ~08h30, ~10h, ~20h (+ meio-dia mantido nas gringas).
#   05:35-06:00  todo dia   logo DEPOIS do jornal (coleta 05:05 + leitura Opus 05:25, push ~05:31), sem disputar git/CPU
#   08:15-08:40  todo dia   antes da Leitura da manhã (08:48)
#   10:00-10:25  dias úteis
#   12:10-12:28  dias úteis gringas (como antes; BTG não tinha)
#   19:55-20:20  dias úteis antes da Leitura do dia (movida 19:04 -> 20:45)
# Casas escalonadas de 5 em 5 min (coletores não rodam juntos; cada um faz commit no btg-research).
# BBA e BBI são tarefas do Claude (Chrome), ajustadas à parte (sessao-itau-bba, coleta-bradesco-bbi).
#   powershell -ExecutionPolicy Bypass -File .\agendar_sellside.ps1
$todos = "Sunday","Monday","Tuesday","Wednesday","Thursday","Friday","Saturday"
$uteis = "Monday","Tuesday","Wednesday","Thursday","Friday"
$grade = [ordered]@{
  "Monitor BTG relatorios"       = @(@("05:35",$todos), @("08:15",$todos), @("10:00",$uteis),                     @("20:00",$uteis))
  "Monitor JPM relatorios"       = @(@("05:40",$todos), @("08:20",$todos), @("10:05",$uteis), @("12:15",$uteis), @("20:05",$uteis))
  "Monitor MS relatorios"        = @(@("05:45",$todos), @("08:25",$todos), @("10:10",$uteis), @("12:20",$uteis), @("20:10",$uteis))
  "Monitor GS relatorios"        = @(@("05:50",$todos), @("08:30",$todos), @("10:15",$uteis), @("12:25",$uteis), @("20:15",$uteis))
  "Monitor UBS relatorios"       = @(@("05:55",$todos), @("08:35",$todos), @("10:20",$uteis), @("12:28",$uteis), @("20:20",$uteis))
  "Monitor Santander relatorios" = @(@("06:00",$todos), @("08:40",$todos), @("10:25",$uteis), @("12:10",$uteis), @("19:55",$uteis))
  "Monitor leitura dia"          = @(,@("20:45",$uteis))      # vírgula: senão o PowerShell achata o par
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
