// BofA Mercury — lista os relatórios recentes das empresas da cobertura e pede o link do PDF de cada um.
// Roda numa aba LOGADA de markets.ml.com no Chrome do usuário (Claude in Chrome). Criado 11/12/2026.
//
// 1) Rodar este arquivo inteiro: dispara a coleta em segundo plano (cada empresa leva ~10-20 s; a página é pesada).
//    Retorna na hora {iniciado, empresas}. O resultado vai para sessionStorage['bofa_lista'].
// 2) Repetir a cada ~30 s:  JSON.parse(sessionStorage.getItem('bofa_status')||'{}')   até {fim:true}.
// 3) Copiar: dar um computer left_click num ponto neutro da página (foco) e rodar bofa_chrome_copia.js.
// 4) No terminal: python bofa_relatorios.py --clip
//
// Os links de PDF trazem um token pessoal (abrem sem login, em nome do usuário): NUNCA imprimir, logar ou
// devolver ao chat. Só vão para a área de transferência e dali para o bofa_relatorios.py, que baixa e descarta.
const DIAS = 4;                                   // janela: relatórios publicados nos últimos DIAS dias
// Sem página de empresa no BofA (checado 11/12/2026 na busca do portal): Santander Brasil (SANB11, aparece sem ticker),
// IRB Re (IRBR3) e Telecom Italia (TIT, só manchetes). Bradsaúde = SAUD3 BZ; Telefónica = TEF SQ.
const TICKERS = ['RDOR3 BZ', 'MATD3 BZ', 'SAUD3 BZ', 'RADL3 BZ', 'RENT3 BZ', 'SMFT3 BZ', 'TIMS3 BZ', 'VIVT3 BZ',
  'BBAS3 BZ', 'ITUB4 BZ', 'BBDC4 BZ', 'BPAC11 BZ', 'PSSA3 BZ', 'BBSE3 BZ', 'CXSE3 BZ',
  'NU US', 'XP US', 'INTR US', 'V US', 'MA US', 'VZ US', 'TEF SQ'];
const MES = {Jan: '01', Feb: '02', Mar: '03', Apr: '04', May: '05', Jun: '06', Jul: '07', Aug: '08', Sep: '09', Oct: '10', Nov: '11', Dec: '12'};
const PROXY = location.origin + '/researchlibrary/searchproxy?p_p_id=SearchProxyPortlet_WAR_rlapp_portlet&p_p_lifecycle=2&p_p_resource_id=';
const limpa = s => (s || '').replace(/<[^>]+>/g, ' ').replace(/&nbsp;/g, ' ').replace(/&amp;/g, '&').replace(/\s+/g, ' ').trim();

async function lista(tk) {
  const r = await fetch(location.origin + '/researchlibrary/company_summary?keyword=' + encodeURIComponent(tk).replace(/%20/g, '+')
    + '&businessType=Equity&themeType=Company', {credentials: 'include'});
  if (r.url.includes('login')) throw new Error('login');
  const t = await r.text();
  const ini = t.indexOf('Latest BofA Research');
  if (ini < 0) return [];
  const bloco = t.slice(ini);
  const partes = bloco.split(/htmlIconClickOnCachedPortlet\('(\d+)'/);   // [pre, id, resto, id, resto...]
  // cada relatório aparece 2x seguidas (título e ícone): junta os pedaços do mesmo id antes de ler (bug de 11/12:
  // o 1º pedaço não tem a data e o relatório era descartado; só os modelos passavam)
  const blocos = [];
  for (let i = 1; i < partes.length; i += 2) {
    const id = partes[i], resto = partes[i + 1] || '';
    if (blocos.length && blocos[blocos.length - 1][0] === id) blocos[blocos.length - 1][1] += resto;
    else blocos.push([id, resto]);
  }
  const vistos = new Set(), out = [];
  for (const [id, resto] of blocos) {
    if (vistos.has(id)) continue;
    const m = resto.match(/(\d{2})-([A-Z][a-z]{2})-(\d{4}) (\d{2}:\d{2}:\d{2} [AP]M)/);
    if (!m) continue;
    vistos.add(id);
    const titulo = limpa((resto.match(/class="bold-text"[^>]*>([\s\S]*?)<\/span>/) || [])[1]);
    const sub = limpa((resto.match(/class="white-text"[^>]*>([\s\S]*?)<\/span>/) || [])[1]);
    const antes = limpa(resto.slice(0, resto.indexOf(m[0])));
    const analista = (antes.match(/(?:\d+ min|pg\(s\))\s+(.+?)\s*\|/) || antes.match(/([A-Z][\w'.-]+(?: [A-Z][\w'.-]+)+)\s*\|/) || [])[1] || '';
    const pags = (resto.slice(0, resto.indexOf(m[0]) + 40).match(/(\d+) pg\(s\)/) || [])[1] || '';
    out.push({id, ticker_bofa: tk, titulo, subtitulo: sub, analista, paginas_portal: pags,
      data: `${m[3]}-${MES[m[2]]}-${m[1]}`, hora: m[4]});
  }
  return out;
}

// Macro e estratégia FORA da busca por empresa (12/12/2026, pedido: "algo como o David Beker"). A página do analista (ou
// da equipe) lista os 10 mais recentes (25 na de estratégia dos EUA); só entram as SÉRIES abaixo, o resto é convite de
// call, calendário e nota de mesa. tema macro/estrategia = blocos do Brasil; tema eua = bloco EUA das edições da manhã.
// Nomes conferidos no portal em 12/12/2026 (busca por analista devolve "Sobrenome, Nome"; nome errado vira busca por texto).
const AN = n => { const k = encodeURIComponent(n).replace(/%20/g, '+');
  return '/researchlibrary/non-equityanalyst?keyword=' + k + '&themeName=' + k + '&issuerId=0&hasOtherVersion=false&header=&businessType=Equity&themeType=NonEquityAnalyst&secondaryTicker='; };
const TEMAS = [
  {nome: 'Beker, David', url: AN('Beker, David'), regras: [[/^Brazil Watch$|^BofA Brazil Activity|^Brazil (Economic|Viewpoint)/i, 'macro'],
    [/^LatAm Equity Strategy$|^LatAm Equity Quant$/i, 'estrategia']]},
  {nome: 'Hartnett, Michael', url: AN('Hartnett, Michael'), regras: [[/^The Flow Show$|^Global Fund Manager Survey$|^The Thundering Word$/i, 'eua']]},
  {nome: 'US Economics', url: AN('US Economics'), regras: [[/^US Economic Weekly$|^US Watch$/i, 'eua']]},
  {nome: 'US Equity Strategy', url: '/researchlibrary/us-equity-strategy', regras: [[/^Strategy Snippet$|^US Equity Strategy|Equity Client Flow Trends$/i, 'eua']]},
];

async function listaTema(t) {
  const r = await fetch(location.origin + t.url, {credentials: 'include'});
  if (r.url.includes('login')) throw new Error('login');
  const d = new DOMParser().parseFromString(await r.text(), 'text/html');
  const tx = e => (e.textContent || '').replace(/\s+/g, ' ').trim();
  const lidos = []; let cur = null;
  // a página vem em ordem de documento: link do relatório (série), subtítulo (.white-text), autor (a), tamanho (.grey-text), data (.dark-grey-text)
  for (const e of d.querySelectorAll('[onclick*="htmlIconClickOnCachedPortlet"], .white-text, .grey-text, .dark-grey-text, a')) {
    const id = ((e.getAttribute('onclick') || '').match(/htmlIconClickOnCachedPortlet\('(\d+)'/) || [])[1];
    if (id) {
      if (!cur || cur.id !== id) { if (cur && cur.data) lidos.push(cur); cur = {id, titulo: '', subtitulo: '', analista: '', paginas_portal: '', data: '', hora: ''}; }
      if (!cur.titulo) cur.titulo = tx(e.querySelector('.bold-text') || e);
      continue;
    }
    if (!cur) continue;
    const c = String(e.className || '');
    if (/dark-grey-text/.test(c)) {
      const m = tx(e).match(/(\d{2})-([A-Z][a-z]{2})-(\d{4}) (\d{2}:\d{2}:\d{2} [AP]M)/);
      if (m && !cur.data) { cur.data = `${m[3]}-${MES[m[2]]}-${m[1]}`; cur.hora = m[4]; }
    } else if (/white-text/.test(c)) { if (!cur.subtitulo) cur.subtitulo = tx(e); }
    else if (/grey-text/.test(c)) { if (!cur.paginas_portal) cur.paginas_portal = tx(e); }
    else if (e.tagName === 'A' && !cur.analista && !cur.data && /^[A-Z]/.test(tx(e)) && tx(e).length < 40) cur.analista = tx(e);
  }
  if (cur && cur.data) lidos.push(cur);
  const out = [], vistos = new Set();
  for (const it of lidos) {
    if (vistos.has(it.id)) continue;
    vistos.add(it.id);
    const regra = t.regras.find(([rx]) => rx.test(it.titulo));
    if (!regra) continue;
    it.tema = regra[1]; it.serie = it.titulo; it.fonte_tema = t.nome;
    out.push(it);
  }
  return {lidos: vistos.size, itens: out};
}

async function linkPdf(id) {
  const r = await fetch(PROXY + 'getPdfUrl&_SearchProxyPortlet_WAR_rlapp_portlet_pid=' + id, {method: 'POST', credentials: 'include'});
  const u = (await r.text()).trim();
  return /^https:\/\/[\w.-]+\.ml\.com\//.test(u) ? u : '';
}

(async () => {
  const corte = new Date(Date.now() - DIAS * 864e5).toISOString().slice(0, 10);
  const itens = {}, erros = [];
  sessionStorage.setItem('bofa_status', JSON.stringify({fim: false, feitas: 0, total: TICKERS.length}));
  const fila = [...TICKERS], cobertos = {}, tentou = {};
  let feitas = 0;
  const trabalhador = async () => {                 // 4 em paralelo: cada página de empresa leva 10-40 s
    while (fila.length) {
      const tk = fila.shift();
      try {
        const lst = await lista(tk);
        cobertos[tk] = lst.length;
        for (const it of lst) {
          if (it.data < corte) continue;
          if (itens[it.id]) { itens[it.id].tickers.push(tk); continue; }
          it.tickers = [tk];
          itens[it.id] = it;
        }
      } catch (e) {
        if (String(e).includes('login')) { erros.push(tk + ': login'); fila.length = 0; }
        else if (!tentou[tk]) { tentou[tk] = 1; fila.push(tk); feitas--; }   // falha de rede: tenta de novo no fim
        else erros.push(tk + ': ' + String(e).slice(0, 60));
      }
      feitas++;
      sessionStorage.setItem('bofa_status', JSON.stringify({fim: false, feitas, total: TICKERS.length, itens: Object.keys(itens).length}));
    }
  };
  await Promise.all([trabalhador(), trabalhador(), trabalhador(), trabalhador()]);
  const sem = TICKERS.filter(t => cobertos[t] === 0);
  if (sem.length) erros.push('sem relatórios no BofA: ' + sem.join(', '));
  let temas = 0;
  if (!erros.some(e => e.includes('login'))) for (const t of TEMAS) {           // macro e estratégia (Brasil e EUA)
    try {
      const r = await listaTema(t);
      if (!r.lidos) erros.push('tema sem relatórios (página mudou?): ' + t.nome);
      for (const it of r.itens) {
        if (it.data < corte) continue;
        if (itens[it.id]) { itens[it.id].tema = it.tema; itens[it.id].serie = it.serie; continue; }   // já veio por empresa: só marca
        it.tickers = [];
        itens[it.id] = it; temas++;
      }
    } catch (e) { erros.push('tema ' + t.nome + ': ' + String(e).slice(0, 60)); }
  }
  for (const it of Object.values(itens)) {
    try { it.pdf = await linkPdf(it.id); } catch (e) { it.pdf = ''; }
  }
  sessionStorage.setItem('bofa_lista', JSON.stringify({gerado: new Date().toISOString(), dias: DIAS, erros, itens: Object.values(itens)}));
  sessionStorage.setItem('bofa_status', JSON.stringify({fim: true, feitas: TICKERS.length, total: TICKERS.length,
    itens: Object.keys(itens).length, temas, com_pdf: Object.values(itens).filter(x => x.pdf).length, erros}));
})();
({iniciado: true, empresas: TICKERS.length});
