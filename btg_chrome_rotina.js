// Rotina do BTG pelo Chrome do usuário (12/12/2026). Roda via javascript_tool da extensão Claude in Chrome numa aba
// LOGADA de https://www.btgpactual.com/research/latest-documents. Motivo: desde 11/12/2026 o portal devolve
// "Access Denied" ao navegador sem janela do coletor antigo (btg_relatorios.py sem argumentos).
//
// O que faz, em segundo plano (devolve {iniciado:true} na hora; o andamento fica em sessionStorage 'btg_status'):
//   1. confere a sessão (user-info) e lê os últimos 100 documentos da lista do portal;
//   2. pergunta ao receptor local (btg_receptor.py, ws://127.0.0.1:8766) quais ids já estão no índice;
//   3. baixa o PDF INTEIRO de cada relatório novo dos últimos DIAS dias e manda ao receptor (data/btg/pdf/<id>.pdf);
//   4. manda ao receptor a lista dos novos (data/btg/_recebido/lista.txt). O btg_rotina.py extrai o texto e registra.
// Nada além de contagens volta para quem chamou: o e-mail da conta e o token ficam dentro da página.
(() => {
  const DIAS = 3, MAX = 40;
  const API = 'https://api.portal-research.btgpactual.com/research/';
  const st = {inicio: new Date().toISOString(), fim: false, fase: 'início', listados: 0, novos: 0, ok: 0, erros: 0};
  const grava = () => sessionStorage.setItem('btg_status', JSON.stringify(st));
  const receptor = (msg) => new Promise((ok, erro) => {
    const s = new WebSocket('ws://127.0.0.1:8766');
    const t = setTimeout(() => { try { s.close(); } catch (e) {} erro(new Error('RECEPTOR sem resposta em 90 s')); }, 90000);
    s.onopen = () => s.send(JSON.stringify(msg));
    s.onmessage = (e) => { clearTimeout(t); try { s.close(); } catch (x) {} ok(String(e.data)); };
    s.onerror = () => { clearTimeout(t); erro(new Error('RECEPTOR fora do ar (ws://127.0.0.1:8766)')); };
  });
  (async () => {
    try {
      const tok = localStorage.getItem('accessToken');
      const raw = tok && tok.startsWith('"') ? JSON.parse(tok) : tok;
      if (!raw) throw new Error('LOGIN');
      const H = {accept: 'application/json', 'content-type': 'application/json', 'culture-code': 'en_us', 'root-version': '30', authorization: 'Bearer ' + raw};
      const u = await fetch(API + 'user/user-info', {headers: H});
      if (u.status !== 200) throw new Error('LOGIN');
      const email = ((await u.json()) || {}).email;
      if (!email) throw new Error('LOGIN');
      st.fase = 'lista'; grava();
      const r = await fetch(API + 'Document/SimpleFilterImproved?department=ALL&number_of_rows=100&start_number_row=1', {headers: H});
      if (r.status !== 200) throw new Error('lista HTTP ' + r.status);
      const docs = ((await r.json()) || {}).selected_documents || [];
      const conhecidos = new Set(JSON.parse(await receptor({btg: 'conhecidos'})));
      const lim = new Date(Date.now() - DIAS * 864e5).toISOString().slice(0, 10);
      const novos = docs.filter(d => !conhecidos.has(d.document_id) && (d.publish_date || '').slice(0, 10) >= lim)
        .sort((a, b) => String(a.publish_date).localeCompare(String(b.publish_date))).slice(-MAX);   // do mais antigo ao mais novo
      st.listados = docs.length; st.novos = novos.length; st.fase = 'pdf'; grava();
      const metas = [];
      for (const d of novos) {
        const m = {id: d.document_id, d: (d.publish_date || '').slice(0, 10), co: (d.company_sector || '').replace(/\s+/g, ' ').trim(),
                   t: d.title, an: d.main_analyst, rating: d.rating || '', kb: +d.file_size || 0};
        try {
          const p = await fetch(API + 'document/reportDocument?report_id=' + d.document_id + '&email=' + encodeURIComponent(email), {headers: H});
          const j = await p.json();
          if (!j || !j.dataBytes) throw new Error('sem PDF, HTTP ' + p.status);
          const resp = await receptor({id: d.document_id, pdf: j.dataBytes});
          if (!resp.startsWith('ok')) throw new Error(resp);
          st.ok++;
        } catch (e) { m.erro = String(e.message || e).slice(0, 160); st.erros++; }
        metas.push(m); grava();
      }
      st.fase = 'entrega'; grava();
      const resp = await receptor({casa: 'btg', nome: 'lista', txt: JSON.stringify(metas)});
      if (!resp.startsWith('ok')) throw new Error('lista: ' + resp);
      st.fase = 'fim'; st.fim = true; grava();
    } catch (e) { st.erro = String(e.message || e).slice(0, 200); st.fim = true; grava(); }
  })();
  grava();
  return {iniciado: true};
})()
