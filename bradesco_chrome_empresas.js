// Bradesco BBI (portal BlueMatrix) — tabela Companies: rating, preço-alvo, upside e último preço de todas as empresas.
// Rodar em https://bradesco-portal.bluematrix.com/companies (esperar ~7 s). Só DOM: lê a tabela e clica "Next" até o fim
// (25 linhas por página, ~9 páginas). Devolve só as linhas dos papéis de COB, uma por linha:
//   Empresa|TICKER BZ|analista|setor|RATING|alvo|upside|preço
// Gravar a saída num arquivo e rodar `python bba_empresas.py --bradesco ARQ`. Criado em 12/12/2026 (o portal não publica
// modelo em Excel: página do relatório só tem VIEW PDF / DOWNLOAD PDF; página da empresa só rating, alvo e relatórios).
// Substituir COB pela saída de `python bba_empresas.py --tickers --todos` antes de executar.
const COB = new Set([]);
const espera = ms => new Promise(r => setTimeout(r, ms));
if (/sso\.bluematrix/.test(location.host) || /Verification/i.test(document.title)) throw new Error('ACESSO_EXPIRADO: portal pede verificação por e-mail');
const le = () => [...document.querySelectorAll('tbody tr, [role=row]')].map(tr => [...tr.querySelectorAll('td, [role=cell], [role=gridcell]')].map(td => (td.innerText || '').trim().replace(/\s+/g, ' '))).filter(c => c.length >= 8);
for (let i = 0; i < 20 && !le().length; i++) await espera(500);
const tudo = {};
let paginas = 1;
for (; paginas < 20; paginas++) {
  for (const c of le()) tudo[c[1]] = c.slice(0, 8).join('|');
  const prox = [...document.querySelectorAll('button[aria-label="Next"]')].pop();
  if (!prox || prox.disabled || prox.getAttribute('aria-disabled') === 'true') break;
  const antes = (le()[0] || [])[1];
  prox.click(); await espera(2500);
  if ((le()[0] || [])[1] === antes) break;
}
if (!Object.keys(tudo).length) throw new Error('TABELA_VAZIA: nenhuma linha lida em /companies');
'paginas ' + paginas + ' empresas ' + Object.keys(tudo).length + '\n' + Object.entries(tudo).filter(([k]) => COB.has(k.split(' ')[0])).map(([k, v]) => v).join('\n');
