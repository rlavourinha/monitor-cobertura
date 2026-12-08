"""Quedas de sessão dos portais de research, num lugar só (01/12/2026, pedido dele: "preciso que tenha aviso de quedas,
ideal é cedo, antes que eu saia de casa").

- O coletor que encontra a sessão vencida chama `registra(casa, rotulo, comando)` e manda o aviso com
  telegram.enviar(..., urgente=True): toca entre 06:30 e 22:00 (telegram.HORA_SOM); de madrugada vai sem som.
- Quando a casa volta a coletar, `resolve(casa)` apaga a queda (gringas.Portal faz isso sozinho ao sair sem erro).
- A saúde das rotinas (06:35 e de hora em hora) lista as quedas abertas e repete COM SOM a que chegou de madrugada
  sem som. Assim a queda da rodada das 05:35 toca às 06:35, antes de ele sair de casa.

Arquivo: data/quedas_sessao.json  {casa: {rotulo, comando, desde, ultimo, som}}
"""
from __future__ import annotations

import json
from datetime import datetime

import config

ARQ = config.DATA / "quedas_sessao.json"


def abertas() -> dict:
    try:
        return json.loads(ARQ.read_text(encoding="utf-8")) if ARQ.exists() else {}
    except (OSError, ValueError):
        return {}


def _grava(E: dict) -> None:
    ARQ.parent.mkdir(parents=True, exist_ok=True)
    ARQ.write_text(json.dumps(E, ensure_ascii=False, indent=1), encoding="utf-8")


def registra(casa: str, rotulo: str, comando: str = "") -> None:
    """Sessão vencida agora. `som` = o aviso do coletor tocou (dentro da HORA_SOM); se não tocou, a saúde repete com som."""
    from fontes import telegram
    agora = datetime.now().strftime("%Y-%m-%d %H:%M")
    E = abertas()
    q = E.get(casa) or {"desde": agora, "som": False}
    q.update(rotulo=rotulo, comando=comando, ultimo=agora, som=q.get("som") or telegram.pode_tocar())
    E[casa] = q
    _grava(E)


def cai(casa: str, rotulo: str, aviso: str, comando: str = "") -> bool:
    """Registra a queda e manda o aviso urgente (para as rotinas do Chrome, que não têm aviso_sessao próprio)."""
    from fontes import telegram
    registra(casa, rotulo, comando or aviso)
    return telegram.enviar(f"<b>{rotulo}</b> · {aviso}", urgente=True)


def resolve(casa: str, desde: str | None = None) -> None:
    """Casa voltou. `desde` (YYYY-MM-DD HH:MM): só apaga se a queda não foi registrada depois disso (na mesma execução)."""
    E = abertas()
    q = E.get(casa)
    if q and (desde is None or q.get("ultimo", "") < desde):
        E.pop(casa)
        _grava(E)


if __name__ == "__main__":
    # rotinas do Chrome (BBA, BBI):
    #   python -m fontes.quedas cai bradesco "Bradesco BBI" "acesso do portal expirou: refazer a verificação por e-mail"
    #   python -m fontes.quedas volta bradesco
    #   python -m fontes.quedas            (lista as abertas)
    import sys
    sys.stdout.reconfigure(encoding="utf-8")
    a = sys.argv[1:]
    if a[:1] == ["cai"] and len(a) >= 4:
        print("aviso enviado" if cai(a[1], a[2], a[3]) else "telegram falhou (queda registrada)")
    elif a[:1] == ["volta"] and len(a) >= 2:
        if a[1] in abertas():                  # 08/12/2026: voltou de queda -> o --registrar do coletor dispara o catch-up
            from fontes import catchup
            catchup.marca(a[1])
        resolve(a[1])
        print(f"{a[1]}: ok")
    else:
        print(json.dumps(abertas(), ensure_ascii=False, indent=1))
