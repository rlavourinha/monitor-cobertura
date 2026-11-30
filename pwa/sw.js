// Service worker do app do Screening (PWA, 30/11/2026).
// Regra: SEMPRE a rede primeiro (o screening muda de 5 em 5 min no pregão); a cópia guardada só aparece sem internet.
// Guarda só o m.html e os arquivos do app (ícones, manifest); o painel completo (index.html, pesado) não é guardado.
const CACHE = "screening-v1";
const ARQS = ["m.html", "manifest.webmanifest", "icon-192.png", "icon-512.png", "icon-maskable-512.png", "apple-touch-icon.png"];

self.addEventListener("install", (e) => {
  e.waitUntil(caches.open(CACHE).then((c) => c.addAll(ARQS.map((a) => "./" + a))).then(() => self.skipWaiting()));
});

self.addEventListener("activate", (e) => {
  e.waitUntil(caches.keys().then((ks) => Promise.all(ks.filter((k) => k !== CACHE).map((k) => caches.delete(k))))
    .then(() => self.clients.claim()));
});

self.addEventListener("fetch", (e) => {
  const req = e.request;
  if (req.method !== "GET") return;
  const url = new URL(req.url);
  if (url.origin !== location.origin) return;
  const nome = url.pathname.split("/").pop();
  if (!ARQS.includes(nome)) return;                      // index.html e o resto: direto da rede, sem guardar
  const chave = "./" + nome;                             // m.html?v=... e #aba caem na mesma cópia
  e.respondWith(
    fetch(req, { cache: "no-store" })
      .then((r) => {
        if (r.ok) {
          const copia = r.clone();
          caches.open(CACHE).then((c) => c.put(chave, copia));
        }
        return r;
      })
      .catch(() => caches.match(chave))
  );
});
