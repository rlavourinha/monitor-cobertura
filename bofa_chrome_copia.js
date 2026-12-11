// BofA Mercury — copia o resultado de bofa_chrome_lista.js (sessionStorage['bofa_lista']) para a área de
// transferência e limpa. O clipboard exige foco: dar um computer left_click num ponto neutro da página antes.
// Devolve só contagens (os links têm token pessoal: não devolver ao chat). Depois: python bofa_relatorios.py --clip
const s = sessionStorage.getItem('bofa_lista') || '';
if (!s) throw new Error('sessionStorage bofa_lista vazio: rode bofa_chrome_lista.js e espere {fim:true}');
const j = JSON.parse(s);
const out = {itens: j.itens.length, com_pdf: j.itens.filter(x => x.pdf).length, erros: j.erros};
out.api = await Promise.race([navigator.clipboard.writeText(s).then(() => 'ok'), new Promise(r => setTimeout(() => r('timeout'), 8000))]).catch(e => String(e).slice(0, 100));
if (out.api !== 'ok') { const ta = document.createElement('textarea'); ta.value = s; document.body.appendChild(ta); ta.focus(); ta.select(); out.exec = document.execCommand('copy'); ta.remove(); }
if (out.api === 'ok' || out.exec) sessionStorage.removeItem('bofa_lista');
out;
