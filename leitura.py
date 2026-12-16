"""Leitura do dia — resumo analítico dos relatórios novos (BTG Research + Itaú BBA + Bradesco BBI) com gráficos de dados PRIMÁRIOS.

Fluxo (cron da sessão, 19h em dias úteis):
  1. `python leitura.py --montar`            junta os relatórios coletados desde a última leitura (índices do repositório
                                             privado btg-research), classifica por tema/setor/cobertura e grava o material
                                             em output/leitura_material.md (+ .json) para o Claude ler.
  2. Claude escreve output/leitura_digest.json: {"data", "cabecalho", "blocos": [{"titulo", "texto", "grafico"}]}
     - texto: HTML simples do Telegram (<b>, <i>); grafico: nome ("fiscal", "inflacao", "juros", "cambio", "fluxo",
       "volume", "ibov", "credito", "atividade", "emprego", "commodities") ou dict {"tipo": "setor", "setor": "Financeiro"},
       {"tipo": "papel", "ticker": "RDOR3"}, {"tipo": "papeis", "tickers": [...]}, {"tipo": "png", "arquivo": "..."} ou null.
  3. `python leitura.py --enviar output/leitura_digest.json`  renderiza os PNGs (matplotlib), manda pelo Telegram (foto +
     legenda por bloco), grava leituras/AAAA-MM-DD.html no btg-research (commit + push) e avança o marcador.

Regras: sell-side é insumo; o gráfico vem do dado primário (BCB, IBGE, B3, Tesouro) com a série completa; nada de
texto de relatório no site público. `python leitura.py --grafico fiscal` testa um gráfico isolado.
"""
from __future__ import annotations

import base64
import csv
import io
import json
import re
import subprocess
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

import config
from fontes import telegram, recorte, escopo

RES = config.RAIZ.parent / "btg-research"
LEIT = RES / "leituras"
PNG = LEIT / "png"
ESTADO = LEIT / "estado.json"
# catch-up por corretora (08/12/2026, fontes/catchup.py): ids já lidos numa edição de catch-up; a leitura regular pula
LIDOS = LEIT / "catchup_lidos.json"
# Bloco EUA (12/12/2026, pedido dele: "ligue o núcleo no bloco EUA"): macro e estratégia dos EUA/global que os coletores
# marcam com tema "eua" (JPMorgan, Morgan Stanley). Só entram nas edições da MANHÃ (madrugada 06:40; a das 08:48 pega o
# que chegar depois), num bloco próprio; por isso não seguem a janela da leitura: ficam à espera até uma edição da manhã
# sair e aí vão para EUA_LIDOS.
EUA_LIDOS = LEIT / "eua_lidos.json"
EUA_DIAS = 10        # relatório dos EUA parado há mais que isso não entra mais (edição da manhã que não saiu por dias)
MATERIAL_MD = config.OUTPUT / "leitura_material.md"
MATERIAL_JSON = config.OUTPUT / "leitura_material.json"
BOT = "sellside"   # bot Resumo_Sellside (fontes/telegram.py, "bots"); cai no bot padrão do Monitor se não configurado

TEMAS = [
    ("fiscal", r"fiscal|primary (deficit|result|balance|surplus)|public sector|d[ií]vida|\bdebt\b|tesouro|treasury|or[çc]ament"),
    ("inflacao", r"\bIPCA\b|inflation|infla[çc][ãa]o|\bCPI\b|\bPCE\b|\bIGP"),
    ("juros", r"\bSelic\b|\bCopom\b|monetary policy|rate (hike|cut|decision)|\bFOMC\b|\bFed\b|\bjuros\b|BanRep|\bhik(e|ing)\b|yield"),
    ("atividade", r"\bGDP\b|\bPIB\b|\bactivity\b|IBC-?Br|\bIMACEC\b|retail sales|industrial production|\bvarejo\b|ind[úu]stria|atividade"),
    ("emprego", r"unemployment|labor market|\bPNAD\b|\bCAGED\b|payroll|\bemprego\b|desemprego|\bjobs?\b"),
    ("cambio", r"\bFX\b|\bBRL\b|c[âa]mbio|exchange (rate|flow)|currenc"),
    ("fluxo", r"\bflows?\b|\bfluxo\b|Follow the Money|positioning|\bEPFR\b|foreign investor|estrangeiro"),
    ("credito", r"\bcredit\b|cr[ée]dito|\bNPL\b|delinquen|inadimpl|lending|\bloans?\b|consignado"),
    ("commodities", r"\boil\b|petr[óo]leo|diesel|gasoline|\bfuel\b|brent|iron ore|min[ée]rio|commodit|\bsoy|a[çc][úu]car|sugar|ethanol|etanol|\bpulp\b|celulose"),
]
SETORES = [
    ("Financeiro", r"\bbank|banc|nubank|financ|insur|segur|\bIRB\b|\bB3\b|\bXP\b|BTG Pactual|Ita[úu]sa|Bradesco|Santander|Banco do Brasil|reinsur"),
    ("Petróleo e gás", r"\boil\b|\bgas\b|petro|Petrobras|\bPRIO\b|Brava|Vibra|Ultrapar|Cosan|Ra[íi]zen|fuel"),
    ("Materiais básicos", r"\bVale\b|mining|miner|steel|siderur|\bCSN\b|Gerdau|Usiminas|Suzano|Klabin|pulp|celulose|Braskem|petrochem"),
    ("Utilidade pública", r"utilit|energy|el[ée]tric|Eletrobras|Axia|Equatorial|Energisa|Copel|Cemig|Eneva|Engie|Sabesp|sanea|water|Taesa|\bISA\b|CPFL|Auren"),
    ("Consumo cíclico", r"retail|varejo|consumer|Magazine|Magalu|Mercado Livre|Lojas Renner|\bAzzas\b|\bC&A\b|Natura|Vivara|Smart ?Fit|educa|Cogna|Yduqs|Localiza|Movida|\bVamos\b|Azul|Gol\b|Embraer|CVC"),
    ("Consumo não cíclico", r"\bfood\b|aliment|\bJBS\b|\bBRF\b|Marfrig|Minerva|Ambev|beverage|bebida|Carrefour|Assa[íi]|supermarket|\bagri|Brasil ?Agro|SLC|3tentos|protein"),
    ("Imobiliário", r"real estate|homebuild|constru|imobili|Cyrela|\bCury\b|\bMRV\b|Tenda|Direcional|\bEztec\b|Multiplan|Iguatemi|\bAllos\b|shopping|\bFII|LOG\b"),
    ("Saúde", r"health|sa[úu]de|hospital|Rede D[’']?Or|Hapvida|Bradsa[úu]de|Fleury|\bRaia|Drogasil|Hypera|pharma|farm[áa]c|Oncocl"),
    ("Bens industriais", r"capital goods|industrial|\bWEG\b|Iochpe|Randon|Marcopolo|transport|logist|\bRumo\b|\bCCR\b|Motiva|Ecorodovias|Santos Brasil"),
    ("Telecom", r"telecom|\bVivo\b|Telef[ôo]nica|\bTIM\b|Brisanet|Desktop|Unifique"),
    ("Tecnologia", r"\btech|software|Totvs|Locaweb|Positivo|Intelbras|Bemobi|\bAI\b"),
]
# Cobertura e escopo: fontes/escopo.py (fonte única = cobertura.json; pedido de 27/11/2026 de reduzir as rotinas à cobertura).
COBERTURA = escopo.cobertura()
# Para achar a página de uma empresa coberta dentro de relatório genérico (fontes/recorte.py): os padrões da cobertura
# mais apelidos que aparecem em research estrangeiro e que os padrões acima evitam de propósito.
RELEVANCIA = dict(COBERTURA)
for _tk, _rx in {"TEF": r"Telef[oó]nica(?! Brasil)", "TIT": r"Telecom Italia|\bTIM\b"}.items():
    if _tk in RELEVANCIA:
        RELEVANCIA[_tk] += "|" + _rx
RECORTES = config.RAIZ.parent / "research-pdfs" / "_leitura"     # textos recortados que o modelo lê (fora do git)
# diários/semanais saíram daqui em 02/12/2026 ("Entra os diários, porque sempre vão falar das empresas"): entram e são
# julgados pelo texto inteiro (escopo.e_geral); renda fixa continua fora
EXCLUI = escopo.FORA + "|" + escopo.RENDA_FIXA      # FORA traz FIBRA (REIT mexicano; o padrão de telecom pega "fibra")
MACRO_DIARIO = r"Macro|Econom|Strateg|Estrat|Talking Points|Earlybird|Briefing|Week Ahead"   # diário de macro/estratégia
# 16/12/2026 ("Totvs não está na minha cobertura"; "vamos aumentar as exclusões"): relatório de UMA empresa/tema que entra só
# por rótulo ou palavra de setor e não é da cobertura. Vale só na leitura (os coletores seguem baixando), só para relatório
# que não é diário/semanal (esses são lidos pelo texto inteiro) e nunca quando o título cita empresa coberta.
FORA_COBERTURA = "|".join([
    # tecnologia que as casas põem em "TMT" / pagamentos
    r"\bTotvs\b|\bTOTS3\b|Locaweb|\bLWSA|Intelbras|\bINTB3\b|on Positivo:|Positivo Tecnologia|\bPOSI3\b|\bVTEX\b|Bemobi|\bBMOB|"
    r"CI&T|Globant|Multilaser|on Multi:|\bTSMC\b|Tencent|\bMicron\b|\bAlphabet\b|NVIDIA|Global Tech:|on IT Services:",
    # bancos e telecom de outros países (o nome não traz o país, então escapa do escopo.FORA)
    r"\bBci\b|Baj[íi]o|Cibest|Bancolombia|Credicorp|Gentera|Banorte|Intercorp|Davivienda|Supervielle|Galicia|Banco Macro|"
    r"BBVA Argentina|on Regional:|Banregio|Megacable|on MEGA:",
    # palavra de setor fora de contexto: "insurance" na Klabin, "financials" no Assaí, "hospitality" no Iguatemi,
    # "fiber" em celulose, "medical education" nas de ensino
    r"Klabin|Suzano|\bpulp\b|celulose|Assa[íi]\b|Iguatemi|Multiplan|hospitality|Vitru|Pravaler|YDUQS?\b|[ÂA]nima\b|\bCogna\b|"
    r"Cruzeiro do Sul|\bENADE\b|\bAfya\b",
])
# rótulo "TMT" do Itaú BBA (campo empresa) sozinho não faz Telecom: o TÍTULO tem que falar de telecom ou de uma operadora
TELECOM_TITULO = (escopo.SETORES_COB["Telecom"] + r"|Anatel|Unifique|Brisanet|\bDesktop\b|\bClaro\b|Am[ée]rica M[óo]vil|\bAMX\b|"
                  r"\bOi\b|Algar|V\.?tal\b|Nucel|Ligga|Alloha|Starlink|broadband|banda larga|\bmobile\b|m[óo]vel|\b5G\b|portab")
# nome solto de empresa coberta no título (o padrão formal da cobertura evita "Itaú" e "Bradesco" por causa das casas):
# "Itaú vs. Banorte", "Swapping Itaú for BAP" continuam dentro. Sem re.I, por causa de NU.
COBERTA_SOLTA = r"\bIta[úu]\b(?!\s*BBA)|\bBradesco\b(?!\s*BBI)|\bSantander\b|\bNubank\b|\bNU\b"
GRAFICO_POR_TEMA = {"fiscal": "fiscal", "inflacao": "inflacao", "juros": "juros", "atividade": "atividade", "emprego": "emprego",
                    "cambio": "cambio", "fluxo": "fluxo", "credito": "credito", "commodities": "commodities"}


# ----------------------------------------------------------------------------------------------------- material
def _indices() -> list[dict]:
    out = []
    for fonte, arq, txt in (("BTG", RES / "indice.json", RES / "txt"), ("Itaú BBA", RES / "bba" / "indice.json", RES / "bba" / "txt"),
                            ("Bradesco BBI", RES / "bradesco" / "indice.json", RES / "bradesco" / "txt"),
                            ("Globais", RES / "globais" / "indice.json", RES / "globais" / "txt")):
        if not arq.exists():
            continue
        I = json.loads(arq.read_text(encoding="utf-8"))
        for k, it in (I.items() if isinstance(I, dict) else ((x["id"], x) for x in I)):
            it = dict(it); it["_txt"] = txt / f"{it.get('id', k)}.txt"
            for _c in ("empresa", "titulo", "tipo", "analista", "rating"):   # um coletor que grave lista não derruba a leitura
                if isinstance(it.get(_c), list):
                    it[_c] = ", ".join(map(str, it[_c]))
            # Globais: a "fonte" exibida é a casa real (JPMorgan, Goldman...), não o rótulo do diretório.
            it["fonte"] = it.get("casa", fonte) if fonte == "Globais" else fonte
            out.append(it)
    return out


def _eua_lidos() -> dict:
    try:
        return json.loads(EUA_LIDOS.read_text(encoding="utf-8")) if EUA_LIDOS.exists() else {}
    except (OSError, ValueError):
        return {}


def _classifica(it: dict, texto: str) -> dict:
    if it.get("tema") == "eua":     # bloco EUA: não passa pelo escopo do Brasil; a cobertura citada (V, MA, VZ...) vai de aviso
        cob = [tk for tk, rx in COBERTURA.items() if tk in ("V", "MA", "VZ") and len(re.findall(rx, recorte.corta_avisos(texto)[0], re.I)) >= 2]
        return {"temas": ["eua"], "setores": [], "cobertura": cob, "fora": False, "eua": True}
    if not it.get("empresa"):   # o índice do BTG às vezes vem sem empresa; o texto começa com "Empresa — título (analista, data)"
        m = re.match(r"\s*([^\n—]{2,60}?) — ", texto[:200])
        if m:
            it["empresa"] = m.group(1).strip()
    base = f"{it.get('titulo', '')} {it.get('empresa', '')} {it.get('tipo', '')}"
    geral = escopo.e_geral(base)
    # diário/semanal/estratégia: vários assuntos num relatório só; a cobertura é procurada no texto INTEIRO
    amostra = base + " " + (recorte.corta_avisos(texto)[0] if geral else texto[:1500])
    setores = [s for s, rx in SETORES if re.search(rx, base, re.I)]
    macro = bool(re.search(r"Macroeconomic|Macro|Brazil •|Brasil •|Global •|Strategy|Estrat|Economics", it.get("empresa", "") + " " + it.get("tipo", ""), re.I))
    temas = [t for t, rx in TEMAS if re.search(rx, base, re.I)]
    if not temas and macro:
        temas = [t for t, rx in TEMAS if re.search(rx, amostra, re.I)][:2]
    cob = [tk for tk, rx in COBERTURA.items() if re.search(rx, amostra, re.I)]
    # a casa cita o próprio grupo no cabeçalho/rodapé (Itaú BBA -> Itaú Unibanco, BBI -> Bradesco, BTG -> BTG Pactual):
    # aí o emissor só conta se estiver no título/empresa
    propria = {"Itaú BBA": "ITUB4", "Bradesco BBI": "BBDC4", "BTG": "BPAC11"}.get(it.get("fonte", ""))
    if propria in cob and not re.search(COBERTURA[propria], base, re.I):
        cob.remove(propria)
    # as casas globais marcam as empresas do relatório (busca por RIC/ticker): vale mesmo quando o texto escapa dos
    # padrões (ex.: "Itau Unibanco Holding", que o padrão do ITUB4 evita por causa da casa Itaú BBA; notas que só dizem "V/MA")
    for tk in [t for k, v in it.items() if k.startswith("cobertura_") and isinstance(v, list) for t in v]:
        if tk in COBERTURA and tk not in cob:
            cob.append(tk)
    # escopo (27/11/2026): só cobertura, setores da cobertura e macro/estratégia Brasil; o resto vira "só títulos"
    esc = escopo.classifica(base, amostra)
    # diário de macro/estratégia vale como macro se o texto trata do Brasil (diário setorial só entra pela cobertura/setor)
    macro = esc["macro"] or (geral and bool(re.search(MACRO_DIARIO, base, re.I)) and bool(re.search(r"\bBra[sz]il", amostra))
                             and bool(re.search(escopo.MACRO_BR, amostra, re.I)))
    fora = (bool(re.search(EXCLUI, base, re.I)) and not escopo.cita_cobertura(base)) or not (cob or esc["setores_cob"] or macro)
    # 16/12/2026: ver FORA_COBERTURA. "Itaú BBA on <empresa>:" é relatório de empresa mesmo quando o título tem palavra de
    # diário ("Roadmap" no Investor Day da Intelbras)
    de_empresa = not geral or bool(re.search(FORA_COBERTURA, " ".join(re.findall(r"Itaú BBA (on [^:]{2,40}:)", it.get("titulo", ""))), re.I))
    if (de_empresa and not fora and not escopo.cita_cobertura(base)
            and not re.search(COBERTA_SOLTA, it.get("titulo", ""))):
        so_rotulo = (it.get("fonte") == "Itaú BBA" and esc["setores_cob"] == ["Telecom"] and not cob and not macro
                     and not re.search(TELECOM_TITULO, it.get("titulo", ""), re.I))
        if so_rotulo or re.search(FORA_COBERTURA, base, re.I):
            fora = True
    if geral and not fora:
        return {"temas": (["cobertura"] if cob else []) + (temas or ["setores" if esc["setores_cob"] else "outros"]),
                "setores": setores, "cobertura": cob, "fora": False, "diario": True}
    if cob:
        temas = ["cobertura"] + temas
    elif setores and not temas:
        temas = ["setores"]
    if not temas:
        temas = ["outros"]
    return {"temas": temas, "setores": setores, "cobertura": cob, "fora": fora}


def _pub(it: dict) -> str:
    """'pub. 11/12 19:58' — data e hora de publicação como o coletor gravou (regra: lista de relatório leva horário; sem
    hora, dizer 'sem hora'). 12/12/2026: o material não trazia nem a data. Formatos: 'HH:MM' (casas de fora, Brasília),
    'AAAA-MM-DD HH:MM' (Bradesco), 'HH:MM:SS AM' (BofA antigo). BofA não informa fuso: sai como 'hora do portal'."""
    d = str(it.get("data") or "")[:10]
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", d):
        return ""
    h = str(it.get("hora") or "").strip()
    m = re.search(r"(\d{1,2}):(\d{2})(?::\d{2})?\s*([AP]M)?$", h, re.I)
    hh = ""
    if m:
        n = int(m.group(1))
        if m.group(3):
            n = n % 12 + (12 if m.group(3).upper() == "PM" else 0)
        hh = f" {n:02d}:{m.group(2)}"
        if it.get("hora_fuso") == "portal" or it.get("fonte") == "BofA":
            hh += " (hora do portal, fuso não informado)"
        elif it.get("hora_aprox"):
            hh += " (aprox.)"
    return f"pub. {d[8:]}/{d[5:7]}" + (hh or ", sem hora")


def _lidos() -> dict:
    try:
        return json.loads(LIDOS.read_text(encoding="utf-8")) if LIDOS.exists() else {}
    except (OSError, ValueError):
        return {}


def _chave(it: dict) -> str:
    return f"{it.get('fonte')}|{it.get('id')}"


def montar(desde: str | None = None, ate: str | None = None, casa: str | None = None, eua: bool = False) -> dict:
    """casa: catch-up (08/12/2026) = só os relatórios dessa casa (campo fonte) na janela desde a última leitura regular.
    eua: edição da manhã = traz também os relatórios do bloco EUA que ainda não saíram (ver EUA_LIDOS)."""
    est = json.loads(ESTADO.read_text(encoding="utf-8")) if ESTADO.exists() else {}
    lidos = _lidos()
    desde = desde or est.get("ultima") or (date.today() - timedelta(days=1)).isoformat() + " 19:00"
    ate = ate or datetime.now().strftime("%Y-%m-%d %H:%M:%S")     # com segundos (08/12/2026): "07:37:07" > "07:37" ficava de fora
    itens, planilhas = [], []
    eua_lidos = _eua_lidos()
    eua_piso = (datetime.now() - timedelta(days=EUA_DIAS)).strftime("%Y-%m-%d")
    for it in _indices():
        col = it.get("coletado") or ""
        if it.get("tema") == "eua":
            if not eua or casa or col > ate or col < eua_piso or _chave(it) in eua_lidos:
                continue
        elif not (desde < col <= ate):
            continue
        if _chave(it) in lidos or (casa and it["fonte"] != casa):    # já saiu num catch-up / catch-up de outra casa
            continue
        if it.get("retro"):       # 12/12/2026: carga retroativa (relatório antigo baixado para o acervo); a janela é pela hora
            continue              # da coleta, então sem isto uma carga de 30 dias entrava inteira na edição seguinte
        if str(it.get("arquivo") or "").startswith("anexos/"):       # planilha do BTG (12/12/2026): não tem texto para ler;
            planilhas.append(f"{it['fonte']}: {it.get('titulo', '')[:70]}")   # entrava como relatório vazio marcado "completo"
            continue
        texto = it["_txt"].read_text(encoding="utf-8", errors="replace") if it["_txt"].exists() else ""
        texto = re.sub(r"\n{3,}", "\n\n", texto).strip()
        it.update(_classifica(it, texto))
        it["arquivo"] = str(it.pop("_txt"))  # íntegra no disco: o modelo lê com Read quando o trecho do material vier cortado
        # autorização de 26/11/2026: aviso legal não se lê (corta onde começa); relatório genérico longo fica com o
        # começo + as páginas da cobertura. O modelo lê a cópia recortada, não o original.
        if it.get("eua"):     # bloco EUA: o relatório inteiro, só sem os avisos legais (não recorta pelas páginas da cobertura)
            texto, n1 = recorte.corta_avisos(texto); notas = [n1] if n1 else []
        else:
            texto, notas = recorte.recorta(texto, RELEVANCIA, diario=it.get("diario", False))
        it["texto"], it["recorte"] = texto, notas
        if notas:
            RECORTES.mkdir(parents=True, exist_ok=True)
            arq = RECORTES / (re.sub(r"[^A-Za-z0-9_-]+", "_", f"{it['fonte']}_{it.get('id', '')}") + ".txt")
            arq.write_text(texto, encoding="utf-8")
            it["arquivo"] = str(arq)
        itens.append(it)
    itens.sort(key=lambda i: (i.get("fora", False), not i.get("destaque"), i.get("fonte"), i.get("titulo", "")))
    # material em Markdown
    ordem = ["cobertura", "fiscal", "juros", "inflacao", "atividade", "emprego", "cambio", "fluxo", "credito", "commodities", "setores", "outros", "eua"]
    por_tema: dict[str, list] = {}
    for it in itens:
        if it["fora"]:
            continue
        por_tema.setdefault(it["temas"][0], []).append(it)
    n_btg = sum(1 for i in itens if i["fonte"] == "BTG"); n_bba = sum(1 for i in itens if i["fonte"] == "Itaú BBA")
    n_bdx = sum(1 for i in itens if i["fonte"] == "Bradesco BBI")
    n_glob = len(itens) - n_btg - n_bba - n_bdx          # o resto = casas globais (JPMorgan, Goldman, BofA, Morgan Stanley)
    casas_glob = {}
    for i in itens:
        if i["fonte"] not in ("BTG", "Itaú BBA", "Bradesco BBI"):
            casas_glob[i["fonte"]] = casas_glob.get(i["fonte"], 0) + 1
    glob_txt = (" + Globais " + ", ".join(f"{k} {v}" for k, v in casas_glob.items())) if casas_glob else ""
    md = [(f"# Catch-up {casa} — relatórios do {casa} que a leitura regular perdeu (a coleta falhou e voltou), coletados entre {desde} e {ate}"
           if casa else f"# Leitura do dia — material coletado entre {desde} e {ate}"), "",
          f"{len(itens)} relatórios novos (BTG {n_btg}, Itaú BBA {n_bba}, Bradesco BBI {n_bdx}{glob_txt}); {sum(1 for i in itens if i['fora'])} fora do escopo (fora da cobertura e dos setores dela, LatAm ex-Brasil, renda fixa, diários que não citam a cobertura).", ""]
    if planilhas:
        md += [f"Planilhas publicadas na janela (guardadas, sem texto; NÃO são relatório e não entram em bloco): {'; '.join(planilhas)}.", ""]
    for tema in ordem:
        lst = por_tema.get(tema)
        if not lst:
            continue
        if tema == "eua":
            md.append("## eua  (BLOCO EUA: macro e estratégia dos Estados Unidos e global; um bloco só, o último, sem gráfico; não misturar com os blocos do Brasil)"); md.append("")
        else:
            md.append(f"## {tema}  (gráfico sugerido: {GRAFICO_POR_TEMA.get(tema, 'setor/papel conforme o caso')})"); md.append("")
        for it in lst:
            tag = (" ★" if it.get("destaque") else "") + (" [DIÁRIO/SEMANAL: use só o que trata da cobertura, dos setores dela ou do macro Brasil]" if it.get("diario") else "")
            extra = " · ".join(x for x in [_pub(it), it.get("analista") or "", it.get("rating") or "", ", ".join(it.get("cobertura", [])), ", ".join(it.get("setores", []))] if x)
            md.append(f"- [{it['fonte']}] **{it.get('empresa', '')}** — {it.get('titulo', '')}{tag}  ({extra})  id={it.get('id')}")
            if it["texto"]:
                # regra de 13/11/2026: o digest sai do relatório inteiro; o material diz de onde veio cada texto
                lim = 12000 if it.get("destaque") or it.get("diario") or it.get("eua") else 3000
                completo = it["fonte"] == "BTG" or it["texto"].startswith("FONTE: PDF completo")
                origem = ("PDF completo" if completo else
                          # 12/12/2026: relatório do BBA sem PDF (Talking Points, Week Ahead): a página é o documento todo
                          "PÁGINA INTEIRA DO PORTAL (relatório sem PDF: o texto é o documento todo)" if it["texto"].startswith("FONTE: página inteira") else
                          "SÓ RESUMO DO PORTAL" if it["fonte"] == "Itaú BBA" else "SÓ TEXTO DA PÁGINA (sem as tabelas do PDF)")
                corte = f"; cortado em {lim} de {len(it['texto'])} caracteres" if len(it["texto"]) > lim else ""
                rec = ("; " + "; ".join(it["recorte"])) if it.get("recorte") else ""
                md.append(f"  [texto: {origem}{corte}{rec}]")
                if corte:  # regra de 17/11/2026: todo relatório é lido inteiro; o material só traz o começo
                    md.append(f"  [íntegra: {it['arquivo']}]")
                md.append(""); md.append("  " + it["texto"][:lim].replace("\n", "\n  ")); md.append("")
        md.append("")
    fora = [it for it in itens if it["fora"]]
    if fora:
        md.append("## fora do escopo (só títulos; não viram bloco)"); md.append("")
        md += [f"- [{it['fonte']}] {it.get('empresa', '')} — {it.get('titulo', '')}" for it in fora]
    config.OUTPUT.mkdir(parents=True, exist_ok=True)
    MATERIAL_MD.write_text("\n".join(md), encoding="utf-8")
    MATERIAL_JSON.write_text(json.dumps({"desde": desde, "ate": ate, "casa": casa, "itens": [{k: v for k, v in i.items() if k != "texto"} for i in itens]},
                                        ensure_ascii=False, indent=1), encoding="utf-8")
    return {"desde": desde, "ate": ate, "n": len(itens), "btg": n_btg, "bba": n_bba, "bradesco": n_bdx, "globais": n_glob, "fora": len(fora),
            "eua": len(por_tema.get("eua") or []), "temas": {t: len(v) for t, v in por_tema.items()}}


# ----------------------------------------------------------------------------------------------------- gráficos
def _plt():
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    plt.rcParams.update({"font.family": ["Segoe UI", "DejaVu Sans"], "font.size": 11, "axes.titlesize": 14, "axes.titleweight": "bold",
                         "axes.spines.top": False, "axes.spines.right": False, "axes.grid": True, "grid.alpha": 0.25,
                         "figure.facecolor": "white", "axes.facecolor": "white", "legend.frameon": False})
    return plt


COR = ["#1f4e79", "#c0504d", "#4f8a3f", "#8064a2", "#e08a1e", "#5a5a5a"]


def _macro() -> dict:
    return json.loads((config.DATA / "macro.json").read_text(encoding="utf-8"))


def _sgs(cod: int) -> list[list]:
    return (_macro().get("sgs", {}).get(str(cod)) or {}).get("serie") or []


def _dt(s: str):
    return datetime.strptime(s[:10], "%Y-%m-%d")


def _fig(titulo: str, fonte: str, h: float = 5.0):
    plt = _plt()
    fig, ax = plt.subplots(figsize=(10, h), dpi=150)
    ax.set_title(titulo, loc="left", pad=12)
    fig.text(0.01, 0.01, f"Fonte: {fonte}. Monitor de Cobertura, {date.today():%d/%m/%Y}.", fontsize=8.5, color="#666")
    return fig, ax


def _ultimo(ax, xs, ys, fmt: str, cor: str, dx: float = 0.0):
    ax.annotate(fmt.format(ys[-1]), (xs[-1], ys[-1]), textcoords="offset points", xytext=(6 + dx, 0), va="center", fontsize=10, color=cor, fontweight="bold")


def _salva(fig, nome: str) -> Path:
    PNG.mkdir(parents=True, exist_ok=True)
    p = PNG / f"{date.today():%Y-%m-%d}_{nome}.png"
    fig.tight_layout(rect=(0, 0.03, 1, 1)); fig.savefig(p); _plt().close(fig)
    return p


def g_fiscal() -> Path:
    b, l = _sgs(13762), _sgs(4513)
    fig, ax = _fig("Dívida pública (% do PIB): bruta do governo geral e líquida do setor público", "BCB, SGS 13762 e 4513 (mensal, desde 2010)")
    for s, nome, c in ((b, "Dívida bruta (DBGG)", COR[0]), (l, "Dívida líquida (DLSP)", COR[1])):
        xs = [_dt(d) for d, _ in s]; ys = [v for _, v in s]
        ax.plot(xs, ys, color=c, lw=1.8, label=nome); _ultimo(ax, xs, ys, "{:.1f}%", c)
    ax.set_ylabel("% do PIB"); ax.legend(loc="upper left")
    return _salva(fig, "fiscal")


def g_inflacao() -> Path:
    m = _sgs(433)
    acc = []
    for i in range(11, len(m)):
        f = 1.0
        for _, v in m[i - 11:i + 1]:
            f *= 1 + v / 100
        acc.append((m[i][0], (f - 1) * 100))
    fig, ax = _fig("IPCA acumulado em 12 meses (%) e meta", "IBGE via BCB SGS 433; meta e banda do CMN")
    xs = [_dt(d) for d, _ in acc]; ys = [v for _, v in acc]
    ax.plot(xs, ys, color=COR[0], lw=1.8, label="IPCA 12 m"); _ultimo(ax, xs, ys, "{:.2f}%", COR[0])
    ax.axhline(3.0, color=COR[2], lw=1, ls="--", label="meta 3%"); ax.axhspan(1.5, 4.5, color=COR[2], alpha=0.06)
    ax.legend(loc="upper left")
    return _salva(fig, "inflacao")


def g_juros() -> Path:
    from fontes import di
    selic = _sgs(432)
    fig, ax = _fig("Selic meta e curva DI (% a.a.): vértices de 1, 5 e 10 anos", "BCB SGS 432; DI1 B3 via MT5 (interpolação flat-forward, contratos líquidos)")
    xs = [_dt(d) for d, _ in selic]; ys = [v for _, v in selic]
    ax.step(xs, ys, where="post", color=COR[5], lw=1.6, label=f"Selic meta {ys[-1]:.2f}")
    for anos, c in ((1, COR[0]), (5, COR[1]), (10, COR[3])):
        try:
            s = di.serie_vertice(anos)
        except Exception:
            s = []
        if s:
            xs = [_dt(d) for d, _ in s]; ys = [v for _, v in s]
            ax.plot(xs, ys, color=c, lw=1.5, label=f"DI {anos} ano{'s' if anos > 1 else ''} {ys[-1]:.2f}")
    ax.set_xlim(left=datetime(2021, 1, 1)); ax.legend(loc="upper left", ncol=4)
    return _salva(fig, "juros")


def g_cambio() -> Path:
    s = [p for p in _sgs(1) if p[0] >= "2015-01-01"]
    fig, ax = _fig("Câmbio R$/US$ (PTAX venda)", "BCB SGS 1 (diária, desde 2015)")
    xs = [_dt(d) for d, _ in s]; ys = [v for _, v in s]
    ax.plot(xs, ys, color=COR[0], lw=1.4); _ultimo(ax, xs, ys, "{:.2f}", COR[0])
    return _salva(fig, "cambio")


def g_fluxo() -> Path:
    F = json.loads((config.DATA / "fluxo_investidores.json").read_text(encoding="utf-8"))
    h = F.get("historico", {}); ds = sorted(h)
    fig, ax = _fig("Fluxo na B3 por tipo de investidor: saldo acumulado (R$ bi) desde o início da série", F.get("historico_fonte", "B3"))
    for tipo, c in (("estrangeiro", COR[0]), ("institucional", COR[1]), ("pessoa física", COR[2]), ("inst. financeira", COR[3])):
        acc, ys = 0.0, []
        for d in ds:
            acc += (h[d].get(tipo) or 0) / 1e3; ys.append(acc)
        xs = [_dt(d) for d in ds]
        ax.plot(xs, ys, color=c, lw=1.6, label=tipo); _ultimo(ax, xs, ys, "{:+.1f}", c)
    ax.axhline(0, color="#999", lw=0.8); ax.legend(loc="upper left", ncol=4)
    return _salva(fig, "fluxo")


def g_volume() -> Path:
    from fontes import b3_volume
    B = b3_volume.serie()
    xs = [_dt(d) for d, _ in B]; ys = [r["total"] / 1e9 for _, r in B]
    mm = [sum(ys[max(0, i - 20):i + 1]) / len(ys[max(0, i - 20):i + 1]) for i in range(len(ys))]
    fig, ax = _fig("Volume financeiro diário de toda a B3 à vista (R$ bi) e média de 21 pregões", "B3 COTAHIST (todos os registros à vista), desde 2019")
    ax.plot(xs, ys, color="#bbb", lw=0.8, label="diário"); ax.plot(xs, mm, color=COR[0], lw=1.8, label="média 21 pregões")
    _ultimo(ax, xs, mm, "{:.1f}", COR[0]); ax.legend(loc="upper left")
    return _salva(fig, "volume")


def g_ibov() -> Path:
    h = _macro().get("hist", {})
    fig, ax = _fig("Ibovespa e S&P 500, base 100 em jan/2019", "Yahoo Finance (^BVSP, ^GSPC)")
    for nome, c in (("Ibovespa", COR[0]), ("S&P 500", COR[5])):
        s = [p for p in h.get(nome, []) if p[0] >= "2019-01-01" and p[1]]
        if not s:
            continue
        b = s[0][1]; xs = [_dt(d) for d, _ in s]; ys = [v / b * 100 for _, v in s]
        ax.plot(xs, ys, color=c, lw=1.4, label=nome); _ultimo(ax, xs, ys, "{:.0f}", c)
    ax.legend(loc="upper left")
    return _salva(fig, "ibov")


def g_credito() -> Path:
    s = _sgs(20539)
    yoy = [(s[i][0], (s[i][1] / s[i - 12][1] - 1) * 100) for i in range(12, len(s)) if s[i - 12][1]]
    fig, ax = _fig("Crédito: saldo total do SFN, variação em 12 meses (% nominal)", "BCB SGS 20539 (mensal)")
    xs = [_dt(d) for d, _ in yoy]; ys = [v for _, v in yoy]
    ax.plot(xs, ys, color=COR[0], lw=1.8); _ultimo(ax, xs, ys, "{:.1f}%", COR[0]); ax.axhline(0, color="#999", lw=0.8)
    return _salva(fig, "credito")


def g_atividade() -> Path:
    s = _sgs(24364)
    fig, ax = _fig("IBC-Br dessazonalizado (índice) e variação em 12 meses", "BCB SGS 24364 (mensal)")
    xs = [_dt(d) for d, _ in s]; ys = [v for _, v in s]
    ax.plot(xs, ys, color=COR[0], lw=1.8, label="IBC-Br (esq.)"); _ultimo(ax, xs, ys, "{:.1f}", COR[0])
    ax2 = ax.twinx(); ax2.grid(False); ax2.spines["top"].set_visible(False)
    yoy = [(s[i][0], (s[i][1] / s[i - 12][1] - 1) * 100) for i in range(12, len(s))]
    ax2.bar([_dt(d) for d, _ in yoy], [v for _, v in yoy], width=20, color=COR[2], alpha=0.35, label="var. 12 m (dir., %)")
    ax.legend(loc="upper left"); ax2.legend(loc="upper right")
    return _salva(fig, "atividade")


def g_emprego() -> Path:
    s = _sgs(28763)
    dif = [(s[i][0], (s[i][1] - s[i - 1][1]) / 1e3) for i in range(1, len(s))]
    fig, ax = _fig("CAGED: saldo mensal de empregos formais (mil) e média de 3 meses", "Ministério do Trabalho via BCB SGS 28763")
    xs = [_dt(d) for d, _ in dif]; ys = [v for _, v in dif]
    ax.bar(xs, ys, width=20, color=[COR[2] if v >= 0 else COR[1] for v in ys]); _ultimo(ax, xs, ys, "{:+.0f} mil", COR[0])
    mm = [sum(ys[max(0, i - 2):i + 1]) / len(ys[max(0, i - 2):i + 1]) for i in range(len(ys))]
    ax.plot(xs, mm, color=COR[0], lw=1.6, label="média 3 m"); ax.legend(loc="upper left")
    return _salva(fig, "emprego")


def g_commodities() -> Path:
    h = _macro().get("hist", {})
    s = [p for p in h.get("Brent (US$)", []) if p[1]]
    fig, ax = _fig("Brent (US$/barril)", "Yahoo Finance (BZ=F)")
    xs = [_dt(d) for d, _ in s]; ys = [v for _, v in s]
    ax.plot(xs, ys, color=COR[0], lw=1.3); _ultimo(ax, xs, ys, "{:.0f}", COR[0])
    return _salva(fig, "commodities")


def _comp() -> list[dict]:
    return json.loads((config.DATA / "ibov_comp.json").read_text(encoding="utf-8")).get("itens", [])


# nomes que o modelo usa para recortes que não são setor da B3 (26-28/10: "Bancos", "Varejo", "Energia Elétrica", "Bebidas",
# "Infraestrutura", "Transporte e Logística" derrubavam o gráfico): nome normalizado -> trechos do subsetor B3 (ibov_comp.json)
SETOR_ALIAS = {
    "bancos": ["Interms Financs"], "banco": ["Interms Financs"], "seguradoras": ["Previd  Seguros"], "seguros": ["Previd  Seguros"],
    "varejo": ["Consumo Cíclico / Comércio", "Cons N Cíclico / Comércio Distr.", "Tecid Vest Calç"],
    "comercio": ["Consumo Cíclico / Comércio", "Cons N Cíclico / Comércio Distr."],
    "energia eletrica": ["Energ Elétrica"], "energia": ["Energ Elétrica"], "eletricas": ["Energ Elétrica"], "setor eletrico": ["Energ Elétrica"],
    "saneamento": ["Água Saneamento"], "infraestrutura": ["Energ Elétrica", "Água Saneamento", "Bens Indls/Transporte"],
    "transporte": ["Bens Indls/Transporte", "RENT3", "VAMO3"], "logistica": ["Bens Indls/Transporte", "RENT3", "VAMO3"],
    "transporte e logistica": ["Bens Indls/Transporte", "RENT3", "VAMO3"], "mobilidade": ["Bens Indls/Transporte", "RENT3", "VAMO3"],
    "bebidas": ["Bebidas"], "alimentos": ["Alimentos Processados"], "proteinas": ["Alimentos Processados"], "frigorificos": ["Alimentos Processados"],
    "construcao civil": ["Constr Civil"], "incorporadoras": ["Constr Civil"], "construtoras": ["Constr Civil"], "homebuilders": ["Constr Civil"],
    "shoppings": ["Explor Imóveis"], "mineracao": ["Mineração"], "siderurgia": ["Sid Metalurgia"], "papel e celulose": ["Madeira e Papel"],
    "celulose": ["Madeira e Papel"], "educacao": ["COGN3", "YDUQ3"], "locadoras": ["RENT3", "VAMO3"], "aluguel de carros": ["RENT3"],
    "telecomunicacoes": ["Telecomunicação"], "hospitais": ["SM Hosp"], "farmacias": ["Saúde/Comércio"], "petroleo": ["Petróleo"],
}


def _cods_setor(setor: str, comp: list[dict]) -> tuple[str, list[str]]:
    """(rótulo, códigos) do recorte pedido: setor B3 exato, aproximado, alias de subsetor, ou trecho do subsetor."""
    import unicodedata
    norm = lambda s: re.sub(r"\s+", " ", unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().lower()).strip()
    cods = [i["cod"] for i in comp if i.get("setor") == setor]
    if cods:
        return setor, cods
    alvo = norm(setor)
    setores = sorted({i.get("setor") for i in comp if i.get("setor")})
    cand = [s for s in setores if norm(s) == alvo] or [s for s in setores if norm(s).startswith(alvo) or alvo.startswith(norm(s))] \
        or [s for s in setores if alvo in norm(s) or norm(s) in alvo]
    if cand:
        return cand[0], [i["cod"] for i in comp if i.get("setor") == cand[0]]
    trechos = SETOR_ALIAS.get(alvo) or [alvo]
    cods = [i["cod"] for i in comp if any(norm(t) in norm(i.get("subsetor")) or t == i["cod"] for t in trechos)]
    if not cods:
        raise ValueError(f"setor '{setor}' não existe; setores: {', '.join(setores)}")
    return setor, cods


def g_setor(setor: str) -> Path:
    from fontes import b3
    setor, cods = _cods_setor(setor, _comp())
    if len(cods) == 1:                             # recorte de um papel só (ex.: Bebidas = ABEV3): gráfico do papel
        return g_papel(cods[0])
    h = {d: v for d, v in _macro().get("hist", {}).get("Ibovespa", []) if v}
    series = {c: dict(b3.serie(c)) for c in cods}
    datas = sorted(d for d in h if d >= "2019-01-01")
    idx, base = [], None
    for d in datas:
        vals = [series[c][d] / series[c][min(series[c])] for c in cods if d in series[c] and series[c].get(min(series[c]))]
        if len(vals) >= max(2, len(cods) // 2):
            v = sum(vals) / len(vals)
            base = base or v; idx.append((d, v / base * 100))
    fig, ax = _fig(f"Setor {setor} (índice equiponderado dos papéis do Ibovespa) vs. Ibovespa, base 100", "B3 COTAHIST (fechamentos), Yahoo (^BVSP)")
    xs = [_dt(d) for d, _ in idx]; ys = [v for _, v in idx]
    ax.plot(xs, ys, color=COR[0], lw=1.7, label=f"{setor} ({len(cods)} papéis)"); _ultimo(ax, xs, ys, "{:.0f}", COR[0])
    b = h[idx[0][0]]; ys2 = [h[d] / b * 100 for d, _ in idx]
    ax.plot(xs, ys2, color=COR[5], lw=1.2, label="Ibovespa"); _ultimo(ax, xs, ys2, "{:.0f}", COR[5])
    ax.legend(loc="upper left")
    return _salva(fig, "setor_" + re.sub(r"\W+", "_", setor.lower()))


def _ultimo_csv(arq: Path, ticker: str, campo: str = "target") -> float | None:
    if not arq.exists():
        return None
    val = None
    with arq.open(encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            if row.get("ticker") == ticker and row.get(campo):
                try:
                    val = float(row[campo])
                except ValueError:
                    pass
    return val


BDR_GRAF = {"NU": "ROXO34", "XP": "XPBR31", "INTR": "INBR32", "V": "VISA34", "MA": "MSCD34", "VZ": "VERZ34"}


def g_papel(ticker: str) -> Path | None:
    from fontes import b3
    # 08/12/2026: NU (e as outras listadas lá fora) não têm série no COTAHIST -> usa o BDR; sem série, bloco vai sem gráfico
    ticker = BDR_GRAF.get(ticker, ticker)
    s = [p for p in b3.serie(ticker) if p[0] >= "2019-01-01"]
    if not s:
        return None
    fig, ax = _fig(f"{ticker}: fechamento (R$), preço-alvo do consenso e minha estimativa", "B3 COTAHIST (fechamento sem ajuste por proventos/desdobramentos); consenso (Bloomberg/Yahoo); estimativas/minhas.csv")
    xs = [_dt(d) for d, _ in s]; ys = [v for _, v in s]
    ax.plot(xs, ys, color=COR[0], lw=1.4, label="fechamento"); _ultimo(ax, xs, ys, "R$ {:.2f}", COR[0])
    for arq, nome, c in ((config.CONSENSO / "consenso.csv", "alvo consenso", COR[1]), (config.ESTIMATIVAS / "minhas.csv", "meu alvo", COR[2])):
        t = _ultimo_csv(arq, ticker)
        if t:
            ax.axhline(t, color=c, lw=1.2, ls="--", label=f"{nome} R$ {t:.2f}")
    ax.legend(loc="upper left")
    return _salva(fig, "papel_" + ticker.lower())


def g_papeis(tickers: list[str]) -> Path:
    from fontes import b3
    fig, ax = _fig("Papéis, base 100 em jan/2019", "B3 COTAHIST (fechamento sem ajuste por proventos/desdobramentos: saltos = eventos societários)")
    for tk, c in zip(tickers[:6], COR):
        s = [p for p in b3.serie(tk) if p[0] >= "2019-01-01"]
        if not s:
            continue
        xs = [_dt(d) for d, _ in s]; ys = [v / s[0][1] * 100 for _, v in s]
        ax.plot(xs, ys, color=c, lw=1.4, label=tk); _ultimo(ax, xs, ys, "{:.0f}", c)
    ax.legend(loc="upper left", ncol=3)
    return _salva(fig, "papeis_" + "_".join(t.lower() for t in tickers[:6]))


def grafico(spec) -> Path | None:
    """Renderiza o PNG de um bloco; spec = nome ou dict (ver docstring do módulo)."""
    if not spec:
        return None
    if isinstance(spec, str):
        fn = globals().get("g_" + spec)
        return fn() if fn else None
    t = spec.get("tipo")
    if t == "setor":
        return g_setor(spec["setor"])
    if t == "papel":
        return g_papel(spec["ticker"])
    if t == "papeis":
        return g_papeis(spec["tickers"])
    if t == "png":
        return Path(spec["arquivo"])
    return None


# ----------------------------------------------------------------------------------------------------- envio
def _html(digest: dict, pngs: dict, titulo: str = "Leitura do dia") -> str:
    def img(p):
        if not p or not Path(p).exists():
            return ""
        b64 = base64.b64encode(Path(p).read_bytes()).decode()
        return f'<img src="data:image/png;base64,{b64}" style="width:100%;max-width:1000px;display:block;margin:8px 0 14px">'
    blocos = "".join(f'<section><h2>{"🗣 " if b.get("opiniao") else ""}{b["titulo"]}</h2><p>{(b["texto"] + (b.get("_fontes") if "_fontes" in b else _fontes(b))).replace(chr(10), "<br>")}</p>{img(pngs.get(i))}</section>'
                     for i, b in enumerate(digest["blocos"]))
    lista = digest.get("_lista") or ""
    if lista:
        blocos += f'<section><p style="font-size:14px">{lista.replace(chr(10), "<br>")}</p></section>'
    return (f'<!doctype html><html lang="pt-BR"><head><meta charset="utf-8"><title>{titulo} {digest["data"]}</title>'
            '<style>body{font-family:"Segoe UI",system-ui,sans-serif;max-width:1040px;margin:24px auto;padding:0 16px;color:#222;line-height:1.45}'
            'h1{font-size:22px}h2{font-size:17px;margin:26px 0 6px}p{white-space:normal}section{border-top:1px solid #e5e5e5;padding-top:8px}</style></head>'
            f'<body><h1>{titulo} · {digest["data"]}</h1><p>{digest.get("cabecalho", "").replace(chr(10), "<br>")}</p>{blocos}'
            '<p style="color:#777;font-size:12px">Uso privado. Resumos próprios a partir dos relatórios do BTG Research, do Itaú BBA e do Bradesco BBI (Leitura) ou dos jornais assinados (Jornais); gráficos de dados primários.</p></body></html>')


def _bot() -> str | None:
    return BOT if telegram.disponivel(BOT) else None


def _itens_material() -> list[dict]:
    try:
        return json.loads(MATERIAL_JSON.read_text(encoding="utf-8")).get("itens", [])
    except Exception:
        return []


def _titulo(it: dict) -> str:
    import html
    return html.escape(f"[{it.get('fonte')}] {it.get('empresa', '')} — {it.get('titulo', '')}".strip())


def _fontes(b: dict) -> str:
    """Linha 'Fontes:' do bloco a partir dos ids dos relatórios usados (campo "ids" do digest)."""
    ids = {str(i) for i in (b.get("ids") or [])}
    its = [it for it in _itens_material() if str(it.get("id")) in ids] if ids else []
    return ("\n<i>Fontes:</i> " + "; ".join(_titulo(it)[:110] for it in its)) if its else ""


def _lista_relatorios(digest: dict) -> str:
    """Mensagem com TODOS os relatórios do período: usados na análise (✅), vistos sem entrar (▫️) e fora do escopo (⛔),
    por título, para o leitor conferir o que ficou de fora."""
    its = _itens_material()
    if not its:
        return ""
    usados = {str(i) for b in digest.get("blocos", []) for i in (b.get("ids") or [])}
    if not usados:
        usados = {str(it.get("id")) for it in its if it.get("destaque")}
    grupos: dict[str, list] = {"✅": [], "▫️": [], "⛔": []}
    for it in its:
        k = "✅" if str(it.get("id")) in usados else ("⛔" if it.get("fora") else "▫️")
        grupos[k].append(it)
    try:
        M = json.loads(MATERIAL_JSON.read_text(encoding="utf-8"))
        per = f"{M.get('desde', '')[5:]} → {M.get('ate', '')[5:]}"
    except Exception:
        per = ""
    linhas = [f"<b>Relatórios do período</b> ({per}): {len(its)} novos · ✅ {len(grupos['✅'])} na análise · "
              f"▫️ {len(grupos['▫️'])} vistos, sem entrar · ⛔ {len(grupos['⛔'])} fora do escopo"]
    for k, nome in (("✅", "Entraram na análise"), ("▫️", "Vistos, não entraram"), ("⛔", "Fora do escopo (LatAm ex-Brasil, renda fixa, diários sem a cobertura)")):
        if grupos[k]:
            linhas.append(f"\n<b>{nome}</b>")
            linhas += [f"{k} {_titulo(it)}" + (f" <i>({it.get('analista')})</i>" if it.get("analista") else "") for it in grupos[k]]
    return "\n".join(linhas)


def enviar(arq: str, sem_telegram: bool = False, sem_push: bool = False, catchup: str | None = None) -> dict:
    """catchup=<casa>: edição de catch-up (08/12/2026). Não anda o marcador da leitura regular; grava os ids em LIDOS."""
    digest = json.loads(Path(arq).read_text(encoding="utf-8"))
    if catchup:
        digest["edicao"], digest["casa"] = f"catch-up {catchup}", catchup
    digest.setdefault("data", date.today().isoformat())
    digest.setdefault("edicao", "manhã" if datetime.now().hour < 13 else "noite")   # duas edições por dia, arquivos separados
    ed = digest["edicao"]
    import unicodedata                         # "pré-abertura" -> "pre-abertura" no nome do arquivo (01/12/2026)
    ed_ascii = unicodedata.normalize("NFKD", ed).encode("ascii", "ignore").decode().lower()
    nome = f"{digest['data']}-{'manha' if ed.startswith('manh') else 'noite' if ed == 'noite' else re.sub(r'[^a-z0-9]+', '-', ed_ascii)}"
    # 30/11/2026: 2ª rodada no mesmo dia gravava por cima (a manhã das 06:26, com os 37 relatórios do fim de semana, sumiu
    # sob a das 08:48). Cada rodada lê relatórios diferentes (janela desde a última), então vira edição própria: -2, -3...
    base, k = nome, 2
    while (LEIT / f"{nome}.json").exists():
        nome, k = f"{base}-{k}", k + 1
    pngs, enviados, falhas = {}, 0, []
    if catchup:
        cab = (f"<b>Catch-up · {catchup} · {digest['data'][8:]}/{digest['data'][5:7]}</b>\n<i>A coleta do {catchup} falhou e voltou; "
               f"aqui só os relatórios dele que a leitura regular não leu.</i>\n{digest.get('cabecalho', '')}").strip()
    else:
        cab = f"<b>Leitura da {digest['edicao']} · {digest['data'][8:]}/{digest['data'][5:7]}</b>\n{digest.get('cabecalho', '')}".strip()
    if not sem_telegram and not telegram.enviar(cab, bot=_bot()):
        falhas.append("cabeçalho")
    lista = _lista_relatorios(digest); digest["_lista"] = lista
    if not sem_telegram and lista and not telegram.enviar(lista, silencioso=True, bot=_bot()):
        falhas.append("lista de relatórios")
    for i, b in enumerate(digest["blocos"]):
        try:
            p = grafico(b.get("grafico"))
        except Exception as e:
            p = None; falhas.append(f"gráfico {b.get('titulo')}: {str(e)[:80]}")
        pngs[i] = str(p) if p else None
        legenda = f"<b>{b['titulo']}</b>\n{b['texto']}" + _fontes(b)
        if sem_telegram:
            continue
        ok = telegram.enviar_foto(p, legenda, silencioso=True, bot=_bot()) if p else telegram.enviar(legenda, silencioso=True, bot=_bot())
        enviados += bool(ok)
        if not ok:
            falhas.append(f"{b['titulo']} ({telegram.ultimo_erro[:80]})")
    LEIT.mkdir(parents=True, exist_ok=True)
    (LEIT / f"{nome}.html").write_text(_html(digest, pngs), encoding="utf-8")
    (LEIT / f"{nome}.json").write_text(json.dumps(digest, ensure_ascii=False, indent=1), encoding="utf-8")
    if catchup:
        L, agora = _lidos(), datetime.now()
        L.update({_chave(it): agora.strftime("%Y-%m-%d %H:%M") for it in _itens_material()})
        corte = (agora - timedelta(days=10)).strftime("%Y-%m-%d")
        LIDOS.write_text(json.dumps({k: v for k, v in L.items() if v >= corte}, ensure_ascii=False, indent=1), encoding="utf-8")
    else:
        # 08/12/2026: o marcador vai até o FIM DA JANELA do material (com segundos), não até a hora do envio; antes, o que
        # chegava durante os minutos da leitura (modelo + envio) ficava atrás do marcador e nunca era lido
        try:
            ultima = json.loads(MATERIAL_JSON.read_text(encoding="utf-8")).get("ate") or ""
        except Exception:
            ultima = ""
        ESTADO.write_text(json.dumps({"ultima": ultima or datetime.now().strftime("%Y-%m-%d %H:%M:%S"), "data": digest["data"]}), encoding="utf-8")
        eua = [it for it in _itens_material() if it.get("eua")]
        if eua:               # bloco EUA saiu nesta edição: não volta na próxima manhã
            L, agora = _eua_lidos(), datetime.now()
            L.update({_chave(it): agora.strftime("%Y-%m-%d %H:%M") for it in eua})
            corte = (agora - timedelta(days=EUA_DIAS + 20)).strftime("%Y-%m-%d")
            EUA_LIDOS.write_text(json.dumps({k: v for k, v in L.items() if v >= corte}, ensure_ascii=False, indent=1), encoding="utf-8")
    push = "pulado"
    if not sem_push:
        def git(*a):
            return subprocess.run(["git", *a], cwd=str(RES), capture_output=True, text=True, timeout=180)
        git("add", "leituras")
        git("commit", "-q", "-m", f"leitura da {digest['edicao']} {digest['data']}")
        git("pull", "--rebase", "-q", "origin", "main")
        r = git("push", "-q", "origin", "main")
        push = "ok" if r.returncode == 0 else "falhou: " + r.stderr.strip()[:120]
    return {"bot": _bot() or "padrão", "blocos": len(digest["blocos"]), "enviados": enviados, "falhas": falhas, "html": str(LEIT / f"{nome}.html"), "push": push}


# ----------------------------------------------------------------------------------------------- jornais (Leitura da manhã)
# A rotina jornais-resumo-diario (tarefa do Windows, 06:00) só COLETA: state/coleta.json com todas as matérias lidas (texto
# integral). Aqui: material para a sessão Claude (sem teto de itens; colunas de opinião marcadas, não excluídas) e envio do
# digest escrito por ela, no mesmo formato da Leitura (blocos + gráficos de dado primário + lista de TUDO o que foi lido).
JORNAIS = config.RAIZ.parent / "jornais-resumo-diario"
JORNAIS_COLETA = JORNAIS / "state" / "coleta.json"
JORNAIS_MD = config.OUTPUT / "jornais_material.md"
JORNAL_CURTO = {"O Estado de S.Paulo": "Estadão", "Valor Econômico": "Valor", "O Globo": "Globo", "The Verge": "Verge"}
OPINIAO_RX = re.compile(r"/opiniao/|braziljournal\.com/opiniao-|/coluna|/colunas/|/blogs?/|/celso-ming/|/fabio-graner/|/rodrigo-da-silva/|/column/|/editorial", re.I)
FORA_RX = re.compile(r"/cultura/|/esporte|/play/|/novelas?/|/vida-boa/|/entertainment/|/educacao/|/rio/noticia|/eu-e/|/games/|/gadgets/|/receitas?/|/horoscopo", re.I)


def _itens_jornais() -> list[dict]:
    try:
        C = json.loads(JORNAIS_COLETA.read_text(encoding="utf-8"))
    except Exception:
        return []
    out = []
    for i, a in enumerate(C):
        u = a.get("url") or ""
        out.append({"id": i, "jornal": a.get("jornal") or "", "titulo": re.sub(r"\s+", " ", a.get("titulo") or "").strip(), "url": u,
                    "descricao": a.get("descricao") or "", "texto": a.get("texto") or "",
                    "opiniao": bool(OPINIAO_RX.search(u)), "fora": bool(FORA_RX.search(u))})
    return out


def montar_jornais(novos: bool = False) -> dict:
    """Material dos jornais do dia para a sessão Claude: TODAS as matérias coletadas, texto integral, colunas marcadas.
    novos=True (edição extra): só o que não entrou na edição da manhã (urls em output/jornais_vistos.json)."""
    its = _itens_jornais()
    if novos:
        vistos = _vistos_hoje()
        its = [it for it in its if it["url"] not in vistos]
    try:
        col = datetime.fromtimestamp(JORNAIS_COLETA.stat().st_mtime).strftime("%Y-%m-%d %H:%M")
    except Exception:
        col = "?"
    L = [f"# Jornais · coleta {col} · {len(its)} matérias{' NOVAS desde a edição da manhã' if novos else ''} (sem teto; colunas de opinião entram, marcadas)", ""]
    try:
        ag, prox = agenda(), agenda(dias=8)
        L += ["Agenda de hoje (BCB/IBGE/eleição): " + ("; ".join(ag) if ag else "nada marcado"),
              "Próximos 7 dias: " + ("; ".join(prox) if prox else "nada marcado"), ""]
    except Exception:
        pass
    for it in its:
        tag = " (OPINIÃO/COLUNA)" if it["opiniao"] else (" (provável fora do escopo)" if it["fora"] else "")
        L += [f"### [{it['id']}] {it['jornal']}{tag} | {it['titulo']}", f"URL: {it['url']}", f"Linha-fina: {it['descricao']}", "",
              re.sub(r"\s+", " ", it["texto"]).strip(), ""]
    JORNAIS_MD.write_text("\n".join(L), encoding="utf-8")
    por = {}
    for it in its:
        por[it["jornal"]] = por.get(it["jornal"], 0) + 1
    return {"coleta": col, "n": len(its), "novos": novos, "por_jornal": por, "opiniao": sum(it["opiniao"] for it in its), "material": str(JORNAIS_MD)}


def _link_jornal(it: dict, n: int = 95) -> str:
    import html
    t = it["titulo"][:n] + ("…" if len(it["titulo"]) > n else "")
    return f'<a href="{html.escape(it["url"], quote=True)}">[{JORNAL_CURTO.get(it["jornal"], it["jornal"])}] {html.escape(t)}</a>'


def _fontes_jornais(b: dict, its: list[dict]) -> str:
    ids = {str(i) for i in (b.get("ids") or [])}
    us = [it for it in its if str(it["id"]) in ids]
    return ("\n<i>Fontes:</i> " + " · ".join(_link_jornal(it, 70) for it in us)) if us else ""


def _lista_jornais(digest: dict, its: list[dict]) -> str:
    """Mensagem com TODAS as matérias lidas: na leitura (✅), vistas sem entrar (▫️), fora do escopo (⛔)."""
    if not its:
        return ""
    usados = {str(i) for b in digest.get("blocos", []) for i in (b.get("ids") or [])}
    fora = {str(i) for i in (digest.get("fora") or [])}
    g = {"✅": [], "▫️": [], "⛔": []}
    for it in its:
        k = "✅" if str(it["id"]) in usados else ("⛔" if (str(it["id"]) in fora or it["fora"]) else "▫️")
        g[k].append(it)
    L = [f"<b>Matérias do dia</b>: {len(its)} lidas · ✅ {len(g['✅'])} na leitura · ▫️ {len(g['▫️'])} vistas, sem entrar · ⛔ {len(g['⛔'])} fora do escopo"]
    for k, nome in (("✅", "Entraram na leitura"), ("▫️", "Vistas, não entraram"), ("⛔", "Fora do escopo (cultura, esporte, lazer, variedades)")):
        if g[k]:
            L.append(f"\n<b>{nome}</b>")
            L += [f"{k} {_link_jornal(it)}" + (" <i>(opinião)</i>" if it["opiniao"] else "") for it in g[k]]
    return "\n".join(L)


def enviar_jornais(arq: str, sem_telegram: bool = False, sem_push: bool = False) -> dict:
    """Envia o digest dos jornais (JSON escrito pela sessão Claude) pelo bot da Leitura e salva HTML/JSON em btg-research/leituras.
    Formato: {data, cabecalho, blocos:[{titulo, texto, grafico?, ids:[...], opiniao?:true}], fora:[ids]}."""
    its = _itens_jornais()
    digest = json.loads(Path(arq).read_text(encoding="utf-8"))
    digest.setdefault("data", date.today().isoformat())
    # edição extra (12h30, dia de evento) e complemento (08:48, o que saiu depois da edição das 05h): só o que é novo
    extra = digest.get("edicao") in ("evento", "complemento", "tarde")
    if extra:
        vistos = _vistos_hoje()
        its = [it for it in its if it["url"] not in vistos]
    nome = f"{digest['data']}-jornais" + (f"-{digest['edicao']}" if extra else "")
    pngs, enviados, falhas = {}, 0, []
    rot = {"evento": " · edição extra", "complemento": " · complemento", "tarde": " · tarde"}.get(digest.get("edicao"), "")
    cab = f"<b>Jornais · {digest['data'][8:]}/{digest['data'][5:7]}{rot}</b>\n{digest.get('cabecalho', '')}".strip()
    # 30/11/2026: a edição da manhã sai ~05:30; antes das 07h o cabeçalho vai sem som (os blocos já vão silenciosos)
    if not sem_telegram and not telegram.enviar(cab, silencioso=datetime.now().hour < 7, bot=_bot()):
        falhas.append("cabeçalho")
    for i, b in enumerate(digest["blocos"]):
        try:
            p = grafico(b.get("grafico"))
        except Exception as e:
            p = None; falhas.append(f"gráfico {b.get('titulo')}: {str(e)[:80]}")
        pngs[i] = str(p) if p else None
        pref = "🗣 " if b.get("opiniao") else ""
        legenda = f"<b>{pref}{b['titulo']}</b>\n{b['texto']}" + _fontes_jornais(b, its)
        if sem_telegram:
            continue
        ok = telegram.enviar_foto(p, legenda, silencioso=True, bot=_bot()) if p else telegram.enviar(legenda, silencioso=True, bot=_bot())
        enviados += bool(ok)
        if not ok:
            falhas.append(f"{b['titulo']} ({telegram.ultimo_erro[:80]})")
    lista = _lista_jornais(digest, its); digest["_lista"] = lista
    if not sem_telegram and lista and not telegram.enviar(lista, silencioso=True, bot=_bot()):
        falhas.append("lista de matérias")
    for b in digest["blocos"]:
        b["_fontes"] = _fontes_jornais(b, its)
    LEIT.mkdir(parents=True, exist_ok=True)
    try:                                               # registra o que esta edição leu (a edição extra do dia só pega o resto)
        ja = _vistos_hoje()
        VISTOS.write_text(json.dumps({"data": digest["data"], "urls": sorted(ja | {it["url"] for it in its})}), encoding="utf-8")
    except Exception:
        pass
    (LEIT / f"{nome}.html").write_text(_html(digest, pngs, titulo="Jornais"), encoding="utf-8")
    (LEIT / f"{nome}.json").write_text(json.dumps(digest, ensure_ascii=False, indent=1), encoding="utf-8")
    push = "pulado"
    if not sem_push:
        def git(*a):
            return subprocess.run(["git", *a], cwd=str(RES), capture_output=True, text=True, timeout=180)
        git("add", "leituras")
        git("commit", "-q", "-m", f"jornais {digest['data']}")
        git("pull", "--rebase", "-q", "origin", "main")
        r = git("push", "-q", "origin", "main")
        push = "ok" if r.returncode == 0 else "falhou: " + r.stderr.strip()[:120]
    return {"bot": _bot() or "padrão", "blocos": len(digest["blocos"]), "enviados": enviados, "falhas": falhas, "html": str(LEIT / f"{nome}.html"), "push": push}


# ----------------------------------------------------------------------------------- jornais: edição extra em dia de evento
CALENDARIO = config.DATA / "calendario_eventos.json"     # {"2026-10-05": "resultado do 1º turno", ...} (manual)
VISTOS = config.OUTPUT / "jornais_vistos.json"             # urls já lidas na edição da manhã do dia: {"data": ..., "urls": [...]}


def evento_hoje() -> dict:
    """Há evento que justifique a edição extra (12h30)? IPCA ou IPCA-15 publicados hoje (ponto novo no SGS 433/7478) ou data
    marcada em data/calendario_eventos.json. Copom/FOMC/eleição saem à noite: a edição da manhã seguinte cobre."""
    from fontes import bcb
    hoje = date.today().isoformat()
    ev = []
    try:
        cal = json.loads(CALENDARIO.read_text(encoding="utf-8")) if CALENDARIO.exists() else {}
        extra = cal.get("extra") or {k: v for k, v in cal.items() if not k.startswith("_")}
        if extra.get(hoje):
            ev.append(extra[hoje])
    except Exception:
        pass
    try:
        for e in atualiza_calendario_bcb().get("eventos", []):
            if e["data"] == hoje and e["lista"] in BCB_EXTRA:
                ev.append(e["evento"] + (f" ({e['hora']})" if e["hora"] else ""))
    except Exception:
        pass
    for cod, nome in ((433, "IPCA"), (7478, "IPCA-15")):
        try:
            s = bcb.sgs(cod, (date.today() - timedelta(days=45)).isoformat())
        except Exception:
            s = []
        if s and s[-1][0][:7] == hoje[:7]:      # série mensal: o ponto do mês anterior aparece no dia da divulgação
            # SGS não traz a data de divulgação; só conta se o ponto ainda não existia no macro.json do build anterior
            ant = ((_macro().get("sgs", {}).get(str(cod)) or {}).get("serie") or [])
            if not ant or ant[-1][0] < s[-1][0]:
                ev.append(f"{nome} de {s[-1][0][:7]} divulgado")
    return {"data": hoje, "evento": "; ".join(ev) if ev else None, "agenda": agenda(), "proximos_7d": agenda(dias=8)}




# ---------------------------------------------------------------------------------------------- calendário do BCB
CAL_BCB = config.DATA / "calendario_bcb.json"
BCB_API = "https://www.bcb.gov.br/api/servico/sitebcb/calendario/anual?inicioAgenda=%27{a}%27&fimAgenda=%27{b}%27&lista={l}"
BCB_LISTAS = ["Reuniões do Copom", "Atas e Comunicados do Copom", "Relatório de Política Monetária", "Focus",
              "Estatísticas monetárias e de crédito", "Estatísticas fiscais", "Estatísticas do setor externo",
              "Índice de atividade econômica (IBC-Br)", "Índice de Commodities – Brasil (IC-Br)",
              "Relatório de Estabilidade Financeira", "Reuniões do Comef", "Atas e Comunicados do Comef", "Reuniões do CMN e COMOC"]
# notas das 8h30 que a coleta das 6h não alcança: disparam a edição extra das 12h33 (as demais só entram na agenda)
BCB_EXTRA = {"Estatísticas monetárias e de crédito", "Estatísticas fiscais", "Índice de atividade econômica (IBC-Br)", "Relatório de Estabilidade Financeira"}


def atualiza_calendario_bcb(forcar: bool = False) -> dict:
    """Copom (dias de reunião), atas, Relatório de Política Monetária e Focus dos próximos 15 meses, pela API pública que a
    própria página do BCB usa (www.bcb.gov.br responde; api.bcb.gov.br não resolve nesta rede). Cache de 7 dias."""
    import urllib.request, urllib.parse
    try:
        C = json.loads(CAL_BCB.read_text(encoding="utf-8")) if CAL_BCB.exists() else {}
    except Exception:
        C = {}
    if not forcar and C.get("atualizado") and (date.today() - date.fromisoformat(C["atualizado"][:10])).days < 7:
        return C
    a, b = date.today().isoformat(), (date.today() + timedelta(days=456)).isoformat()
    ev = []
    for l in BCB_LISTAS:
        try:
            req = urllib.request.Request(BCB_API.format(a=a, b=b, l=urllib.parse.quote(l)), headers={"User-Agent": "Mozilla/5.0", "accept": "application/json"})
            J = json.loads(urllib.request.urlopen(req, timeout=30).read().decode("utf-8"))
        except Exception as e:
            print(f"  calendário BCB {l}: {e}", file=sys.stderr)
            continue
        for e in J.get("conteudo") or []:
            d = (e.get("dataEvento") or "")[:10]
            if not d:
                continue
            h = (e.get("dataEvento") or "")[11:16]
            hora = "" if e.get("diaInteiro") == "Sim" or h in ("03:00", "00:00") else f"{(int(h[:2]) - 3) % 24:02d}:{h[3:]}"   # UTC -> Brasília
            nome = e.get("evento") or l
            if l == "Reuniões do Copom":
                nome = "Copom (1º dia)" if not any(x["data"] == (date.fromisoformat(d) - timedelta(days=1)).isoformat() and x["lista"] == l for x in ev) else "Copom: decisão (18h30)"
            ev.append({"data": d, "hora": hora, "evento": nome, "lista": l})
    if ev:
        C = {"atualizado": datetime.now().strftime("%Y-%m-%d %H:%M"), "fonte": "www.bcb.gov.br/api/servico/sitebcb/calendario/anual", "eventos": sorted(ev, key=lambda x: (x["data"], x["hora"]))}
        CAL_BCB.write_text(json.dumps(C, ensure_ascii=False, indent=1), encoding="utf-8")
    return C


def agenda(d: str | None = None, dias: int = 1) -> list[str]:
    """Eventos do dia d (ou de hoje) e dos próximos `dias`-1 dias: BCB (cache) + calendário manual (IBGE, eleição)."""
    d0 = date.fromisoformat(d) if d else date.today()
    ds = {(d0 + timedelta(days=i)).isoformat() for i in range(dias)}
    out = []
    try:
        for e in atualiza_calendario_bcb().get("eventos", []):
            if e["data"] in ds:
                out.append(f"{e['data'][8:]}/{e['data'][5:7]} {e['evento']}" + (f" ({e['hora']})" if e["hora"] else ""))
    except Exception:
        pass
    try:
        cal = json.loads(CALENDARIO.read_text(encoding="utf-8")) if CALENDARIO.exists() else {}
        for k, v in (cal.get("extra") or {}).items():
            if k in ds:
                out.append(f"{k[8:]}/{k[5:7]} {v}")
    except Exception:
        pass
    return sorted(set(out))



def _vistos_hoje() -> set:
    try:
        v = json.loads(VISTOS.read_text(encoding="utf-8"))
        return set(v.get("urls") or []) if v.get("data") == date.today().isoformat() else set()
    except Exception:
        return set()


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    a = sys.argv[1:]
    if "--montar" in a:
        i = a.index("--montar")
        desde = a[i + 1] if len(a) > i + 1 and not a[i + 1].startswith("--") else None
        r = montar(desde)
        print(json.dumps(r, ensure_ascii=False)); print("material:", MATERIAL_MD)
    elif "--enviar" in a:
        r = enviar(a[a.index("--enviar") + 1], sem_telegram="--sem-telegram" in a, sem_push="--sem-push" in a)
        print(json.dumps(r, ensure_ascii=False))
    elif "--montar-jornais" in a:
        print(json.dumps(montar_jornais(novos="--novos" in a), ensure_ascii=False))
    elif "--evento-hoje" in a:
        print(json.dumps(evento_hoje(), ensure_ascii=False))
    elif "--calendario-bcb" in a:
        C = atualiza_calendario_bcb(forcar=True)
        print(json.dumps({"atualizado": C.get("atualizado"), "eventos": len(C.get("eventos", [])), "proximos": agenda(dias=60)}, ensure_ascii=False))
    elif "--enviar-jornais" in a:
        r = enviar_jornais(a[a.index("--enviar-jornais") + 1], sem_telegram="--sem-telegram" in a, sem_push="--sem-push" in a)
        print(json.dumps(r, ensure_ascii=False))
    elif "--grafico" in a:
        nome = a[a.index("--grafico") + 1]
        spec = json.loads(nome) if nome.startswith("{") else nome
        print(grafico(spec))
    else:
        print(__doc__)
