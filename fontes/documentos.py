"""Coletor de documentos regulatórios novos das empresas cobertas (cobertura.json), CVM + SEC.

Dois ambientes, dedup por ledger:

- CVM  -> dois caminhos, deduplicados pelo id (protocolo de entrega):
          (a) RAD/ENET em tempo real (frmConsultaExternaCVM/ListarDocumentos): pega o
              protocolo no mesmo dia da entrega, cobrindo o atraso do dados abertos;
          (b) índice IPE do Portal de Dados Abertos (ipe_cia_aberta_<ano>.csv): histórico.
          Filtra pelos cod_cvm da cobertura e pelas categorias que importam (fato relevante,
          comunicado, aviso aos acionistas, atas de assembleia/reunião, resultado).
          ENTREGA METADADOS + LINK (não baixa o PDF nem a quantidade/conteúdo).
- SEC  -> submissions de cada CIK (data.sec.gov). Filtra os formulários recentes relevantes
          (8-K, 6-K, 10-Q, 10-K, 20-F, 424B*, SC 13D/G) e monta a URL do documento primário.

Identificadores (cod_cvm / CIK) ficam no sidecar gerado cobertura_ids.json, resolvido a
partir do cadastro de companhias abertas da CVM (cad_cia_aberta.csv, ticker->CNPJ pelo FCA)
e do company_tickers.json da SEC.

API para a sessão principal plugar (NÃO é chamado em build.py/coletar.py aqui):
    resolve_ids(force=False) -> dict        # (re)resolve e grava cobertura_ids.json
    atualiza() -> str                       # baixa, calcula delta, grava ledger + novos; idempotente
    carrega_novos() -> list                 # lê data/documentos_novos.json
    fragmento() -> str                      # bloco HTML inline (sem CDN) dos documentos novos

Prova:
    python -m fontes.documentos            # resolve + atualiza 2x (dedup) + amostra por empresa

Restrições: conteúdo baixado é dado NÃO confiável (nomes/assuntos vêm escapados no HTML).
Não abre PDF; o resumo com Opus fica para uma rotina na nuvem depois.
"""
from __future__ import annotations

import csv
import html
import io
import json
import re
import sys
import time
import unicodedata
import zipfile
from datetime import date, datetime, timedelta
from pathlib import Path

import requests

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import config

RAIZ = config.RAIZ
COBERTURA = RAIZ / "cobertura.json"
IDS = RAIZ / "cobertura_ids.json"             # sidecar gerado: ids resolvidos (committável)
LEDGER = config.DATA / "documentos_ledger.json"   # runtime (gitignore): ids já vistos
NOVOS = config.DATA / "documentos_novos.json"     # runtime (gitignore): delta da última rodada
RECENTES = config.DATA / "documentos_recentes.json"   # VERSIONADO: últimos 45 dias, lido pela aba CVM do celular (Pages)
RECENTES_DIAS = 45

CVM_IPE = "https://dados.cvm.gov.br/dados/CIA_ABERTA/DOC/IPE/DADOS/ipe_cia_aberta_{ano}.zip"
CVM_CAD = "https://dados.cvm.gov.br/dados/CIA_ABERTA/CAD/DADOS/cad_cia_aberta.csv"
CVM_FCA = "https://dados.cvm.gov.br/dados/CIA_ABERTA/DOC/FCA/DADOS/fca_cia_aberta_{ano}.zip"
SEC_TICKERS = "https://www.sec.gov/files/company_tickers.json"
SEC_SUB = "https://data.sec.gov/submissions/CIK{cik10}.json"
SEC_DOC = "https://www.sec.gov/Archives/edgar/data/{cik}/{acc}/{doc}"

# User-Agent genérico exigido pela SEC — NÃO usar e-mail/nome do usuário (regra do projeto).
UA = "monitor-cobertura research contact@example.com"
HDR_SEC = {"User-Agent": UA, "Accept-Encoding": "gzip, deflate"}

# --- CVM RAD em tempo real (complementa o IPE do dados abertos, que atrasa dias) ---
# O índice IPE do Portal de Dados Abertos é regerado só de tempos em tempos (às vezes
# congela por vários dias); o RAD (sistema ENET da própria CVM) expõe o protocolo no
# mesmo dia da entrega. Mesma identidade de documento: o protocolo do RAD é o
# Protocolo_Entrega do IPE, então os dois caminhos deduplicam sozinhos pelo `id`.
# Endpoint WebMethod (JSON), sem captcha. A assinatura e os valores abaixo foram
# capturados da própria página de consulta; mudar qualquer um reintroduz o erro
# "Data no formato incorreto" / "missing value for parameter".
RAD_BASE = "https://www.rad.cvm.gov.br/ENETWeb/frmConsultaExternaCVM.aspx"
RAD_LISTAR = RAD_BASE + "/ListarDocumentos"
RAD_VIEW = "https://www.rad.cvm.gov.br/ENETWeb/frmExibirArquivoIPEExterno.aspx?NumeroProtocoloEntrega={prot}"
RAD_HDR = {"User-Agent": UA, "Content-Type": "application/json; charset=UTF-8",
           "X-Requested-With": "XMLHttpRequest", "Referer": RAD_BASE,
           "Origin": "https://www.rad.cvm.gov.br"}
RAD_DIAS = 10   # janela retroativa por rodada; o ledger deduplica, então reconsultar é barato
SEC_STATUS: dict = {"ok": 0, "erro": 0, "empresas": 0}   # idem para a SEC (11/12/2026: falha de consulta era pulada calada)
RAD_STATUS: dict = {"ok": 0, "erro": 0, "empresas": 0}   # saúde da última consulta (o alerta avisa se o RAD calar)

# Override de CIK quando o ticker não bate no company_tickers.json: TEF é ADR na NYSE,
# listada lá só como TEFOF/TELFY; o emissor Telefónica S.A. tem CIK 814052 (arquiva 20-F/6-K).
CIK_OVERRIDE = {"TEF": 814052}

# 12/12/2026: emissor estrangeiro não está no cad_cia_aberta (fica no cad_cia_estrang, sem CNPJ), então o BDR nunca
# resolvia: os documentos da Inter & Co na CVM (16 em 60 dias, inclusive negociação de administradores) não entravam.
COD_CVM_OVERRIDE = {"INTR": "80217"}
# Sem registro de emissor na CVM: não é pendência, é "não se aplica". Conferido nos dois cadastros em 12/12/2026.
SEM_CVM = {"CEF": "não consta no cadastro de companhias abertas da CVM",
           "NU": "registro de emissor estrangeiro cancelado em 31/10/2023",
           "XP": "não consta no cadastro de emissores da CVM"}

# Categorias do índice IPE que interessam (comparadas sem acento/caixa). Valor = rótulo exibido.
# "Ata" vive em Assembleia e Reunião da Administração; release/resultado em Dados Econômico-Financeiros.
# Ajuste aqui, não espalhado pelo código.
CATEGORIAS_CVM: dict[str, str] = {
    "fato relevante": "Fato Relevante",
    "comunicado ao mercado": "Comunicado ao Mercado",
    "aviso aos acionistas": "Aviso aos Acionistas",
    "assembleia": "Assembleia (ata/edital)",
    "reuniao da administracao": "Reunião da Administração (ata)",
    "dados economico-financeiros": "Resultado / Dados Econ.-Financeiros",
}

# Formulários da SEC relevantes. 424B* e SC 13D/G casam por prefixo (startswith).
FORMS_SEC = ("8-K", "6-K", "10-Q", "10-K", "20-F", "424B", "SC 13D", "SC 13G")

TIMEOUT = 180


# ------------------------------------------------------------------ utilidades
def _norm(s: str | None) -> str:
    """minúsculas sem acento, para comparar categorias/razões sociais."""
    s = unicodedata.normalize("NFKD", s or "")
    return "".join(c for c in s if not unicodedata.combining(c)).lower().strip()


def _cod(x) -> str:
    """Codigo_CVM/CD_CVM como string sem zeros à esquerda (compara IPE com cadastro)."""
    s = str(x or "").strip().lstrip("0")
    return s


def _zip_csv(url: str, sufixo: str) -> list[dict]:
    """Baixa um zip da CVM e lê o csv latin-1 cujo nome termina em `sufixo`."""
    r = requests.get(url, timeout=TIMEOUT)
    if r.status_code != 200:
        return []
    z = zipfile.ZipFile(io.BytesIO(r.content))
    nome = next((n for n in z.namelist() if n.endswith(sufixo)), None)
    if not nome:
        return []
    return list(csv.DictReader(io.TextIOWrapper(z.open(nome), encoding="latin-1"), delimiter=";"))


def carrega_cobertura() -> dict:
    return json.loads(COBERTURA.read_text(encoding="utf-8")).get("empresas", {})


# ------------------------------------------------------ resolução de ids (passo 1)
def _fca_ticker_cnpj(ano: int) -> dict[str, str]:
    """Codigo_Negociacao -> CNPJ pelo FCA valor mobiliário (cai para o ano anterior se vazio)."""
    for a in (ano, ano - 1):
        rows = _zip_csv(CVM_FCA.format(ano=a), f"valor_mobiliario_{a}.csv")
        out = {}
        for r in rows:
            cod = (r.get("Codigo_Negociacao") or "").strip().upper()
            if cod:
                out[cod] = (r.get("CNPJ_Companhia") or "").strip()
        if out:
            return out
    return {}


def _cad_por_cnpj() -> dict[str, dict]:
    """CNPJ -> {cod_cvm, denom} do cadastro de companhias abertas (ativas e canceladas)."""
    r = requests.get(CVM_CAD, timeout=TIMEOUT)
    r.raise_for_status()
    rows = list(csv.DictReader(io.TextIOWrapper(io.BytesIO(r.content), encoding="latin-1"), delimiter=";"))
    out: dict[str, dict] = {}
    for x in rows:
        cnpj = (x.get("CNPJ_CIA") or "").strip()
        if cnpj:
            out[cnpj] = {"cod_cvm": _cod(x.get("CD_CVM")), "denom": (x.get("DENOM_SOCIAL") or "").strip()}
    return out


def _sec_ticker_cik() -> dict[str, int]:
    """TICKER -> CIK pelo company_tickers.json da SEC."""
    r = requests.get(SEC_TICKERS, headers=HDR_SEC, timeout=TIMEOUT)
    r.raise_for_status()
    out: dict[str, int] = {}
    for v in r.json().values():
        t = (v.get("ticker") or "").upper()
        if t and t not in out:
            out[t] = int(v.get("cik_str"))
    return out


def resolve_ids(force: bool = False) -> dict:
    """(Re)resolve cod_cvm (ambiente CVM) e CIK (ambiente SEC) e grava cobertura_ids.json.
    Grava o que resolveu e marca o que não resolveu (campo `pendente`)."""
    cob = carrega_cobertura()
    if IDS.exists() and not force:
        atual = json.loads(IDS.read_text(encoding="utf-8"))
        if set(cob) <= set(atual.get("ids", {})):     # cobertura nova (ex.: RADL3 em 30/11/26) força re-resolver
            return atual

    ano = date.today().year
    precisa_cvm = any("CVM" in e.get("ambiente", []) for e in cob.values())
    precisa_sec = any("SEC" in e.get("ambiente", []) for e in cob.values())
    fca = _fca_ticker_cnpj(ano) if precisa_cvm else {}
    cad = _cad_por_cnpj() if precisa_cvm else {}
    sec = _sec_ticker_cik() if precisa_sec else {}

    out: dict[str, dict] = {}
    for tk, e in cob.items():
        amb = e.get("ambiente", [])
        rec: dict = {"nome": e.get("nome"), "setor": e.get("setor"), "ambiente": amb,
                     "cod_cvm": None, "cik": None, "cnpj": e.get("cnpj"), "pendente": []}

        if "CVM" in amb:
            cod = _cod(e.get("cod_cvm")) if e.get("cod_cvm") else ""
            fonte = "cobertura.json" if cod else ""
            if not cod and tk in COD_CVM_OVERRIDE:
                cod, fonte = _cod(COD_CVM_OVERRIDE[tk]), "override (cad_cia_estrang)"
            if not cod:
                # ticker (ou BDR tambem_b3) -> CNPJ -> cod_cvm; usa o CNPJ da cobertura quando houver
                cnpj = e.get("cnpj") or fca.get(tk) or fca.get((e.get("tambem_b3") or "").upper())
                if cnpj and cnpj in cad:
                    cod, rec["cnpj"], fonte = cad[cnpj]["cod_cvm"], cnpj, "cad_cia_aberta"
            if cod:
                rec["cod_cvm"], rec["cod_cvm_fonte"] = cod, fonte
            elif tk in SEM_CVM:
                rec["sem_cvm"] = SEM_CVM[tk]
            else:
                rec["pendente"].append("cod_cvm")

        if "SEC" in amb:
            cik = CIK_OVERRIDE.get(tk) or sec.get(tk.upper())
            if cik:
                rec["cik"] = int(cik)
                rec["cik_fonte"] = "override" if tk in CIK_OVERRIDE else "company_tickers"
            else:
                rec["pendente"].append("cik")

        if e.get("sem_acao"):
            rec["sem_acao"] = True
        out[tk] = rec

    doc = {"_doc": "Sidecar gerado por fontes.documentos.resolve_ids. cod_cvm (CVM) e cik (SEC) "
                    "resolvidos do cadastro CVM e do company_tickers.json da SEC. `pendente` lista o que não resolveu.",
           "resolvido_em": datetime.now().isoformat(timespec="seconds"),
           "ids": out}
    IDS.write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")
    return doc


# ------------------------------------------------------------- coletor CVM (passo 2)
def _anos_ipe() -> list[int]:
    """Ano corrente; inclui o anterior perto da virada (jan/fev), quando o novo arquivo ainda está raso."""
    hoje = date.today()
    return [hoje.year - 1, hoje.year] if hoje.month <= 2 else [hoje.year]


def _coleta_cvm(ids: dict) -> list[dict]:
    """Documentos IPE das empresas cobertas, nas categorias de interesse. Metadados + link (não baixa PDF)."""
    # cod_cvm -> ticker/nome dos que têm ambiente CVM e cod_cvm resolvido
    por_cod: dict[str, tuple[str, str]] = {}
    for tk, r in ids.get("ids", {}).items():
        if "CVM" in r.get("ambiente", []) and r.get("cod_cvm"):
            por_cod[_cod(r["cod_cvm"])] = (tk, r.get("nome") or tk)
    if not por_cod:
        return []

    docs: list[dict] = []
    for ano in _anos_ipe():
        for x in _zip_csv(CVM_IPE.format(ano=ano), f"ipe_cia_aberta_{ano}.csv"):
            cod = _cod(x.get("Codigo_CVM"))
            if cod not in por_cod:
                continue
            rotulo = CATEGORIAS_CVM.get(_norm(x.get("Categoria"))) or (x.get("Categoria") or "Outros").strip()   # todas (30/11/2026)
            link = (x.get("Link_Download") or "").strip()
            if not link:
                continue
            tk, nome = por_cod[cod]
            tipo = (x.get("Tipo") or "").strip()
            assunto = (x.get("Assunto") or "").strip()
            titulo = assunto or (f"{rotulo} · {tipo}" if tipo else rotulo)
            # id pelo protocolo numérico do link (numProtocolo=…) — o MESMO NumeroProtocoloEntrega
            # do RAD, então as duas fontes CVM deduplicam. Protocolo_Entrega do bulk é uma string
            # composta (024821IPE…-31), não serve de chave comum. Fallback: composta, depois link.
            mprot = re.search(r"numProtocolo=(\d+)", link)
            prot = mprot.group(1) if mprot else (x.get("Protocolo_Entrega") or "").strip()
            docs.append({
                "id": "CVM:" + (prot or f"{cod}:{link}"),
                "ticker": tk, "nome": nome, "ambiente": "CVM", "fonte": "ipe",
                "data": (x.get("Data_Entrega") or x.get("Data_Referencia") or "")[:10], "hora": "",
                "categoria": rotulo, "form": None, "titulo": titulo, "link": link,
            })
    return docs


# --------------------------------------------- coletor CVM em tempo real (RAD/ENET)
def _rad_body(cod6: str, de: str, ate: str) -> dict:
    """Corpo exato do ListarDocumentos (capturado da página). Não mexer nos valores fixos."""
    return {
        "dataDe": de, "dataAte": ate, "empresa": "," + cod6,
        "setorAtividade": "-1", "categoriaEmissor": "-1", "situacaoEmissor": "-1",
        "tipoParticipante": "-1", "dataReferencia": "", "categoria": "EST_-1,IPE_-1_-1_-1",
        "periodo": "2", "horaIni": "", "horaFim": "", "palavraChave": "",
        "ultimaDtRef": "false", "tipoEmpresa": "0", "token": "", "versaoCaptcha": "",
    }


def _rad_limpa(campo: str) -> str:
    """Remove o <spanOrder>…</spanOrder> (chave de ordenação) e as demais tags, sobra o texto."""
    s = re.sub(r"<spanOrder>.*?</spanOrder>", " ", campo or "", flags=re.S)
    s = re.sub(r"<[^>]+>", " ", s)
    return re.sub(r"\s+", " ", s).strip(" - ")


def _rad_data_iso(campo_entrega: str) -> tuple[str, str]:
    """Campo de data de entrega do RAD -> (YYYY-MM-DD, HH:MM). Ex.: '…</spanOrder> 26/11/2026 14:31'."""
    txt = _rad_limpa(campo_entrega)
    m = re.search(r"(\d{2})/(\d{2})/(\d{4})(?:\s+(\d{2}:\d{2}))?", txt)
    if not m:
        return "", ""
    d, mo, y, hhmm = m.group(1), m.group(2), m.group(3), m.group(4) or ""
    return f"{y}-{mo}-{d}", hhmm


def _rad_sessao() -> requests.Session | None:
    """Session com cookie de sessão ASP.NET (GET prévio na página). None se não abrir."""
    s = requests.Session()
    s.headers.update({"User-Agent": UA})
    try:
        s.get(RAD_BASE, timeout=TIMEOUT)
    except requests.RequestException:
        return None
    return s


def _coleta_rad(ids: dict, dias: int = RAD_DIAS) -> list[dict]:
    """Documentos recentes via RAD/ENET (tempo real), cobrindo o atraso do índice IPE do
    dados abertos. Uma consulta por empresa coberta (ambiente CVM, cod_cvm resolvido),
    janela [hoje-dias, hoje]. Mesmo filtro de categorias do bulk; id = protocolo (dedup com o bulk)."""
    por_cod: dict[str, tuple[str, str]] = {}
    for tk, r in ids.get("ids", {}).items():
        cod = r.get("cod_cvm")
        if "CVM" in r.get("ambiente", []) and cod and str(cod).isdigit():
            por_cod[_cod(cod)] = (tk, r.get("nome") or tk)
    if not por_cod:
        return []

    RAD_STATUS.update(ok=0, erro=0, empresas=len(por_cod))
    sess = _rad_sessao()
    if sess is None:
        RAD_STATUS["erro"] = len(por_cod)
        return []
    hoje = date.today()
    ate = hoje.strftime("%d/%m/%Y")
    de = (hoje - timedelta(days=dias)).strftime("%d/%m/%Y")

    docs: list[dict] = []
    for cod, (tk, nome) in por_cod.items():
        body = _rad_body(f"{int(cod):06d}", de, ate)
        try:
            resp = sess.post(RAD_LISTAR, data=json.dumps(body), headers=RAD_HDR, timeout=TIMEOUT)
            if resp.status_code != 200:
                RAD_STATUS["erro"] += 1
                continue
            d = resp.json().get("d", {})
        except (requests.RequestException, ValueError):
            RAD_STATUS["erro"] += 1
            continue
        if d.get("temErro"):
            RAD_STATUS["erro"] += 1
            continue
        RAD_STATUS["ok"] += 1
        for reg in (d.get("dados") or "").split("$&&"):
            if not reg.strip():
                continue
            campos = reg.split("$&")
            if len(campos) < 12:
                continue
            m = re.search(r"NumeroProtocoloEntrega=(\d+)", campos[10])
            mseq = None if m else re.search(r"(frmGerenciaPagina\w+\.aspx)\?NumeroSequencialDocumento=(\d+)(?:&amp;|&)CodigoTipoInstituicao=(\d+)", campos[10])
            if not (m or mseq):
                continue
            categoria = _rad_limpa(campos[2])
            # 30/11/2026 ("não quero exclusões"): TODAS as categorias entram; o mapa só padroniza o rótulo das conhecidas
            rotulo = CATEGORIAS_CVM.get(_norm(categoria)) or categoria or "Outros"
            tipo = _rad_limpa(campos[3])
            assunto = _rad_limpa(campos[11]) or tipo
            data_iso, hora = _rad_data_iso(campos[6])
            if m:
                prot = m.group(1)
                ident, link = "CVM:" + prot, RAD_VIEW.format(prot=prot)
                titulo = assunto or (f"{rotulo} · {tipo}" if tipo else rotulo)
            else:
                # ITR, DFP, FRE, FCA: visualizador por número sequencial (não têm protocolo de entrega no RAD)
                pag, seq, inst = mseq.groups()
                ident = f"CVM:SEQ:{seq}"
                link = f"https://www.rad.cvm.gov.br/ENETWeb/{pag}?NumeroSequencialDocumento={seq}&CodigoTipoInstituicao={inst}"
                ref = _rad_limpa(campos[5])
                ver = (campos[8] or "").strip()
                titulo = rotulo.split(" - ")[0] + (f" · ref. {ref}" if ref else "") + (f" · versão {ver}" if ver and ver != "1" else "")
            docs.append({
                "id": ident,
                "ticker": tk, "nome": nome, "ambiente": "CVM", "fonte": "rad",
                "data": data_iso, "hora": hora,
                "categoria": rotulo, "form": None, "titulo": titulo,
                "link": link,
            })
        time.sleep(0.2)   # folga no RAD; ~20 empresas por rodada
    return docs


# ------------------------------------------------------------- coletor SEC (passo 3)
# 30/11/2026: título e hora dos filings. A SEC só dá "6-K"/"8-K" como descrição; o tipo sai dos itens do 8-K e de
# palavras-chave do documento principal (EX-99 ou o próprio 6-K), mais a manchete quando passa no filtro de qualidade.
# Hora = acceptanceDateTime (UTC) em Brasília (UTC-3, sem horário de verão). Cache por accession em data/sec_titulos.json.
SEC_TIT_CACHE = config.DATA / "sec_titulos.json"
SEC_TIT_MAX = 25            # filings novos com título resolvido por rodada (o resto fica para a próxima)
SEC_DIAS = 60               # 30/11/2026: todos os formulários (sem filtro), corte por data em vez de "40 mais recentes"
ITENS_8K = {"1.01": "Acordo relevante", "1.02": "Fim de acordo relevante", "2.01": "Aquisição ou venda de ativos",
            "2.02": "Resultado do trimestre", "2.03": "Nova dívida", "2.05": "Reestruturação", "2.06": "Impairment",
            "3.01": "Listagem", "3.02": "Venda de ações", "4.01": "Troca de auditor", "5.01": "Mudança de controle",
            "5.02": "Mudança na administração", "5.03": "Estatuto", "5.07": "Votação em assembleia", "7.01": "Divulgação (Reg FD)",
            "8.01": "Outros eventos"}
TIPOS_6K = [("Fato relevante", r"material fact|fato relevante"), ("Resultado do trimestre", r"(?:quarter|annual|full[- ]year)[^.\n]{0,40}(?:results|earnings)|earnings release|reports? (?:first|second|third|fourth) quarter"),
            ("Aquisição ou fusão", r"\bacquisition of\b|\bmerger\b|agreement to acquire|\baquisição\b"), ("Recompra de ações", r"repurchase program|buyback|share repurchase|recompra"),
            ("Proventos", r"dividend|interest on (?:shareholders'? )?(?:equity|capital)|juros sobre (?:o )?capital"),
            ("Emissão de dívida", r"notes due|senior notes|offering of|debentures"), ("Mudança na administração", r"appoint(?:s|ed|ment) of|resign(?:s|ed|ation)|new chief .{0,20}officer"),
            ("Assembleia", r"general meeting|shareholders'? meeting|annual meeting|assembleia"), ("Demonstrações financeiras", r"financial statements|demonstrações financeiras")]
RUIM_MANCHETE = re.compile(r"(?i)pursuant|former name|securities exchange act|act of 1934|\.htm|@|_{3,}|foreign private issuer|commission file|check mark|"
                           r"exact name|incorporation|^\(|^of |^on |^and |report of|^inc\b|date of report|registrant|undersigned|^i confirm|^we confirm|"
                           r"forward-looking|^this (?:report|press release)|^item \d|^i\s|^we hereby|hereby declare|declare and confirm")
FORM_FIXO = {"10-Q": "Relatório trimestral (10-Q)", "10-K": "Relatório anual (10-K)", "20-F": "Relatório anual (20-F)",
             "424B": "Prospecto de emissão (424B)", "SC 13D": "Participação relevante (13D)", "SC 13G": "Participação relevante (13G)",
             "S-8": "Registro de plano de ações (S-8)", "S-3": "Registro de oferta (S-3)", "F-3": "Registro de oferta (F-3)",
             "F-6": "Registro de ADR (F-6)", "FWP": "Material de oferta (FWP)", "DEF 14A": "Proxy da assembleia (DEF 14A)",
             "DEFA14A": "Material adicional de proxy (DEFA14A)", "ARS": "Relatório anual aos acionistas (ARS)", "11-K": "Relatório do plano de ações (11-K)",
             "SD": "Minerais de conflito (SD)", "CORRESP": "Correspondência com a SEC", "UPLOAD": "Carta da SEC", "15F": "Cancelamento de registro (15F)",
             "15-12": "Cancelamento de registro (15-12)", "25-NSE": "Deslistagem (25)", "POSASR": "Emenda a registro (POSASR)", "3": "Insider: posição inicial (Form 3)",
             "5": "Insider: relatório anual (Form 5)", "SC TO": "Oferta pública (TO)", "EFFECT": "Registro com efeito (EFFECT)"}
CODIGO_F4 = {"S": "venda", "P": "compra", "M": "exercício de opção", "A": "outorga", "F": "retenção p/ imposto", "G": "doação",
             "C": "conversão", "D": "devolução ao emissor", "X": "exercício", "J": "outro"}


def _xml(url: str) -> str:
    r = requests.get(url, headers=HDR_SEC, timeout=TIMEOUT)
    return r.text if r.status_code == 200 else ""


def _tag(x: str, nome: str) -> list[str]:
    return [html.unescape(re.sub(r"<[^>]+>", "", v)).strip() for v in re.findall(rf"(?is)<{nome}>(.*?)</{nome}>", x)]


def _titulo_insider(cik: int, acc: str, form: str, doc: str) -> str | None:
    """Form 4: 'Insider · Nome (cargo): venda de 8,000 ações a US$ 345.20'. 144: 'Aviso de venda (144) · Nome: 5,000 ações (US$ 1.7 mi)'."""
    base = f"https://www.sec.gov/Archives/edgar/data/{cik}/{acc.replace('-', '')}/"
    x = _xml(base + doc.split("/")[-1])                  # o primaryDocument vem com o diretório do XSL (xslF345X06/...): o XML cru fica na raiz
    if not x:
        return None
    if form.startswith("4"):
        nome = (_tag(x, "rptOwnerName") or [""])[0].title()
        cargo = (_tag(x, "officerTitle") or [""])[0] or ("Conselheiro" if "<isDirector>1" in x or "<isDirector>true" in x else "")
        partes: dict[str, list] = {}
        for t in re.findall(r"(?is)<nonDerivativeTransaction>(.*?)</nonDerivativeTransaction>", x):
            cod = (_tag(t, "transactionCode") or ["?"])[0]
            q = _tag(re.search(r"(?is)<transactionShares>(.*?)</transactionShares>", t).group(1), "value") if "<transactionShares>" in t else []
            p = _tag(re.search(r"(?is)<transactionPricePerShare>(.*?)</transactionPricePerShare>", t).group(1), "value") if "<transactionPricePerShare>" in t else []
            try:
                qv, pv = float(q[0]) if q else 0.0, float(p[0]) if p else None
            except ValueError:
                continue
            partes.setdefault(cod, []).append((qv, pv))
        if not partes:
            return f"Insider · {nome}{f' ({cargo})' if cargo else ''}: só derivativos (opções)"
        ops = []
        for cod, L in partes.items():
            q = sum(a for a, _ in L)
            ps = [(a, b) for a, b in L if b]
            pm = sum(a * b for a, b in ps) / sum(a for a, _ in ps) if ps and sum(a for a, _ in ps) else None
            ops.append(f"{CODIGO_F4.get(cod, cod)} de {q:,.0f} ações" + (f" a US$ {pm:,.2f}" if pm else ""))
        return f"Insider · {nome}{f' ({cargo})' if cargo else ''}: " + "; ".join(ops)
    if form.startswith("144"):
        nome = (_tag(x, "nameOfPersonForWhoseAccountTheSecuritiesAreToBeSold") or [""])[0].title()
        q = (_tag(x, "noOfUnitsSold") or [""])[0]
        v = (_tag(x, "aggregateMarketValue") or [""])[0]
        try:
            return f"Aviso de venda de insider (144) · {nome}: {float(q):,.0f} ações" + (f" (US$ {float(v) / 1e6:,.1f} mi)" if v else "")
        except ValueError:
            return f"Aviso de venda de insider (144) · {nome}"
    return None
CORTE_MANCHETE = re.compile(r"\s(?:São Paulo|Sao Paulo|New York|NEW YORK|Purchase, N\.?Y|Basking Ridge|San Francisco|Madrid|Grand Cayman)\b|\s[–—-]\s|\s\(")


def _sec_texto(url: str, n: int = 250_000) -> list[str]:
    r = requests.get(url, headers=HDR_SEC, timeout=TIMEOUT, stream=True)
    raw = r.raw.read(n, decode_content=True).decode("utf-8", errors="replace")
    t = re.sub(r"(?is)<(script|style|head)[^>]*>.*?</\1>", " ", raw)
    t = re.sub(r"(?i)<br\s*/?>|</(p|div|tr|h\d|li|td)>", "\n", t)
    t = html.unescape(re.sub(r"<[^>]+>", " ", t))
    return [re.sub(r"\s+", " ", l).strip() for l in t.splitlines() if l.strip()]


def _sec_titulo(cik: int, acc: str, form: str, itens: str, nome: str, doc: str = "") -> str:
    """'Resultado do trimestre · XP Inc. Reports Third Quarter 2026 Results' (tipo + manchete quando confiável)."""
    if form.split("/")[0] in ("4", "144"):                   # insiders: quem, cargo, compra/venda, quantidade e preço
        return _titulo_insider(cik, acc, form, doc) or ("Insider (Form 4)" if form.startswith("4") else "Aviso de venda de insider (144)")
    f0 = form.split("/")[0]
    fixo = FORM_FIXO.get(f0) or next((v for k, v in FORM_FIXO.items() if len(k) > 2 and form.startswith(k)), None)
    if fixo:                                                 # relatório periódico / prospecto / registro: o tipo do formulário basta
        return fixo + (" · emenda" if "/A" in form else "")
    if not (form.startswith("6-K") or form.startswith("8-K")):
        return form                                          # formulário raro: o código da SEC
    tipos = [ITENS_8K[i] for i in (itens or "").split(",") if i.strip() in ITENS_8K and i.strip() != "9.01"]
    base = f"https://www.sec.gov/Archives/edgar/data/{cik}/{acc.replace('-', '')}/"
    manchete = None
    try:
        idx = requests.get(base + f"{acc}-index.htm", headers=HDR_SEC, timeout=TIMEOUT).text
        docs = []
        for r in re.findall(r"(?is)<tr[^>]*>(.*?)</tr>", idx):
            c = [re.sub(r"<[^>]+>", "", x).strip() for x in re.findall(r"(?is)<td[^>]*>(.*?)</td>", r)]
            h = re.findall(r'href="(?:/ix\?doc=)?([^"]+)"', r)
            if len(c) >= 4 and h:
                docs.append((c[3].upper(), h[0]))
        alvo = next((h for t, h in docs if t.startswith("EX-99")), None) or next((h for t, h in docs if t.startswith(form[:3])), None)
        if alvo:
            linhas = _sec_texto("https://www.sec.gov" + alvo)
            corpo = " ".join(linhas[:400])
            if not tipos:
                tipos = [n for n, rx in TIPOS_6K if re.search(rx, corpo, re.I)][:1]
            pal = (nome or "").split()[0].lower()
            for l in linhas[:120]:
                if 25 <= len(l) <= 160 and l[0].isupper() and len(l.split()) >= 4 and not RUIM_MANCHETE.search(l) \
                        and not (l.lower().startswith(pal) and len(l) < 40) and re.search(r"(?i)\b(report|announce|result|approv|declar|complet|enter|appoint|launch|update|repurchase|dividend|quarter)", l[:90]):
                    manchete = CORTE_MANCHETE.split(l, 1)[0].strip()[:110]
                    if len(manchete.split()) < 4:
                        manchete = None
                        continue
                    break
    except (requests.RequestException, ValueError):
        pass
    tit = " · ".join(dict.fromkeys(tipos)) or ("Comunicado (6-K)" if form.startswith("6-K") else form)
    return f"{tit} · {manchete}" if manchete else tit


def _form_ok(form: str) -> bool:
    f = (form or "").strip().upper()
    return any(f == p or f.startswith(p) for p in FORMS_SEC)


def _coleta_sec(ids: dict, limite: int = 40) -> list[dict]:
    """Filings recentes relevantes de cada CIK. Monta a URL do documento primário. Respeita rate limit."""
    docs: list[dict] = []
    try:
        cache = json.loads(SEC_TIT_CACHE.read_text(encoding="utf-8")) if SEC_TIT_CACHE.exists() else {}
    except (OSError, ValueError):
        cache = {}
    novos_tit = 0
    recente = (date.today() - timedelta(days=RECENTES_DIAS)).isoformat()
    alvos = [(tk, r) for tk, r in ids.get("ids", {}).items() if "SEC" in r.get("ambiente", []) and r.get("cik")]
    SEC_STATUS.update(ok=0, erro=0, empresas=len(alvos))
    for tk, r in alvos:
        cik = int(r["cik"])
        try:
            resp = requests.get(SEC_SUB.format(cik10=f"{cik:010d}"), headers=HDR_SEC, timeout=TIMEOUT)
            if resp.status_code != 200:
                SEC_STATUS["erro"] += 1
                continue
            rec = resp.json().get("filings", {}).get("recent", {})
        except (requests.RequestException, ValueError):
            SEC_STATUS["erro"] += 1
            continue
        SEC_STATUS["ok"] += 1
        forms = rec.get("form", [])
        nome = r.get("nome") or tk
        corte_sec = (date.today() - timedelta(days=SEC_DIAS)).isoformat()
        for i, form in enumerate(forms):
            if (rec.get("filingDate", [""] * len(forms))[i] or "") < corte_sec:
                break                                        # a lista vem do mais novo para o mais velho
            acc = (rec.get("accessionNumber", [None] * len(forms))[i] or "").strip()
            doc = (rec.get("primaryDocument", [""] * len(forms))[i] or "").strip()
            if not acc:
                continue
            link = SEC_DOC.format(cik=cik, acc=acc.replace("-", ""), doc=doc) if doc else \
                f"https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&CIK={cik}&type={form}"
            desc = (rec.get("primaryDocDescription", [""] * len(forms))[i] or "").strip()
            rep = (rec.get("reportDate", [""] * len(forms))[i] or "").strip()
            data_f = (rec.get("filingDate", [""] * len(forms))[i] or "")[:10]
            hora = ""
            try:                                             # aceitação na SEC (UTC) -> Brasília
                ac = datetime.fromisoformat((rec.get("acceptanceDateTime", [""] * len(forms))[i] or "").replace("Z", "+00:00"))
                loc = ac - timedelta(hours=3)
                data_f, hora = loc.strftime("%Y-%m-%d"), loc.strftime("%H:%M")
            except (ValueError, TypeError):
                pass
            titulo = cache.get(acc)
            if not titulo and data_f >= recente and novos_tit < SEC_TIT_MAX:
                titulo = _sec_titulo(cik, acc, form.strip().upper(),
                                     (rec.get("items", [""] * len(forms))[i] or ""), nome, doc)
                cache[acc] = titulo
                novos_tit += 1
                time.sleep(0.2)
            if not titulo:
                titulo = desc if desc and desc.upper() not in ("6-K", "8-K", "FORM 6-K", "FORM 8-K") else (f"{form} · {rep}" if rep else form)
            docs.append({
                "id": "SEC:" + acc,
                "ticker": tk, "nome": nome, "ambiente": "SEC", "fonte": "sec",
                "data": data_f, "hora": hora,
                "categoria": None, "form": form.strip().upper(), "titulo": titulo, "link": link,
            })
        time.sleep(0.15)   # ~8 req/s de folga no limite da SEC
    if novos_tit:
        SEC_TIT_CACHE.write_text(json.dumps(cache, ensure_ascii=False, indent=0), encoding="utf-8")
    return docs


# --------------------------------------------------- coleta + ledger de delta (passo 4)
def coleta_atual(ids: dict | None = None, rad: bool = True, ipe: bool = True) -> list[dict]:
    """Todos os documentos atuais das empresas cobertas, mais recentes primeiro.
    CVM: RAD em tempo real (recente) + índice IPE do dados abertos (histórico). SEC: submissions.
    RAD e IPE compartilham o id (protocolo), então a dedup por id elimina a sobreposição.
    ipe=False = rodada rápida (só RAD + SEC), para o alerta de 10 em 10 min."""
    ids = ids or resolve_ids()
    cvm_rad = _coleta_rad(ids) if rad else []
    brutos = cvm_rad + (_coleta_cvm(ids) if ipe else []) + _coleta_sec(ids)   # RAD antes do IPE: fica com a hora
    docs, vistos = [], set()
    for d in brutos:
        if d["id"] in vistos:
            continue
        vistos.add(d["id"])
        docs.append(d)
    docs.sort(key=lambda d: (d.get("data") or "", d.get("hora") or ""), reverse=True)
    return docs


def _carrega_ledger() -> dict:
    try:
        return json.loads(LEDGER.read_text(encoding="utf-8")) if LEDGER.exists() else {}
    except (OSError, ValueError):
        return {}


def atualiza(ipe: bool = True) -> str:
    """Baixa os documentos atuais, compara com o ledger, grava os novos em documentos_novos.json e
    atualiza o ledger. Idempotente: rodar duas vezes seguidas não gera novos na segunda."""
    ids = resolve_ids()
    docs = coleta_atual(ids, ipe=ipe)
    ledger = _carrega_ledger()
    hoje = date.today().isoformat()

    novos = []
    for d in docs:
        if d["id"] in ledger:
            continue
        novos.append({**d, "novo": True})
        ledger[d["id"]] = {"visto_em": hoje, "ticker": d["ticker"], "ambiente": d["ambiente"],
                           "fonte": d.get("fonte"), "data": d.get("data"), "hora": d.get("hora"),
                           "form": d.get("form"), "categoria": d.get("categoria")}

    LEDGER.write_text(json.dumps(ledger, ensure_ascii=False, indent=0), encoding="utf-8")
    _grava_recentes(docs)
    NOVOS.write_text(json.dumps({"atualizado": datetime.now().isoformat(timespec="seconds"),
                                 "documentos": novos}, ensure_ascii=False, indent=1), encoding="utf-8")

    n_cvm = sum(1 for d in novos if d["ambiente"] == "CVM")
    n_sec = sum(1 for d in novos if d["ambiente"] == "SEC")
    pend = [tk for tk, r in ids.get("ids", {}).items() if r.get("pendente")]
    return (f"{len(docs)} documentos coletados · {len(novos)} novos (CVM {n_cvm}, SEC {n_sec}) · "
            f"ledger {len(ledger)} ids · pendentes de id: {', '.join(pend) or 'nenhum'}")


def _grava_recentes(docs: list[dict]) -> None:
    """Junta a coleta ao arquivo dos últimos RECENTES_DIAS dias (a rodada rápida não traz o IPE: não pode apagar o que
    veio dele). Só regrava se a lista mudou, para não gerar commit à toa; `visto_em` = 1ª vez que apareceu aqui."""
    corte = (date.today() - timedelta(days=RECENTES_DIAS)).isoformat()
    try:
        ant = json.loads(RECENTES.read_text(encoding="utf-8")) if RECENTES.exists() else {}
    except (OSError, ValueError):
        ant = {}
    por_id = {d["id"]: d for d in ant.get("documentos", [])}
    agora = datetime.now().isoformat(timespec="minutes")
    for d in docs:
        if (d.get("data") or "") < corte:
            continue
        velho = por_id.get(d["id"], {})
        novo = {k: d.get(k) for k in ("id", "ticker", "nome", "ambiente", "fonte", "data", "hora", "categoria", "form", "titulo", "link")}
        if velho.get("hora") and not novo.get("hora"):      # RAD tem hora, IPE não: fica com a hora
            novo["hora"] = velho["hora"]
        novo["visto_em"] = velho.get("visto_em") or agora
        por_id[d["id"]] = novo
    lista = sorted((d for d in por_id.values() if (d.get("data") or "") >= corte),
                   key=lambda d: (d.get("data") or "", d.get("hora") or "", d["id"]), reverse=True)
    if lista == ant.get("documentos"):
        return
    RECENTES.write_text(json.dumps({"_doc": "Documentos CVM/SEC da cobertura, últimos %d dias (fontes/documentos.py)." % RECENTES_DIAS,
                                    "atualizado": agora, "documentos": lista}, ensure_ascii=False, indent=0), encoding="utf-8")


def carrega_novos() -> list[dict]:
    """Lista dos documentos novos da última rodada (data/documentos_novos.json)."""
    try:
        return json.loads(NOVOS.read_text(encoding="utf-8")).get("documentos", []) if NOVOS.exists() else []
    except (OSError, ValueError):
        return []


# --------------------------------------------------------- fragmento HTML (passo 5)
def _link_ok(url: str) -> bool:
    """Só rende links das origens oficiais (CVM/SEC); descarta qualquer outra coisa."""
    u = (url or "").lower()
    return u.startswith("https://www.rad.cvm.gov.br/") or u.startswith("https://www.sec.gov/") \
        or u.startswith("https://data.sec.gov/")


def fragmento(novos: list[dict] | None = None) -> str:
    """Bloco HTML inline (sem CDN, sem dependência externa) listando os documentos novos por empresa,
    com link. Conteúdo vindo das fontes é escapado. Estado vazio discreto quando não há novidade."""
    novos = carrega_novos() if novos is None else novos
    cor_cvm, cor_sec = "#0B6E4F", "#1F4E79"
    css = (
        ".doc-wrap{font-family:" + config.FONTE_CORPO + ";color:#1a1a1a;"
        + ("font-style:italic;" if config.ESTILO_ITALICO else "") + "line-height:1.45;}"
        ".doc-wrap h3{font-family:" + config.FONTE_TITULO + ";font-size:1.15rem;margin:0 0 .3rem;}"
        ".doc-emp{font-family:" + config.FONTE_TITULO + ";font-size:1rem;margin:1rem 0 .35rem;"
        "border-bottom:1px solid #e3e3e3;padding-bottom:.2rem;}"
        ".doc-li{display:flex;gap:.55rem;align-items:baseline;padding:.2rem 0;font-size:.9rem;}"
        ".doc-tag{font-size:.66rem;font-weight:600;letter-spacing:.03em;color:#fff;border-radius:3px;"
        "padding:.08rem .34rem;white-space:nowrap;flex:0 0 auto;}"
        ".doc-dt{color:#6b6b6b;font-variant-numeric:tabular-nums;flex:0 0 auto;"
        "min-width:5.2rem;white-space:nowrap;}"
        ".doc-tt{flex:1 1 auto;}"
        ".doc-tt a{color:#1a1a1a;text-decoration:none;border-bottom:1px solid #c9c9c9;}"
        ".doc-tt a:hover{border-bottom-color:#1a1a1a;}"
        ".doc-cat{color:#6b6b6b;font-size:.78rem;}"
        ".doc-empty{color:#8a8a8a;font-size:.88rem;padding:.6rem 0;}"
    )
    if not novos:
        corpo = '<p class="doc-empty">Sem documentos novos desde a última verificação.</p>'
    else:
        # agrupa por empresa, preservando ordem de recência
        ordem: list[str] = []
        grupos: dict[str, list[dict]] = {}
        for d in novos:
            tk = d.get("ticker") or "?"
            if tk not in grupos:
                grupos[tk] = []
                ordem.append(tk)
            grupos[tk].append(d)
        blocos = []
        for tk in ordem:
            ds = grupos[tk]
            nome = html.escape(ds[0].get("nome") or tk)
            blocos.append(f'<div class="doc-emp">{html.escape(tk)} · {nome}</div>')
            for d in ds:
                amb = d.get("ambiente")
                cor = cor_cvm if amb == "CVM" else cor_sec
                tag = html.escape(d.get("form") or amb or "")
                dt_txt = (d.get("data") or "") + (f" {d['hora']}" if d.get("hora") else "")
                dt = html.escape(dt_txt)
                titulo = html.escape(d.get("titulo") or "(sem título)")
                cat = html.escape(d.get("categoria") or "")
                link = d.get("link") or ""
                if _link_ok(link):
                    alvo = html.escape(link, quote=True)
                    tt = f'<a href="{alvo}" target="_blank" rel="noopener noreferrer nofollow">{titulo}</a>'
                else:
                    tt = titulo
                cat_html = f' <span class="doc-cat">· {cat}</span>' if cat else ""
                blocos.append(
                    f'<div class="doc-li"><span class="doc-tag" style="background:{cor}">{tag}</span>'
                    f'<span class="doc-dt">{dt}</span><span class="doc-tt">{tt}{cat_html}</span></div>')
        corpo = "\n".join(blocos)
    return f'<section class="doc-wrap"><style>{css}</style><h3>Documentos novos</h3>\n{corpo}\n</section>'


# --------------------------------------------------------------------- prova (passo 6)
def _amostra(docs: list[dict], tk: str, n: int = 4) -> None:
    ds = [d for d in docs if d["ticker"] == tk][:n]
    nome = ds[0]["nome"] if ds else ""
    print(f"\n  {tk} ({nome}) — {len([d for d in docs if d['ticker']==tk])} doc(s):")
    for d in ds:
        marca = d.get("form") or d.get("categoria") or d["ambiente"]
        quando = (d.get("data") or "") + (f" {d['hora']}" if d.get("hora") else "")
        origem = d.get("fonte") or d["ambiente"].lower()
        print(f"    {quando}  [{d['ambiente']}/{marca}·{origem}]  {(d['titulo'] or '')[:70]}")
        print(f"        {d['link']}")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    print("== resolve_ids ==")
    doc_ids = resolve_ids(force="--force" in sys.argv[1:])
    res = {tk: (r.get("cod_cvm"), r.get("cik"), r.get("pendente")) for tk, r in doc_ids["ids"].items()}
    ok = [tk for tk, (c, k, p) in res.items() if not p]
    pend = {tk: p for tk, (c, k, p) in res.items() if p}
    print(f"  resolvidos: {len(ok)}/{len(res)}  |  pendentes: {pend or 'nenhum'}")

    print("\n== RAD tempo real (CVM) — prova do caminho intraday ==")
    rad = _coleta_rad(doc_ids)
    empresas_rad = sorted({d["ticker"] for d in rad})
    print(f"  {len(rad)} doc(s) recentes via RAD, {len(empresas_rad)} empresa(s): {', '.join(empresas_rad) or '—'}")
    for d in sorted(rad, key=lambda x: (x.get("data") or "", x.get("hora") or ""), reverse=True)[:8]:
        quando = (d.get("data") or "") + (f" {d['hora']}" if d.get("hora") else "")
        print(f"    {quando}  {d['ticker']:7} {d['categoria']:24} {(d['titulo'] or '')[:46]}  prot={d['link'].rsplit('=',1)[-1]}")

    print("\n== atualiza (1ª vez) ==")
    print(" ", atualiza())
    print("\n== atualiza (2ª vez — prova de dedup) ==")
    print(" ", atualiza())
    print(f"  novos na 2ª rodada: {len(carrega_novos())} (esperado 0)")

    print("\n== amostra: últimos documentos por empresa ==")
    atual = coleta_atual(doc_ids)
    for tk in ("RDOR3", "VIVT3", "BBAS3", "NU", "V"):
        _amostra(atual, tk)
