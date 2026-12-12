"""Portais de research das casas GLOBAIS (JPMorgan, Morgan Stanley, Goldman, BofA) via Playwright
com perfil persistente — mesmo modelo do BTG (fontes/btg.py).

A pergunta que este módulo responde ANTES de escrever cada coletor: a casa deixa logar uma vez e depois
rodar HEADLESS (automatável, modelo BTG), ou o anti-bot bloqueia o navegador automatizado mesmo com cookie
válido (modelo BBA/Akamai, aí precisa do Chrome real)?

    python probe_gringas.py --login jpm        # 1x, no laptop: abre janela, você loga (2FA), sessão salva
    python probe_gringas.py --check jpm        # headless: diz se a sessão sobrevive e o portal serve o bot

Perfis em .playwright/gringas-<casa> (fora do git). URLs são o palpite inicial; confirme/corrija no login.
"""
from __future__ import annotations

import re
from pathlib import Path

import config

# casa -> (rótulo, url inicial, regex de "ainda na tela de login" na URL final)
PORTAIS: dict[str, tuple[str, str, str]] = {
    "jpm":     ("JPMorgan",       "https://markets.jpmorgan.com",  r"logon|login|sso|auth|idp"),
    "ms":      ("Morgan Stanley", "https://matrix.ms.com",         r"login|logon|sso|auth|pingfederate"),
    "goldman": ("Goldman Sachs",  "https://research.gs.com",       r"login|signin|sso|auth|okta"),
    "ubs":     ("UBS",            "https://neo.ubs.com",           r"login|logon|sso|auth|sign-?in"),   # UBS Neo (inclui UBS BB)
    "santander": ("Santander",    "https://santandercibinsights.com", r"login|logon|sso|auth|sign-?in"),   # Santander Insights (BlueMatrix); barra headless -> Portal(headless="fora")
    "bofa":    ("BofA",           "https://markets.ml.com/v2/login_page", r"login|logon|sso|auth|sign-?in"),   # Mercury (rsch.baml.com redireciona p/ cá)
}


def brt(valor) -> tuple[str, str]:
    """(data 'AAAA-MM-DD', hora 'HH:MM') da publicação no horário de Brasília (UTC-3; sem horário de verão desde 2019).
    Aceita época em ms (Goldman), datetime ou texto ISO (com Z/+00:00 ou sem fuso = UTC, como mandam MS, UBS e Santander).
    12/12/2026: cada coletor guardava só a data, e em UTC (relatório das 21h30 saía com a data do dia seguinte); a hora
    de publicação que o portal informa era jogada fora. Valor ilegível devolve ('', '')."""
    from datetime import datetime, timedelta, timezone
    try:
        if isinstance(valor, (int, float)):
            dt = datetime.fromtimestamp(valor / 1000, tz=timezone.utc)
        elif isinstance(valor, datetime):
            dt = valor if valor.tzinfo else valor.replace(tzinfo=timezone.utc)
        else:
            s = str(valor or "").strip().replace("Z", "+00:00")
            if not s:
                return "", ""
            dt = datetime.fromisoformat(s)
            if not dt.tzinfo:
                dt = dt.replace(tzinfo=timezone.utc)
        loc = dt.astimezone(timezone(timedelta(hours=-3)))
        return loc.strftime("%Y-%m-%d"), loc.strftime("%H:%M")
    except (ValueError, OSError, OverflowError):
        return "", ""


def _ultima_ok(casa: str) -> Path:
    return config.RAIZ / ".playwright" / f"gringas-{casa}-ultima_ok.txt"


def janela(casa: str, dias: int) -> int:
    """Janela de coleta em dias: a pedida, ampliada quando a última coleta boa foi há mais tempo (teto de 30). 12/12/2026:
    todos os coletores olhavam só 3 dias; uma casa fora do ar por mais que isso perdia relatórios sem aviso."""
    from datetime import datetime
    try:
        ult = datetime.strptime(_ultima_ok(casa).read_text(encoding="utf-8").strip(), "%Y-%m-%d %H:%M")
    except (OSError, ValueError):
        return dias
    return min(30, max(dias, (datetime.now() - ult).days + 2))


def marca_ok(casa: str) -> None:
    """Chamado pelo coletor depois de uma coleta que terminou sem erro (não pelo login nem pelo mantém-sessão)."""
    from datetime import datetime
    try:
        _ultima_ok(casa).write_text(datetime.now().strftime("%Y-%m-%d %H:%M"), encoding="utf-8")
    except OSError:
        pass


def perfil(casa: str) -> Path:
    return config.RAIZ / ".playwright" / f"gringas-{casa}"


def estado_sessao(casa: str) -> Path:
    """Cookies (inclusive os de sessão) gravados durante o login: reinjetados ao abrir o Portal. Fora do git (.playwright/)."""
    return config.RAIZ / ".playwright" / f"gringas-{casa}-sessao.json"


class Portal:
    """Contexto Playwright persistente apontado para o portal de uma casa. `with Portal('jpm') as p:`."""

    def __init__(self, casa: str, headless: bool = True):
        if casa not in PORTAIS:
            raise SystemExit(f"casa '{casa}' desconhecida; use: {', '.join(PORTAIS)}")
        self.casa = casa
        self._t0 = __import__("datetime").datetime.now().strftime("%Y-%m-%d %H:%M")   # p/ quedas.resolve (01/12/2026)
        self.rotulo, self.url, self._rx_login = PORTAIS[casa]
        self.headless = headless

    def __enter__(self):
        from playwright.sync_api import sync_playwright
        self._pw = sync_playwright().start()
        p = perfil(self.casa)
        p.mkdir(parents=True, exist_ok=True)
        # headless="fora": Chrome com janela, mas fora da tela (portais que derrubam o headless, ex.: Goldman/Marquee
        # responde ERR_HTTP2_PROTOCOL_ERROR). Roda sem aparecer para o usuário.
        fora = self.headless == "fora"
        args = ["--disable-blink-features=AutomationControlled"] + (["--window-position=-32000,-32000"] if fora else [])
        opts = dict(headless=False if fora else bool(self.headless), viewport={"width": 1360, "height": 920}, locale="en-US",
                    args=args)
        try:                                   # Chrome do sistema (impressão digital mais natural); senão o Chromium do Playwright
            self.ctx = self._pw.chromium.launch_persistent_context(str(p), channel="chrome", **opts)
        except Exception:
            self.ctx = self._pw.chromium.launch_persistent_context(str(p), **opts)
        # cookies de sessão que o Chrome descartou ao fechar (ex.: Morgan Stanley): reinjeta os gravados no login
        est = estado_sessao(self.casa)
        if est.exists():
            import json
            try:
                vivos = {(c["name"], c["domain"], c["path"]) for c in self.ctx.cookies()}
                faltam = [c for c in json.loads(est.read_text(encoding="utf-8")).get("cookies", [])
                          if (c["name"], c["domain"], c["path"]) not in vivos]
                if faltam:
                    self.ctx.add_cookies(faltam)
            except Exception:
                pass
        self.page = self.ctx.pages[0] if self.ctx.pages else self.ctx.new_page()
        return self

    def __exit__(self, exc_type, *a):
        # Execução sem erro: grava os cookies RENOVADOS (os portais trocam as sessões a cada uso). Sem isso, cada coleta
        # reinjetava os cookies da hora do login e a sessão "deslizante" do UBS caía em ~1h30. Com erro (ex.: sessão
        # vencida) não sobrescreve, para não perder o que ainda valha.
        if exc_type is None:                   # 01/12/2026: saiu sem erro e sem registrar queda nesta execução -> casa voltou
            try:
                from fontes import quedas
                quedas.resolve(self.casa, self._t0)
            except Exception:
                pass
        if exc_type is None and estado_sessao(self.casa).exists():
            try:
                self.ctx.storage_state(path=str(estado_sessao(self.casa)))
            except Exception:
                pass
        try:
            self.ctx.close()                   # se você já fechou a janela, o contexto pode estar fechado
        except Exception:
            pass
        finally:
            self._pw.stop()

    def abre(self, url: str, timeout: int = 90000, tentativas: int = 2):
        """goto com uma segunda tentativa. 12/12/2026: em 10 dias, 7 coletas das casas de fora morreram num único
        'Page.goto: Timeout' na abertura (máquina carregada), sem tentar de novo; a rodada inteira se perdia."""
        for i in range(tentativas):
            try:
                return self.page.goto(url, timeout=timeout, wait_until="domcontentloaded")
            except Exception as e:
                if i == tentativas - 1:
                    raise
                print(f"  abertura falhou ({type(e).__name__}); nova tentativa em 8 s", file=__import__("sys").stderr)
                self.page.wait_for_timeout(8000)

    def logado(self) -> tuple[bool, str]:
        """Heurística: navega ao portal e vê se caiu na tela de login (URL ou campo de senha na página)."""
        try:
            self.page.goto(self.url, timeout=45000, wait_until="domcontentloaded")
            self.page.wait_for_timeout(3500)                 # SSO costuma redirecionar depois do load
        except Exception as e:
            return False, f"falha ao abrir: {e}"
        url = self.page.url
        na_tela_login = bool(re.search(self._rx_login, url, re.I))
        try:
            tem_senha = self.page.locator("input[type=password]").count() > 0
        except Exception:
            tem_senha = False
        # Página pública de apresentação (ex.: markets.jpmorgan.com/home deslogado) não tem campo de senha, só um botão
        # "Login": conta como deslogado se oferece entrar e não oferece sair.
        try:
            txt = self.page.inner_text("body")[:6000]
        except Exception:
            txt = ""
        oferece_entrar = bool(re.search(r"\b(log ?in|sign ?in|log ?on)\b", txt, re.I))
        oferece_sair = bool(re.search(r"\b(log ?out|sign ?out|log ?off)\b", txt, re.I))
        ok = not (na_tela_login or tem_senha or (oferece_entrar and not oferece_sair))
        return ok, url
