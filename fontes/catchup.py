"""Catch-up do sell-side por corretora (08/12/2026, pedido dele: "Assim que houver um erro identificado, a gente roda uma
versão extra com a corretora em questão. Pode postar no mobile screening como um catch-up e falar de qual corretora era.").

Quando a coleta de uma casa falha e depois volta, o que ela trouxe sai na hora numa edição própria ("Catch-up · <casa>"),
só com os relatórios dessa casa que nenhuma leitura leu ainda. A janela da leitura regular NÃO anda; os ids lidos no
catch-up vão para btg-research/leituras/catchup_lidos.json e a leitura regular seguinte pula esses ids.

Gatilhos (nenhum precisa de sessão Claude):
- Tarefas do Agendador ("Monitor <casa> relatorios"): o envelope _rotinas/rodar.py vê que a execução anterior falhou
  (código != 0 ou morta sem "=== fim") e esta saiu com 0 -> `python -m fontes.catchup recuperou "<tarefa>"`.
- BBA e BBI (rotinas do Chrome): `python -m fontes.quedas volta bba|bradesco` com queda aberta marca a casa como pendente;
  o `--registrar` do coletor (depois de gravar o índice) dispara o catch-up. Sem relatório novo o registrar não roda e
  a marca vence sozinha (a próxima leitura regular pega o que houver).

Na mão:  python -m fontes.catchup disparar "UBS"      (nomes = campo fonte do material: BTG, Itaú BBA, Bradesco BBI,
                                                        JPMorgan, Goldman Sachs, Morgan Stanley, UBS, Santander)
"""
from __future__ import annotations

import json
import subprocess
import sys
from datetime import datetime, timedelta

import config

TAREFA_CASA = {
    "Monitor BTG relatorios": "BTG",
    "Monitor JPM relatorios": "JPMorgan",
    "Monitor GS relatorios": "Goldman Sachs",
    "Monitor MS relatorios": "Morgan Stanley",
    "Monitor UBS relatorios": "UBS",
    "Monitor Santander relatorios": "Santander",
    "Monitor BofA relatorios": "BofA",                # 16/12/2026: faltava; a volta de 14-16/12 não gerou catch-up
}
QUEDA_CASA = {"bba": "Itaú BBA", "bradesco": "Bradesco BBI"}     # chave em quedas_sessao.json -> fonte no material
PEND = config.DATA / "catchup_pendente.json"
RODAR = config.RAIZ.parent / "_rotinas" / "rodar.py"
VALIDADE_H = 12


def disparar(casa: str) -> None:
    """Sobe a leitura de catch-up em processo próprio (não segura o coletor), com log no envelope das rotinas."""
    flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW
    cmd = [sys.executable, str(RODAR), "Monitor leitura catch-up", "leitura_headless.py", "--catchup", casa]
    subprocess.Popen(cmd, cwd=str(config.RAIZ), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, creationflags=flags, close_fds=True)
    print(f"catch-up {casa}: disparado")


def _pend() -> dict:
    try:
        return json.loads(PEND.read_text(encoding="utf-8")) if PEND.exists() else {}
    except (OSError, ValueError):
        return {}


def marca(chave_queda: str) -> None:
    casa = QUEDA_CASA.get(chave_queda)
    if not casa:
        return
    P = _pend()
    P[casa] = datetime.now().strftime("%Y-%m-%d %H:%M")
    PEND.write_text(json.dumps(P, ensure_ascii=False, indent=1), encoding="utf-8")


def se_pendente(casa: str) -> bool:
    """Chamado pelo --registrar do BBA/BBI depois de gravar o índice: dispara se a casa voltou de uma queda há pouco."""
    P = _pend()
    quando = P.pop(casa, None)
    if quando is None:
        return False
    PEND.write_text(json.dumps(P, ensure_ascii=False, indent=1), encoding="utf-8")
    if quando < (datetime.now() - timedelta(hours=VALIDADE_H)).strftime("%Y-%m-%d %H:%M"):
        return False
    disparar(casa)
    return True


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    a = sys.argv[1:]
    if a[:1] == ["recuperou"] and len(a) >= 2:
        casa = TAREFA_CASA.get(a[1])
        if casa:
            disparar(casa)
        else:
            print(f"tarefa sem casa mapeada: {a[1]}")
    elif a[:1] == ["disparar"] and len(a) >= 2:
        disparar(a[1])
    else:
        print(__doc__)
