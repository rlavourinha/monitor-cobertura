// Itaú BBA Smart — foto da página da empresa (modo Chrome, só DOM). Criado em 12/12/2026.
// Página: https://www.itau.com.br/itaubba-pt/portal/equity/company/<TICKER> (ex.: RENT3, NU, XP). Rode este trecho
// com javascript_tool depois de navegar; ele espera a página montar, lê o quadro de Rating, a data do Modelo
// Financeiro e a tabela "Atualizações de Rating" (histórico de rating e preço-alvo, 2 anos) e devolve UMA LINHA:
//   TICKER|nome|rating|alvo|moeda|último preço|data do rating|data do modelo|x,y do botão|data rating alvo preço;... (4 últimas)
// Empresa sem cobertura devolve "TICKER|||||||||". Não clica em nada: a tabela do histórico já vem na página, oculta.
// Junte as linhas num arquivo e rode `python bba_empresas.py --foto ARQ` (grava a foto e o histórico).
// Modelo (Excel): o trecho rotula o botão visível como "Baixar Modelo Financeiro <TICKER>". Para baixar, find
// "Baixar Modelo Financeiro <TICKER> button" e computer left_click no ref (clique REAL; .click() por script não baixa);
// cai <TICKER>.xlsx em Downloads. Depois `python bba_empresas.py --modelos` guarda em research-pdfs/bba/modelos.
// Baixar só os papéis de `python bba_empresas.py --pendentes` (modelo do portal mais novo que o guardado).
const espera = (ms) => new Promise(r => setTimeout(r, ms));
const MES = {jan: 1, fev: 2, feb: 2, mar: 3, abr: 4, apr: 4, mai: 5, may: 5, jun: 6, jul: 7, ago: 8, aug: 8, set: 9, sep: 9, out: 10, oct: 10, nov: 11, dez: 12, dec: 12};
const data = (s) => {           // "Nov 24, 2026" | "November 24, 2026" | "01 de dezembro de 2026" | "02 dez, 2026" -> AAAA-MM-DD
  s = (s || '').trim().toLowerCase();
  let m = s.match(/([a-zçû]{3})[a-zçû]*\.? (\d{1,2}), (\d{4})/);
  if (m && MES[m[1]]) return `${m[3]}-${String(MES[m[1]]).padStart(2, '0')}-${m[2].padStart(2, '0')}`;
  m = s.match(/(\d{1,2}) (?:de )?([a-zçû]{3})[a-zçû]*\.?,? (?:de )?(\d{4})/);
  if (m && MES[m[2]]) return `${m[3]}-${String(MES[m[2]]).padStart(2, '0')}-${m[1].padStart(2, '0')}`;
  return '';
};
const num = (s) => { const m = (s || '').replace(/\s+/g, ' ').match(/([A-Z]{3})\s*([\d.,]+)/); return m ? {moeda: m[1], valor: parseFloat(m[2].replace(/,/g, ''))} : null; };
const rot = (s) => ((s || '').match(/Outperform|Underperform|Market Perform|Under Review|Not Rated|Restricted/i) || [''])[0];
for (let i = 0; i < 40 && !/Ticker/.test(document.body.innerText); i++) await espera(500);
await espera(1500);
const ticker = decodeURIComponent(location.pathname.split('/').pop());
let t = document.body.innerText.replace(/\n\s*\n/g, '\n');
if (/E-mail\s*\n.*Senha|Não conseguimos encontrar a página/i.test(t)) throw new Error('LOGIN ou página não encontrada: ' + location.pathname);
const out = {ticker, lido: new Date().toISOString(), nome: ((t.match(/\n([^\n]{2,60})\nPaís\n/) || [])[1] || '').trim()};
// quadro de Rating (aba Visão geral)
const q = t.match(/\nRating\n(?:[^\n]*\n){0,3}?Rating\n(?:[a-z_]+\n)?([^\n]+)\nPreço-Alvo\n([^\n]+)\nÚltimo Preço\n([^\n]+)\nUpside\/Downside\n(?:[a-z_]+\n)?([^\n]+)\nÚltima Atualização: ([^\n]+)/);
if (q) { const a = num(q[2]), p = num(q[3]); Object.assign(out, {rating: rot(q[1]), alvo: a && a.valor, moeda: a && a.moeda, preco: p && p.valor, upside: q[4].trim(), rating_data: data(q[5])}); }
// Modelo Financeiro
const bm = [...document.querySelectorAll('gco-document-download')].find(e => e.offsetParent && /Modelo Financeiro|Financial Model/i.test(e.innerText || ''));   // há uma cópia oculta (layout de celular)
if (bm) {
  out.modelo_data = data(((bm.innerText || '').match(/Atualização: ([^\n]+)/) || (bm.innerText || '').match(/Update: ([^\n]+)/) || [])[1]);
  const b = bm.querySelector('button');
  if (b) {      // marca o botão e devolve o centro dele na janela: computer left_click nessa coordenada (clique REAL) baixa <TICKER>.xlsx
    b.setAttribute('aria-label', 'Baixar Modelo Financeiro ' + ticker); b.scrollIntoView({block: 'center'}); await espera(400);
    const r = b.getBoundingClientRect(); out.modelo_xy = [Math.round(r.left + r.width / 2), Math.round(r.top + r.height / 2)]; out.janela = [innerWidth, innerHeight];
  }
}
// histórico de rating e preço-alvo: a tabela da aba "Atualizações de Rating" já vem montada (oculta) na página
const tab = [...document.querySelectorAll('table')].find(x => /Atualizado em|Updated/i.test((x.querySelector('thead') || x).textContent || '') && /Preço-Alvo|Target/i.test((x.querySelector('thead') || x).textContent || '') && !/Empresa|Company/i.test((x.querySelector('thead') || x).textContent || ''));
out.historico = tab ? [...tab.querySelectorAll('tbody tr')].map(tr => { const c = [...tr.querySelectorAll('td')].map(td => (td.textContent || '').trim().replace(/\s+/g, ' ')); const a = num(c[1]), p = num(c[2]); return {rating: rot(c[0]), alvo: a && a.valor, moeda: a && a.moeda, preco: p && p.valor, data: data(c[4])}; }).filter(x => x.data) : [];
// saída curta, uma linha por empresa (cabe no limite de ~1000 caracteres do javascript_tool): só as 4 mudanças mais recentes,
// o histórico inteiro já está guardado e o Python junta por data.
[out.ticker, out.nome, out.rating || '', out.alvo ?? '', out.moeda || '', out.preco ?? '', out.rating_data || '', out.modelo_data || '',
 (out.modelo_xy || []).join(','), out.historico.slice(0, 4).map(h => h.data + ' ' + h.rating + ' ' + h.alvo + ' ' + h.preco).join(';')].join('|');
