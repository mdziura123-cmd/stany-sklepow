// Stany sklepów – drobne interakcje panelu (bez zewnętrznych bibliotek)
(function () {
  // podpowiedzi na wykresach + linia celownika
  const tip = document.createElement("div");
  tip.id = "tip";
  document.body.appendChild(tip);
  document.addEventListener("mousemove", (e) => {
    const hit = e.target.closest && e.target.closest("[data-tip]");
    if (!hit) { tip.style.opacity = 0; hideCross(); return; }
    const [title, ...rows] = hit.dataset.tip.split("|");
    tip.innerHTML = "<b>" + esc(title) + "</b>" + rows.map(esc).join("<br>");
    tip.style.opacity = 1;
    const w = tip.offsetWidth, h = tip.offsetHeight;
    let x = e.clientX + 14, y = e.clientY - h - 12;
    if (x + w > window.innerWidth - 8) x = e.clientX - w - 14;
    if (y < 8) y = e.clientY + 16;
    tip.style.left = x + "px"; tip.style.top = y + "px";
    const svg = hit.ownerSVGElement;
    if (svg && hit.dataset.x) {
      const ch = svg.querySelector(".crosshair");
      if (ch) {
        ch.setAttribute("x1", hit.dataset.x); ch.setAttribute("x2", hit.dataset.x);
        ch.setAttribute("y1", svg.dataset.top); ch.setAttribute("y2", svg.dataset.bottom);
        ch.style.opacity = 1;
      }
    }
  });
  function hideCross() { document.querySelectorAll(".crosshair").forEach((c) => (c.style.opacity = 0)); }
  function esc(s) { return s.replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c])); }

  // menu na telefonie
  document.addEventListener("click", (e) => {
    if (e.target.closest("[data-menu]")) { document.body.classList.toggle("menu-open"); }
    else if (e.target.classList.contains("scrim")) { document.body.classList.remove("menu-open"); }
  });

  // gwiazdka „obserwuj” bez przeładowania strony
  document.addEventListener("submit", async (e) => {
    const f = e.target;
    if (!f.matches("form[data-watch]")) return;
    e.preventDefault();
    const btn = f.querySelector(".star");
    try {
      const r = await fetch(f.action, { method: "POST", headers: { Accept: "application/json",
        "Content-Type": "application/x-www-form-urlencoded" }, body: "action=toggle" });
      const j = await r.json();
      btn.classList.toggle("on", j.watched);
      btn.title = j.watched ? "Usuń z obserwowanych" : "Obserwuj";
    } catch (_) { f.submit(); }
  });

  // pole „Szukaj” w każdej tabeli produktów, która go jeszcze nie ma (nazwa, kod, kategoria)
  let auto = 0;
  document.querySelectorAll(".card table").forEach((tbl) => {
    const card = tbl.closest(".card");
    if (!card || card.querySelector("input[data-filter]") || tbl.dataset.nosearch !== undefined) return;
    if (!tbl.querySelector("a.name") || tbl.querySelectorAll("tbody tr").length < 5) return;
    if (!tbl.id) tbl.id = "t-auto-" + (++auto);
    const inp = document.createElement("input");
    inp.type = "search";
    inp.placeholder = "Szukaj nazwy lub kodu…";
    inp.dataset.filter = "#" + tbl.id;
    inp.className = "tbl-search";
    let head = card.querySelector(".card-head");
    if (head) {
      let box = head.querySelector(".actions");
      if (!box) { box = document.createElement("div"); box.className = "actions"; head.appendChild(box); }
      box.prepend(inp);
    } else {
      const wrap = document.createElement("div");
      wrap.className = "card-head";
      wrap.appendChild(inp);
      card.prepend(wrap);
    }
  });

  // filtrowanie tabel na bieżąco
  document.querySelectorAll("input[data-filter]").forEach((inp) => {
    const tbls = document.querySelectorAll(inp.dataset.filter);
    if (!tbls.length) return;
    inp.addEventListener("input", () => {
      const q = inp.value.trim().toLowerCase();
      const words = q.split(/\s+/).filter(Boolean);
      tbls.forEach((tbl) => tbl.querySelectorAll("tbody tr").forEach((tr) => {
        const txt = tr.textContent.toLowerCase();
        tr.style.display = words.every((w) => txt.includes(w)) ? "" : "none";
      }));
    });
  });

  // odświeżanie paska postępu pobierania
  const run = document.querySelector("[data-running]");
  if (run) {
    const t = setInterval(async () => {
      try {
        const s = await (await fetch("/status")).json();
        if (!s.running) { clearInterval(t); location.reload(); return; }
        const txt = run.querySelector("[data-run-text]");
        if (txt) txt.textContent = [s.source, s.page ? "strona " + s.page : "", s.found ? s.found + " produktów" : ""]
          .filter(Boolean).join(" · ");
      } catch (_) {}
    }, 4000);
  }
})();

// ---------------------------------------------------------------- interaktywne kafelki
(() => {
  const dlg = document.getElementById("kpi-dialog");
  const flash = (el) => {
    el.scrollIntoView({behavior: "smooth", block: "start"});
    el.classList.remove("flash"); void el.offsetWidth; el.classList.add("flash");
  };
  const openKpi = (tile, query) => {
    const target = document.querySelector(tile.dataset.kpiTarget);
    if (!target) return;
    const hiddenSrc = !!target.closest(".kpi-src") || target.matches(".grid") && !target.querySelector(":scope > :not(.kpi-src)");
    const tables = target.matches("table") ? [target] : [...target.querySelectorAll("table")];
    if (!dlg || (!tables.length && !hiddenSrc)) { flash(target); return; }
    const body = document.getElementById("kd-body"), search = document.getElementById("kd-search");
    const LIMIT = 300;
    body.innerHTML = "";
    let total = 0, shown = 0;
    tables.forEach((table) => {
      const copy = table.cloneNode(true);
      copy.removeAttribute("id");
      copy.querySelectorAll("[id]").forEach((e) => e.removeAttribute("id"));
      copy.querySelectorAll("tbody tr").forEach((tr) => {
        tr.style.display = "";
        if (tile.dataset.kpiRows && !tr.matches(tile.dataset.kpiRows)) tr.remove();
      });
      const rows = [...copy.querySelectorAll("tbody tr")];
      if (!rows.length) return;
      total += rows.length;
      rows.slice(Math.max(0, LIMIT - shown)).forEach((tr) => tr.remove());
      shown += Math.min(rows.length, Math.max(0, LIMIT - shown));
      if (tables.length > 1) {   // kilka tabel – nad każdą jej nagłówek (h3 nad tabelą albo tytuł sekcji)
        const wrap = table.closest(".tbl-wrap");
        let h = wrap && wrap.previousElementSibling && wrap.previousElementSibling.matches("h3") ? wrap.previousElementSibling : null;
        if (!h) h = table.closest("section")?.querySelector(".card-head h2");
        if (h) { const cap = document.createElement("h4"); cap.className = "kd-cap"; cap.textContent = h.textContent.trim(); body.appendChild(cap); }
      }
      body.appendChild(copy);
    });
    if (!total) {
      // pusta lista: pokaż komunikat z ukrytej sekcji (np. „Nic nie zniknęło”)
      const msgs = [...target.querySelectorAll(".empty, .card-body .hint, .alert")].map((e) => e.cloneNode(true));
      body.innerHTML = "";
      if (msgs.length) msgs.forEach((m) => { m.style.margin = "14px 18px"; body.appendChild(m); });
      else body.innerHTML = '<p class="muted" style="padding:16px 18px">Brak pozycji w tym okresie.</p>';
    }
    const rows = {length: total};
    document.getElementById("kd-title").textContent = tile.dataset.kpiTitle || "";
    const v = tile.querySelector(".value")?.textContent.trim() || "";
    document.getElementById("kd-sub").textContent =
      v + (total > LIMIT ? ` · pokazano ${LIMIT} z ${total} pozycji` : ` · ${total} pozycji`);
    search.value = query || "";
    search.parentElement.style.display = rows.length > 6 || query ? "" : "none";
    const go = document.getElementById("kd-go");
    go.style.display = hiddenSrc ? "none" : "";
    go.onclick = () => { dlg.close(); flash(target); };
    dlg.showModal();
    if (query) search.dispatchEvent(new Event("input"));
  };
  // do użycia z innych miejsc strony (np. znaczniki producentów w „Ten tydzień”)
  window.openKpiDialog = (target, title, query) => {
    const fake = document.createElement("div");
    fake.dataset.kpiTarget = target;
    fake.dataset.kpiTitle = title;
    openKpi(fake, query);
  };
  document.querySelectorAll(".kpi[data-kpi-target]").forEach((tile) => {
    tile.addEventListener("click", () => openKpi(tile));
    tile.addEventListener("keydown", (e) => {
      if (e.key === "Enter" || e.key === " ") { e.preventDefault(); openKpi(tile); }
    });
  });
  if (!dlg) return;
  document.getElementById("kd-close").addEventListener("click", () => dlg.close());
  dlg.addEventListener("click", (e) => { if (e.target === dlg) dlg.close(); });
  dlg.addEventListener("keydown", (e) => { if (e.key === "Escape") { e.preventDefault(); dlg.close(); } });
  document.getElementById("kd-search").addEventListener("input", (e) => {
    const words = e.target.value.trim().toLowerCase().split(/\s+/).filter(Boolean);
    dlg.querySelectorAll("#kd-body tbody tr").forEach((tr) => {
      const t = tr.textContent.toLowerCase();
      tr.style.display = words.every((w) => t.includes(w)) ? "" : "none";
    });
  });
})();

// ---------------------------------------------------------------- nowe dane → odświeżenie otwartej strony
(() => {
  const rev = document.body.dataset.rev;
  if (rev === undefined) return;
  let stale = false, toast = null;
  const busy = () => document.querySelector("dialog[open]") ||
    (document.activeElement && /^(INPUT|TEXTAREA|SELECT)$/.test(document.activeElement.tagName));
  const showToast = () => {
    if (toast) return;
    toast = document.createElement("button");
    toast.type = "button";
    toast.className = "fresh-toast";
    toast.textContent = "Są nowe dane – kliknij, aby odświeżyć";
    toast.addEventListener("click", () => location.reload());
    document.body.appendChild(toast);
  };
  const refreshIfIdle = () => {
    if (!stale) return;
    if (document.visibilityState === "visible" && !busy()) location.reload();
    else showToast();
  };
  const check = async () => {
    if (stale) return refreshIfIdle();
    try {
      const s = await (await fetch("/status", {cache: "no-store"})).json();
      if (s.running) return;                       // pobieranie trwa – odświeżymy po jego końcu
      if (String(s.rev) !== String(rev)) { stale = true; refreshIfIdle(); }
    } catch (_) {}
  };
  setInterval(check, 60000);
  document.addEventListener("visibilitychange", () => { if (document.visibilityState === "visible") check(); });
  window.addEventListener("pageshow", (e) => { if (e.persisted) check(); });   // powrót przyciskiem „Wstecz”
})();

// ---------------------------------------------------------------- kafelki Pulpitu: wykres i lista w okienku
(() => {
  const dlg = document.getElementById("tile-dialog");
  if (!dlg || !dlg.showModal) return;          // bez okienek kafelek działa jak zwykły link
  const body = document.getElementById("tl-body"), title = document.getElementById("tl-title");
  let key = null, days = 30, sel = null, req = 0, timer = null;

  const get = async (params) => {
    const r = await fetch(`/tile/${key}?` + new URLSearchParams(params), {cache: "no-store"});
    if (r.redirected) { location.reload(); throw new Error("login"); }   // wygasła sesja
    if (!r.ok) throw new Error(r.status);
    return r.text();
  };
  const fail = (box) => { box.innerHTML = '<p class="muted tl-empty">Nie udało się wczytać danych. Spróbuj ponownie.</p>'; };

  const load = async () => {
    const my = ++req;
    clearTimeout(timer);
    sel = null;
    body.classList.add("loading");
    try {
      const html = await get({days, w: Math.round(body.clientWidth - 28)});
      if (my !== req) return;
      body.innerHTML = html;
    } catch (_) { if (my === req) fail(body); }
    if (my === req) body.classList.remove("loading");
  };
  const loadList = async () => {
    const my = ++req, box = body.querySelector(".tl-list");
    if (!box) return;
    box.classList.add("loading");
    try {
      const html = await get(sel === null ? {days, list: 1} : {days, list: 1, sel});
      if (my === req) box.innerHTML = html;
    } catch (_) { if (my === req) fail(box); }
    if (my === req) box.classList.remove("loading");
  };
  const hits = () => [...body.querySelectorAll(".phit")];
  const select = (hit, wait) => {
    if (!hit || hit.dataset.key === sel) return;
    sel = hit.dataset.key;
    body.querySelector("[data-tl-title]").textContent = hit.dataset.title;
    body.querySelector("[data-tl-text]").textContent = hit.dataset.text;
    body.querySelector(".chart.pick").classList.add("has-sel");
    body.querySelectorAll(".pbar, .pt, .phit").forEach((e) => e.classList.toggle("sel", e.dataset.key === sel));
    body.querySelector(".tl-clear").hidden = false;
    req++;                                       // starsza odpowiedź nie może nadpisać nowszego wyboru
    clearTimeout(timer);
    timer = setTimeout(loadList, wait);
  };
  const clear = () => {
    sel = null;
    clearTimeout(timer);
    const a = body.querySelector("[data-tl-title]"), b = body.querySelector("[data-tl-text]");
    a.textContent = a.dataset.tlTitle;
    b.textContent = b.dataset.tlText;
    body.querySelector(".chart.pick").classList.remove("has-sel");
    body.querySelectorAll(".sel").forEach((e) => e.classList.remove("sel"));
    body.querySelector(".tl-clear").hidden = true;
    loadList();
  };
  const step = (n) => {
    const h = hits();
    if (!h.length) return;
    const i = h.findIndex((e) => e.dataset.key === sel);
    const full = Math.max(0, h.map((e) => "full" in e.dataset).lastIndexOf(true));   // zaczynamy od ostatniego pełnego dnia
    const next = i < 0 ? (n < 0 ? full : 0) : Math.min(h.length - 1, Math.max(0, i + n));
    select(h[next], 200);
  };

  document.querySelectorAll("a.stat[data-tile]").forEach((a) => a.addEventListener("click", (e) => {
    if (e.ctrlKey || e.metaKey || e.shiftKey) return;
    e.preventDefault();
    key = a.dataset.tile;
    title.textContent = a.querySelector(".s-lab").textContent.trim().replace(/ (wczoraj|ostatni pełny dzień)$/, "").replace(/ \(\d+ dni\)$/, " (szacunek)");
    body.innerHTML = '<p class="muted tl-empty">Wczytuję…</p>';
    dlg.showModal();
    load();
  }));
  body.addEventListener("click", (e) => {
    const d = e.target.closest("[data-tile-days]"), s = e.target.closest("[data-tile-step]");
    if (d) { days = +d.dataset.tileDays; load(); }
    else if (s) step(+s.dataset.tileStep);
    else if (e.target.closest("[data-tile-clear]")) clear();
    else if (e.target.closest(".phit")) select(e.target.closest(".phit"), 0);
  });
  // przeciąganie palcem albo myszą po wykresie
  let drag = false;
  body.addEventListener("pointerdown", (e) => { drag = !!e.target.closest(".chart.pick"); });
  body.addEventListener("pointermove", (e) => {
    if (!drag || !e.buttons) return;
    const el = document.elementFromPoint(e.clientX, e.clientY);
    select(el && el.closest(".phit"), 250);
  });
  ["pointerup", "pointercancel"].forEach((n) => document.addEventListener(n, () => { drag = false; }));
  dlg.addEventListener("keydown", (e) => {
    if (e.key === "ArrowLeft" || e.key === "ArrowRight") { e.preventDefault(); step(e.key === "ArrowLeft" ? -1 : 1); }
  });
  dlg.addEventListener("click", (e) => { if (e.target === dlg) dlg.close(); });
  dlg.addEventListener("close", () => { req++; clearTimeout(timer); });
  document.getElementById("tl-close").addEventListener("click", () => dlg.close());
})();

// ---------------------------------------------------------------- jeden zakres dat dla wszystkich zakładek
// Wybrany okres (np. 30 dni) zapamiętuje przeglądarka; zakładka otwarta bez ?period= od razu go używa,
// o ile ma taki przycisk (np. „Pora dnia” nie ma „1 dzień”).
(function () {
  const KEY = "stany-period";
  const seg = document.querySelector(".seg[data-period]");
  if (!seg) return;
  const per = (a) => (/[?&]period=([^&#]+)/.exec(a.getAttribute("href") || "") || [])[1];
  const save = (v) => { try { if (v) localStorage.setItem(KEY, v); } catch (e) { /* tryb prywatny */ } };
  seg.querySelectorAll("a").forEach((a) => a.addEventListener("click", () => save(per(a))));
  const inUrl = (/[?&]period=([^&#]+)/.exec(location.search) || [])[1];
  if (inUrl) { save(inUrl); return; }
  let saved = null;
  try { saved = localStorage.getItem(KEY); } catch (e) { return; }
  const on = seg.querySelector("a.on");
  const want = saved && [...seg.querySelectorAll("a")].find((a) => per(a) === saved);
  if (want && want !== on) location.replace(want.href + location.hash);
})();
