// スパ2X 対戦データベース（静的サイト / data/db.json を読む）
const $ = (s) => document.querySelector(s);
const $$ = (s) => document.querySelectorAll(s);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const hms = (t) => { const h = Math.floor(t / 3600), m = Math.floor(t / 60) % 60, s = t % 60;
  return (h ? h + ":" + String(m).padStart(2, "0") : m) + ":" + String(s).padStart(2, "0"); };
const pct = (w, l) => (w + l ? (100 * w / (w + l)).toFixed(1) + "%" : "-");
const norm = (s) => String(s ?? "").normalize("NFKC").toLowerCase().trim();
const href = (o) => "#" + new URLSearchParams(Object.entries(o).filter(([, v]) => v !== "" && v != null)).toString();

let D, P = {}, C = {}, E = {}, V = {}, A = {}, byName = {}, byAlias = {};

// キャラは「キャラID:版」のキーで扱う（例: guile:X, guile:S）。S版＝スーパーコンボゲージなしのSキャラ
// Hyper SF2 の回だけ、ノーマル（N）・ダッシュ（D）・ターボ（T）もある
const VERS = ["X", "S", "N", "D", "T"];
const ck = (c, v) => (c ? c + ":" + (VERS.includes(v) ? v : "X") : null);
const baseOf = (k) => k?.split(":")[0];
const cname = (k) => { const [b, v] = (k || "").split(":"); return (v && v !== "X" ? v : "") + (C[b]?.name_ja ?? b ?? "?"); };
const csort = (k) => { const [b, v] = k.split(":"); return (C[b]?.sort ?? 99) * VERS.length + Math.max(0, VERS.indexOf(v)); };
// 選択値: "guile"（X・S両方）/ "guile:X" / "guile:S"
const cmatch = (sel, k) => !sel || k === sel || (!sel.includes(":") && baseOf(k) === sel);
// そのキャラに実際にある版（init で決める）。1種類だけなら表示しない
const versOf = {};
const versLabel = (id) => (versOf[id]?.length > 1 ? `（${versOf[id].join("・")}）` : "");
const selName = (sel) => (sel.includes(":") ? cname(sel) : (C[sel]?.name_ja ?? sel) + versLabel(sel));

// 1試合を「ある選手の視点」に分解（集計と絞り込みの共通単位）
function sides(m) {
  const k1 = ck(m.c1, m.v1), k2 = ck(m.c2, m.v2);
  return [
    { m, p: m.p1, c: k1, op: m.p2, oc: k2, won: m.w == null ? null : m.w === 1 },
    { m, p: m.p2, c: k2, op: m.p1, oc: k1, won: m.w == null ? null : m.w === 2 },
  ];
}
const eventOf = (m) => E[V[m.v]?.e] || {};
function record(list) {
  const w = list.filter((s) => s.won === true).length, l = list.filter((s) => s.won === false).length;
  return { n: list.length, w, l, rate: w + l ? w / (w + l) : -1 };
}
function groupBy(list, key) {
  const g = new Map();
  for (const x of list) { const k = key(x); if (k == null) continue; if (!g.has(k)) g.set(k, []); g.get(k).push(x); }
  return g;
}

// ---- 表示部品 ----
const plLink = (id) => `<a class="pl" href="${href({ view: "player", name: P[id] })}">${esc(P[id] ?? "?")}</a>`;
const aka = (a) => (a ? ` <span class="aka">${esc(a)}</span>` : "");  // 別名で出場した試合の、画面に出ていた名前
const chLink = (k) => (k ? `<a class="cl" href="${href({ view: "matchup", a: k })}">${esc(cname(k))}</a>` : "?");
const evLink = (e) => `<a class="pl" href="${href({ view: "matches", eid: e.id })}">${esc(e.name)}</a>`;
const recCells = (r) => `<td class="r">${r.n}</td><td class="r">${r.w}</td><td class="r">${r.l}</td><td class="r">${pct(r.w, r.l)}</td>`;
// 手元の動画ファイルから登録した動画（IDが file- で始まる）はYouTubeのIDが無いので、リンクにしない
const isTwitch = (id) => /^v\d{8,}$/.test(id);   // Twitchの動画のIDは「v＋数字」
const videoUrl = (id, t) => isTwitch(id) ? `https://www.twitch.tv/videos/${id.slice(1)}${t == null ? "" : `?t=${t}s`}`
  : `https://www.youtube.com/watch?v=${encodeURIComponent(id)}${t == null ? "" : `&t=${t}s`}`;
const ytLink = (id, label, t) => id.startsWith("file-") ? `<span class="ts">${label}</span>`
  : `<a class="ts" href="${videoUrl(id, t)}" target="_blank" rel="noopener">${label}</a>`;
const empty = (cols, msg = "該当するデータはありません") => `<tr><td colspan="${cols}" class="empty">${msg}</td></tr>`;

function matchRow({ m }) {
  const e = eventOf(m), r1 = m.w === 1 ? "win" : m.w === 2 ? "lose" : "", r2 = m.w === 2 ? "win" : m.w === 1 ? "lose" : "";
  return `<tr>
    <td class="ch">${esc(e.held_on || "")}</td>
    <td class="vt" title="${esc(e.name)}">${e.id ? evLink(e) : ""}</td>
    <td>${ytLink(m.v, hms(m.t), m.t)}${m.n ? ` <span class="warn" title="要確認：${esc(m.n)}">要確認</span>` : ""}${m.x ? ` <span class="ch">エキシビション</span>` : ""}</td>
    <td class="r side1 ${r1}">${plLink(m.p1)}${aka(m.a1)} <span class="ch">${chLink(ck(m.c1, m.v1))}</span></td>
    <td class="vs">${m.w === 1 ? "○ - ●" : m.w === 2 ? "● - ○" : "vs"}</td>
    <td class="side2 ${r2}"><span class="ch">${chLink(ck(m.c2, m.v2))}</span> ${plLink(m.p2)}${aka(m.a2)}</td>
    <td class="ch">${m.s1 != null ? m.s1 + " - " + m.s2 : ""}</td></tr>`;
}

// ---- 試合一覧の表示（件数で区切る。一度に全部出すと重くなるため） ----
const LIMITS = [100, 300, 1000, 0];  // 0 は「すべて」
let limit = 1000, page = 0, paintMatches = () => {};
try { const v = localStorage.getItem("matchLimit"); if (v !== null && LIMITS.includes(Number(v))) limit = Number(v); } catch { /* 保存できない環境では既定のまま */ }
// view の中の tbody に hits を表示し、.pager に件数の切り替えとページ送りを出す
function showMatches(view, tbody, hits, msg) {
  page = 0;
  paintMatches = () => {
    const size = limit || hits.length || 1, pages = Math.max(1, Math.ceil(hits.length / size));
    page = Math.min(Math.max(page, 0), pages - 1);
    const from = page * size, part = hits.slice(from, from + size);
    $(tbody).innerHTML = part.map(matchRow).join("") || empty(7, msg);
    const html = `<label>表示件数<select class="limit">${LIMITS.map((n) => `<option value="${n}"${n === limit ? " selected" : ""}>${n || "すべて"}</option>`).join("")}</select></label>`
      + (hits.length ? `<span>${from + 1}〜${from + part.length} / ${hits.length} 試合</span>` : "")
      + (pages > 1 ? `<button type="button" data-page="-1"${page ? "" : " disabled"}>← 前へ</button><span>${page + 1} / ${pages} ページ</span><button type="button" data-page="1"${page < pages - 1 ? "" : " disabled"}>次へ →</button>` : "");
    $$(view + " .pager").forEach((e, i) => { e.innerHTML = i && pages < 2 ? "" : html; });  // 1ページで済むときは下側を出さない
  };
  paintMatches();
}
function initPager() {
  addEventListener("change", (ev) => {
    if (!ev.target.matches?.(".pager .limit")) return;
    limit = Number(ev.target.value); page = 0;
    try { localStorage.setItem("matchLimit", limit); } catch { /* その場だけ変える */ }
    paintMatches();
  });
  addEventListener("click", (ev) => {
    const b = ev.target.closest?.(".pager button");
    if (!b) return;
    const view = b.closest(".view");
    page += Number(b.dataset.page);
    paintMatches();
    view.querySelector(".pager").scrollIntoView({ block: "start" });
  });
}

// ---- 試合検索 ----
// 空白で区切った語が、イベント名かシリーズ名にすべて含まれれば該当（「木曜 東西戦」で「木曜東西戦」も出る）
function eventMatches(e, q) {
  const t = [e.name, e.series].map((s) => norm(s).replace(/\s+/g, "")).join("\n");
  return q.split(/\s+/).every((w) => t.includes(w));
}

// 入力した名前 → 選手IDの一覧。登録名と同じならその選手だけ、違えば別名（大文字小文字・全角半角の違いも）で探す
function findPlayers(name) {
  const s = name?.trim();
  return !s ? [] : byName[s] != null ? [byName[s]] : byAlias[norm(s)] || [];
}

function searchMatches(f) {
  const q = norm(f.event), pid = findPlayers(f.player), oid = findPlayers(f.opp);
  const wantP = !!f.player?.trim(), wantO = !!f.opp?.trim();
  const hits = [];
  for (const m of D.matches) {
    const e = eventOf(m);
    if (f.eid && String(e.id) !== String(f.eid)) continue;
    if (!eventMatches(e, q)) continue;
    if (f.unsure && !m.n) continue;
    // 1P・2Pのどちらの視点でも条件を満たせば該当
    const s = sides(m).find((s) =>
      (!wantP || pid.includes(s.p)) && cmatch(f.char, s.c) &&
      (!wantO || oid.includes(s.op)) && cmatch(f.oppchar, s.oc));
    if (s) hits.push(s);
  }
  return hits;
}

function renderMatches() {
  const f = Object.fromEntries(new FormData($("#filters")));
  history.replaceState(null, "", href({ view: "matches", ...f }));
  const hits = searchMatches(f);
  const parts = [`<b>${hits.length}</b> 試合`];
  if (f.eid && E[f.eid]) parts.push(`<span class="chip">${esc(E[f.eid].held_on || "")} ${esc(E[f.eid].name)}<a href="#" id="clear-eid" title="解除">×</a></span>`);
  // 選手・キャラを指定したときは、その視点の戦績を出す
  const label = (s) => { const n = findPlayers(s).map((p) => P[p]).join("・"); return n && n !== s.trim() ? `${s.trim()}（登録名: ${n}）` : s?.trim(); };
  if (f.opp?.trim() && !findPlayers(f.opp).length) parts.push(`「${esc(f.opp)}」という選手は見つかりません`);
  else if (f.opp?.trim() && byName[f.opp.trim()] == null) parts.push(`対戦相手 ${esc(label(f.opp))}`);
  if (f.player?.trim() && !findPlayers(f.player).length) parts.push(`「${esc(f.player)}」という選手は見つかりません`);
  else if (f.player?.trim() || f.char) {
    const r = record(hits), who = [label(f.player), f.char && selName(f.char)].filter(Boolean).join(" / ");
    parts.push(`${esc(who)}：<b>${r.w}</b>勝 <b>${r.l}</b>敗（勝率 ${pct(r.w, r.l)}）`);
  }
  $("#match-summary").innerHTML = parts.join("　");
  $("#clear-eid")?.addEventListener("click", (ev) => { ev.preventDefault(); $("#filters [name=eid]").value = ""; renderMatches(); });
  showMatches("#matches", "#match-rows", hits, "該当する試合はありません");
}

// ---- イベント ----
function renderEvents() {
  const q = norm($("#event-search").value);
  const byEvent = groupBy(D.matches, (m) => V[m.v]?.e);
  const rows = D.events.filter((e) => eventMatches(e, q)).map((e) => {
    const ms = byEvent.get(e.id) || [], ppl = new Set(ms.flatMap((m) => [m.p1, m.p2]));
    const vids = D.videos.filter((v) => v.e === e.id);
    return `<tr><td class="ch">${esc(e.held_on || "")}</td><td>${evLink(e)}</td><td class="ch">${esc(e.series || "")}</td>
      <td class="ch">${esc(e.format || "")}</td><td class="r">${ms.length}</td><td class="r">${ppl.size}</td>
      <td>${vids.map((v, i) => ytLink(v.id, vids.length > 1 ? "Part" + (i + 1) : v.id.startsWith("file-") ? "—" : isTwitch(v.id) ? "Twitch" : "YouTube")).join(" ")}</td></tr>`;
  });
  $("#event-rows").innerHTML = rows.join("") || empty(7, "該当するイベントはありません");
}

// ---- プレイヤー ----
const sortState = {};
function sortRows(view, rows, defKey = "n") {
  const { k = defKey, dir = -1 } = sortState[view] || {};
  return rows.sort((a, b) => (a[k] < b[k] ? -1 : a[k] > b[k] ? 1 : 0) * dir || b.n - a.n);
}
const allSides = () => D.matches.flatMap(sides);

function renderPlayers() {
  const q = norm($("#player-search").value);
  const rows = [...groupBy(allSides(), (s) => s.p)].map(([p, list]) => ({
    p, name: P[p], ...record(list), ev: new Set(list.map((s) => V[s.m.v]?.e)).size,
    top: [...groupBy(list, (s) => s.c)].map(([c, l]) => [c, l.length]).sort((a, b) => b[1] - a[1]),
    hit: q && !norm(P[p]).includes(q) ? A[p]?.find((a) => norm(a).includes(q)) : null,
  })).filter((r) => !q || r.hit || norm(r.name).includes(q));
  $("#player-rows").innerHTML = sortRows("players", rows).map((r) => `<tr>
    <td>${plLink(r.p)}${r.hit ? ` <span class="ch">（別名: ${esc(r.hit)}）</span>` : ""}</td>${recCells(r)}<td class="r">${r.ev}</td>
    <td class="ch">${r.top.slice(0, 4).map(([c, n]) => `<a class="cl" href="${href({ view: "matches", player: r.name, char: c })}">${esc(cname(c))}</a> ${n}`).join("、")}</td></tr>`).join("")
    || empty(7, "該当するプレイヤーはいません");
}

function renderPlayer(h) {
  const pid = byName[h.name];
  $("#pd-name").textContent = h.name || "";
  if (pid == null) { $("#pd-stats").innerHTML = "このプレイヤーは見つかりません"; ["#pd-chars", "#pd-opps", "#pd-events"].forEach((s) => ($(s).innerHTML = "")); return; }
  const mine = allSides().filter((s) => s.p === pid), r = record(mine);
  const evs = groupBy(mine, (s) => V[s.m.v]?.e);
  $("#pd-stats").innerHTML = `<div>試合<b>${r.n}</b></div><div>勝敗<b>${r.w}-${r.l}</b></div><div>勝率<b>${pct(r.w, r.l)}</b></div><div>出場イベント<b>${evs.size}</b></div>`;
  const table = (g, label, link) => [...g].map(([k, l]) => ({ k, ...record(l) })).sort((a, b) => b.n - a.n)
    .map((x) => `<tr><td>${label(x.k)}</td>${recCells(x).replace(`<td class="r">${x.n}</td>`, `<td class="r"><a class="pl" href="${link(x.k)}">${x.n}</a></td>`)}</tr>`).join("") || empty(5);
  $("#pd-chars").innerHTML = table(groupBy(mine, (s) => s.c), chLink, (c) => href({ view: "matches", player: h.name, char: c }));
  $("#pd-opps").innerHTML = table(groupBy(mine, (s) => s.op), plLink, (o) => href({ view: "matches", player: h.name, opp: P[o] }));
  $("#pd-events").innerHTML = [...evs].map(([e, l]) => ({ e: E[e], ...record(l) }))
    .sort((a, b) => String(b.e?.held_on).localeCompare(String(a.e?.held_on)))
    .map((x) => `<tr><td class="ch">${esc(x.e?.held_on || "")}</td><td><a class="pl" href="${href({ view: "matches", eid: x.e?.id, player: h.name })}">${esc(x.e?.name)}</a></td>
      <td class="r">${x.n}</td><td class="r">${x.w}</td><td class="r">${x.l}</td></tr>`).join("") || empty(5);
  $("#pd-all").href = href({ view: "matches", player: h.name });
}

// ---- キャラクター ----
function renderChars() {
  const rows = [...groupBy(allSides(), (s) => s.c)].map(([c, list]) => ({
    c, sort: csort(c), ...record(list),
    top: [...groupBy(list, (s) => s.p)].map(([p, l]) => [p, l.length]).sort((a, b) => b[1] - a[1]),
  }));
  $("#char-rows").innerHTML = sortRows("chars", rows).map((r) => `<tr>
    <td>${chLink(r.c)}</td>${recCells(r)}
    <td class="ch">${r.top.slice(0, 4).map(([p, n]) => `<a class="pl" href="${href({ view: "matches", player: P[p], char: r.c })}">${esc(P[p])}</a> ${n}`).join("、")}</td></tr>`).join("")
    || empty(6);
}

// ---- キャラ対戦表（組み合わせ） ----
function renderMatchup(h) {
  const a = h.a || "", b = h.b || "", split = h.split === "1", sel = $("#mu-form [name=series]");
  sel.value = h.series || "";
  if (sel.selectedIndex < 0) sel.value = "";  // URLに無いシリーズ名が入っていたら「すべて」
  const series = sel.value, keep = { series, split: split ? "1" : "" };  // 表の中のリンクでも絞り込みを引き継ぐ
  $("#mu-form [name=a]").value = a; $("#mu-form [name=b]").value = b; $("#mu-form [name=split]").checked = split;
  const S = allSides().filter((s) => s.c && s.oc && (!series || eventOf(s.m).series === series));

  if (a && b) {  // 特定の組み合わせ
    const list = S.filter((s) => cmatch(a, s.c) && cmatch(b, s.oc)), r = record(list);
    const seen = new Set(), uniq = list.filter((s) => !seen.has(s.m.id) && seen.add(s.m.id));
    $("#mu-summary").innerHTML = a === b ? `${esc(selName(a))} の同キャラ戦 <b>${uniq.length}</b> 試合`
      : `${esc(selName(a))} 対 ${esc(selName(b))}：<b>${r.n}</b>試合、${esc(selName(a))}側の <b>${r.w}</b>勝 <b>${r.l}</b>敗（勝率 ${pct(r.w, r.l)}）`;
    $("#mu-body").innerHTML = `<div class="pager"></div><div class="table-wrap"><table><thead><tr><th>開催日</th><th class="evh">イベント<span class="grip" title="ドラッグで幅を変更（ダブルクリックで元に戻す）"></span></th><th>時刻</th><th class="r">1P</th><th></th><th>2P</th><th>スコア</th></tr></thead>
      <tbody id="mu-rows"></tbody></table></div><div class="pager"></div>`;
    showMatches("#matchup", "#mu-rows", uniq, "この組み合わせの試合はありません");
  } else if (a) {  // あるキャラの相手キャラ別成績（相手はX/Sを分けて表示）
    const mine = S.filter((s) => cmatch(a, s.c));
    const rows = [...groupBy(mine, (s) => s.oc)].map(([c, l]) => ({ c, ...record(l) })).sort((x, y) => y.n - x.n);
    const r = record(mine);
    $("#mu-summary").innerHTML = `${esc(selName(a))} の相手キャラ別成績（全体 ${r.w}勝 ${r.l}敗・勝率 ${pct(r.w, r.l)}）`;
    $("#mu-body").innerHTML = `<div class="table-wrap"><table><thead><tr><th>相手キャラ</th><th class="r">試合</th><th class="r">勝</th><th class="r">敗</th><th class="r">勝率</th><th></th></tr></thead>
      <tbody>${rows.map((x) => `<tr><td>${esc(cname(x.c))}</td>${recCells(x)}<td><a class="pl" href="${href({ view: "matchup", a, b: x.c, ...keep })}">試合を見る</a></td></tr>`).join("") || empty(6)}</tbody></table></div>`;
  } else {  // 全体の対戦表（行キャラから見た勝敗）。split でX版とS版を分ける
    const key = (k) => (split ? k : baseOf(k)), label = (k) => (split ? cname(k) : C[k]?.name_ja ?? k);
    const used = [...new Set(S.map((s) => key(s.c)))].sort((x, y) => csort(split ? x : x + ":X") - csort(split ? y : y + ":X"));
    const cell = new Map(); for (const s of S) { const k = key(s.c) + "|" + key(s.oc); if (!cell.has(k)) cell.set(k, []); cell.get(k).push(s); }
    $("#mu-summary").innerHTML = "行のキャラから見た勝敗です。マスをクリックするとその組み合わせの試合を表示します。";
    $("#mu-body").innerHTML = used.length ? `<div class="table-wrap"><table class="matrix"><thead><tr><th></th>${used.map((c) => `<th>${esc(label(c))}</th>`).join("")}</tr></thead><tbody>
      ${used.map((x) => `<tr><th class="row">${esc(label(x))}</th>${used.map((y) => {
        const l = cell.get(x + "|" + y); if (!l) return "<td></td>";
        const to = href({ view: "matchup", a: x, b: y, ...keep });
        if (x === y) return `<td class="self"><a href="${to}">${new Set(l.map((s) => s.m.id)).size}戦</a></td>`;
        const r = record(l), t = r.w + r.l ? r.w / (r.w + r.l) : 0.5;
        const bg = `color-mix(in srgb, ${t >= 0.5 ? "var(--p1)" : "var(--p2)"} ${Math.round(Math.abs(t - 0.5) * 70)}%, transparent)`;
        return `<td><a style="background:${bg}" title="${esc(label(x))} 対 ${esc(label(y))}：${r.w}勝${r.l}敗" href="${to}">${r.w}-${r.l}</a></td>`;
      }).join("")}</tr>`).join("")}</tbody></table></div>` : `<p class="empty">データがありません</p>`;
  }
  history.replaceState(null, "", href({ view: "matchup", a, b, ...keep }));
}

// ---- イベント欄の幅（見出しの右端をドラッグ。次に開いたときも同じ幅にする） ----
function setEventWidth(w) {
  const root = document.documentElement;
  root.classList.toggle("ev-fixed", !!w);
  if (w) root.style.setProperty("--ev-w", w + "px");
  try { w ? localStorage.setItem("evWidth", w) : localStorage.removeItem("evWidth"); } catch { /* 保存できない環境では、その場だけ変える */ }
}
function initEventWidth() {
  let saved = 0;
  try { saved = Number(localStorage.getItem("evWidth")) || 0; } catch { /* 同上 */ }
  if (saved) setEventWidth(saved);
  addEventListener("pointerdown", (ev) => {
    const grip = ev.target.closest?.(".grip");
    if (!grip) return;
    ev.preventDefault();
    const x0 = ev.clientX, w0 = grip.parentElement.offsetWidth;
    const move = (e) => setEventWidth(Math.round(Math.min(900, Math.max(80, w0 + e.clientX - x0))));
    const end = () => { grip.classList.remove("on"); removeEventListener("pointermove", move); removeEventListener("pointerup", end); removeEventListener("pointercancel", end); };
    grip.classList.add("on");
    addEventListener("pointermove", move); addEventListener("pointerup", end); addEventListener("pointercancel", end);
  });
  addEventListener("dblclick", (ev) => { if (ev.target.closest?.(".grip")) setEventWidth(0); });
}

// ---- 画面切り替え ----
const renderers = {
  matches: (h) => {
    for (const el of $("#filters").elements) {
      if (!el.name) continue;
      if (el.type === "checkbox") el.checked = h[el.name] === el.value; else el.value = h[el.name] || "";
    }
    renderMatches();
  },
  events: renderEvents, players: renderPlayers, player: renderPlayer, chars: renderChars, matchup: renderMatchup,
};
function route() {
  const h = Object.fromEntries(new URLSearchParams(location.hash.slice(1)));
  // 旧形式・キャラ名リンク（#view=chars&c=xxx）はそのキャラの対戦表へ
  if (h.view === "chars" && h.c) { location.replace(href({ view: "matchup", a: h.c })); return; }
  const view = renderers[h.view] ? h.view : "matches";
  $$(".view").forEach((e) => e.classList.toggle("on", e.id === view));
  $$("nav a").forEach((e) => e.classList.toggle("on", e.dataset.view.split(" ").includes(view)));
  renderers[view](h);
  scrollTo(0, 0);
}

async function init() {
  D = await (await fetch("data/db.json", { cache: "no-cache" })).json();
  $("#unsure-box").hidden = !D.matches.some((m) => m.n);  // 要確認の試合があるときだけ絞り込みを出す
  D.players.forEach((p) => { P[p.id] = p.name; byName[p.name] = p.id; A[p.id] = p.a; });
  D.players.forEach((p) => { for (const k of new Set([p.name, ...(p.a || [])].map(norm))) (byAlias[k] ||= []).push(p.id); });
  D.characters.forEach((c) => (C[c.id] = c));
  D.events.forEach((e) => (E[e.id] = e));
  D.videos.forEach((v) => (V[v.id] = v));

  // キャラ選択肢: 版が複数あるキャラは「すべて」と版ごと（N・D・T は試合データにあるときだけ）
  const used = new Set(D.matches.flatMap((m) => [ck(m.c1, m.v1), ck(m.c2, m.v2)]));
  D.characters.forEach((c) => (versOf[c.id] = VERS.filter((v) => v === "X" || (v === "S" && c.has_s) || used.has(`${c.id}:${v}`))));
  const opts = D.characters.map((c) => `<option value="${c.id}">${esc(c.name_ja + versLabel(c.id))}</option>`
    + (versOf[c.id].length > 1 ? versOf[c.id].map((v) => `<option value="${c.id}:${v}">${esc(v === "X" ? c.name_ja + "（X）" : cname(`${c.id}:${v}`))}</option>`).join("") : "")).join("");
  $$(".char-select").forEach((s) => s.insertAdjacentHTML("beforeend", opts));
  $("#player-list").innerHTML = D.players.map((p) => `<option value="${esc(p.name)}">`).join("")
    + [...groupBy(D.players.flatMap((p) => (p.a || []).filter((a) => byName[a] == null).map((a) => [a, p.name])), (x) => x[0])]
      .map(([a, l]) => `<option value="${esc(a)}" label="${esc(a)} → ${esc(l.map((x) => x[1]).join("・"))}">`).join("");
  const evNames = new Set(D.events.flatMap((e) => [e.name, e.series]).filter(Boolean));
  $("#event-list").innerHTML = [...evNames].map((n) => `<option value="${esc(n)}">`).join("");

  $("#mu-form [name=series]").insertAdjacentHTML("beforeend",
    [...new Set(D.events.map((e) => e.series).filter(Boolean))].map((s) => `<option value="${esc(s)}">${esc(s)}</option>`).join(""));

  $("#filters").addEventListener("input", renderMatches);
  $("#filters").addEventListener("reset", () => setTimeout(() => { $("#filters [name=eid]").value = ""; renderMatches(); }));
  $("#event-search").addEventListener("input", renderEvents);
  $("#player-search").addEventListener("input", renderPlayers);
  $("#mu-form").addEventListener("input", () => location.hash = href({ view: "matchup", ...Object.fromEntries(new FormData($("#mu-form"))) }));
  $("#mu-form").addEventListener("submit", (e) => e.preventDefault());
  $$(".sortable th[data-k]").forEach((th) => th.addEventListener("click", () => {
    const view = th.closest(".view").id, k = th.dataset.k, cur = sortState[view] || {};
    sortState[view] = { k, dir: cur.k === k ? -cur.dir : (k === "name" || k === "sort" ? 1 : -1) };
    renderers[view]({});
  }));
  initEventWidth();
  initPager();
  addEventListener("hashchange", route);
  route();
}
init().catch((e) => { $("main").innerHTML = `<p class="empty">データを読み込めませんでした（${esc(e.message)}）</p>`; });
