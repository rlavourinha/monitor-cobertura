# Agenda as leituras automáticas (leitura_headless.py) como Tarefas do Windows, Claude Code CLI headless (Opus 5.5),
# usuário atual, sem admin.
#   powershell -ExecutionPolicy Bypass -File .\agendar_leituras.ps1           # cria/atualiza todas
#   powershell -ExecutionPolicy Bypass -File .\agendar_leituras.ps1 -Remover  # remove todas
# 30/11/2026: jornais da madrugada às 05:25, todo dia (a coleta ResumoJornais passou para 05:05: Valor, Globo e Estadão
# saem ~04-05h); manhã (complemento dos jornais + sell-side) também sábado e domingo.
# 01/12/2026: sell-side da madrugada 06:40 (depois da coleta 05:35-06:33); TUDO todo dia (pedido dele: nada só em dia útil);
# leitura do dia 19:04 -> 20:45 (coleta da noite 19:55-20:28).
param([switch]$Remover)

$raiz = Split-Path -Parent $MyInvocation.MyCommand.Path
$uteis = @("Monday","Tuesday","Wednesday","Thursday","Friday")
$todos = @("Sunday","Monday","Tuesday","Wednesday","Thursday","Friday","Saturday")

# nome, argumento do leitura_headless.py, horário, dias, tempo-limite (min)
$tarefas = @(
    @{ nome = "Monitor leitura jornais"; arg = "leitura_headless.py --jornais"; hora = "05:25"; dias = $todos; limite = 60 },
    @{ nome = "Monitor leitura madrugada"; arg = "leitura_headless.py --madrugada"; hora = "06:40"; dias = $todos; limite = 60 },
    @{ nome = "Monitor leitura manha";   arg = "leitura_headless.py --manha";   hora = "08:48"; dias = $todos; limite = 105 },
    @{ nome = "Monitor leitura pre-abertura"; arg = "leitura_headless.py --pre"; hora = "09:50"; dias = $todos; limite = 45 },
    @{ nome = "Monitor leitura tarde";   arg = "leitura_headless.py --tarde";   hora = "17:30"; dias = $todos; limite = 60 },
    @{ nome = "Monitor leitura dia";     arg = "leitura_headless.py --dia";     hora = "20:45"; dias = $todos; limite = 60 },
    @{ nome = "Monitor leitura extra";   arg = "leitura_headless.py --extra";   hora = "12:33"; dias = $todos; limite = 60 }
)

if ($Remover) {
    foreach ($t in $tarefas) {
        Unregister-ScheduledTask -TaskName $t.nome -Confirm:$false -ErrorAction SilentlyContinue
        "removida: $($t.nome)"
    }
    exit
}

$py = (& python -c "import sys; print(sys.executable)")
foreach ($t in $tarefas) {
    $acao = New-ScheduledTaskAction -Execute $py -Argument $t.arg -WorkingDirectory $raiz
    $gatilho = New-ScheduledTaskTrigger -Weekly -DaysOfWeek $t.dias -At $t.hora
    $cfg = New-ScheduledTaskSettingsSet -ExecutionTimeLimit (New-TimeSpan -Minutes $t.limite) -MultipleInstances IgnoreNew -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -WakeToRun
    Register-ScheduledTask -TaskName $t.nome -Action $acao -Trigger $gatilho -Settings $cfg -Force | Out-Null
    "tarefa '$($t.nome)' registrada: $($t.hora) ($($t.dias.Count) dias, $($t.arg))"
}
"pronto. O CLI precisa estar logado uma vez (rode 'claude' e autentique) para o modelo rodar."
