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
  for (const it of Object.values(itens)) {
    try { it.pdf = await linkPdf(it.id); } catch (e) { it.pdf = ''; }
  }
  sessionStorage.setItem('bofa_lista', JSON.stringify({gerado: new Date().toISOString(), dias: DIAS, erros, itens: Object.values(itens)}));
  sessionStorage.setItem('bofa_status', JSON.stringify({fim: true, feitas: TICKERS.length, total: TICKERS.length,
    itens: Object.keys(itens).length, com_pdf: Object.values(itens).filter(x => x.pdf).length, erros}));
})();
({iniciado: true, empresas: TICKERS.length});
