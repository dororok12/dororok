// 도로록 관리자 웹 (빌드 없음, 순수 JS). 같은 서버의 /api/v1 을 부른다.
"use strict";

const API = "/api/v1";
const TOKEN_KEY = "dororok_admin_token";
const PAGE = 50;

const $ = (sel) => document.querySelector(sel);
const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const fmtTime = (v) => (v ? String(v).replace("T", " ").slice(0, 19) : "-");
// 서버가 찍은 시각(created_at 등)은 시간대 표시 없는 UTC로 온다 (docs/API.md "시간 필드").
// 그대로 자르면 9시간 늦게 보이므로 한국 시간(UTC+9)으로 바꿔 보여 준다. 보는 PC의 시간대와 상관없이 항상 한국 시간.
// occurred_at·recorded_at(블랙박스 파일명에서 읽은 촬영 시각)은 이미 한국 시간이라 fmtTime을 그대로 쓴다.
const fmtServerTime = (v) => {
  if (!v) return "-";
  const s = String(v);
  const d = new Date(/(?:[zZ]|[+-]\d{2}:?\d{2})$/.test(s) ? s : s.replace(/(\.\d{3})\d+$/, "$1") + "Z");
  if (Number.isNaN(d.getTime())) return fmtTime(v);
  return new Date(d.getTime() + 9 * 3600e3).toISOString().replace("T", " ").slice(0, 19);
};
const fmtBytes = (n) => {
  if (n == null) return "-";
  const u = ["B", "KB", "MB", "GB", "TB"];
  let i = 0;
  while (n >= 1024 && i < u.length - 1) { n /= 1024; i++; }
  return `${n.toFixed(i ? 1 : 0)} ${u[i]}`;
};
const fmtSec = (s) => (s == null ? "-" : `${Number(s).toFixed(1)}초`);

// ---------- 공통 ----------

function showMsg(text, isError = false) {
  const el = $("#msg");
  el.textContent = text;
  el.className = isError ? "error" : "";
  el.hidden = !text;
}

async function api(method, path, body) {
  const headers = {};
  const token = sessionStorage.getItem(TOKEN_KEY);
  if (token) headers.Authorization = `Bearer ${token}`;
  if (body !== undefined) headers["Content-Type"] = "application/json";
  const res = await fetch(API + path, { method, headers, body: body === undefined ? undefined : JSON.stringify(body) });
  if (res.status === 204) return null;
  let data = null;
  try { data = await res.json(); } catch { /* 본문 없음 */ }
  if (res.status === 401 && token) {
    logout("로그인이 만료됐어요. 다시 로그인해 주세요.");
    throw new Error("로그인이 만료됐어요.");
  }
  if (!res.ok) {
    const d = data && data.detail;
    throw new Error(typeof d === "string" ? d : `요청 실패 (${res.status})`);
  }
  return data;
}

function qs(params) {
  const p = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) if (v !== "" && v != null) p.set(k, v);
  const s = p.toString();
  return s ? `?${s}` : "";
}

function formParams(form) {
  return Object.fromEntries(new FormData(form).entries());
}

function table(headers, rows) {
  if (!rows.length) return "<p class='hint'>항목이 없어요.</p>";
  return `<div class="table-wrap"><table><thead><tr>${headers.map((h) => `<th>${esc(h)}</th>`).join("")}</tr></thead>` +
    `<tbody>${rows.map((r) => `<tr>${r.map((c) => `<td>${c}</td>`).join("")}</tr>`).join("")}</tbody></table></div>`;
}

// 숫자 카드 묶음 (대시보드·대기열 위쪽 요약)
function statCards(items) {
  return `<div class="stats">${items.map(([label, value]) =>
    `<div class="stat"><div class="label">${esc(label)}</div><div class="value">${esc(value)}</div></div>`).join("")}</div>`;
}

function pager(total, offset, onMove) {
  const div = document.createElement("div");
  div.className = "pager";
  const from = total ? offset + 1 : 0;
  const to = Math.min(offset + PAGE, total);
  div.innerHTML = `<span>전체 ${total}건 중 ${from}~${to}</span>` +
    `<button data-move="-1" ${offset <= 0 ? "disabled" : ""}>이전</button>` +
    `<button data-move="1" ${to >= total ? "disabled" : ""}>다음</button>`;
  div.addEventListener("click", (e) => {
    const m = e.target.dataset.move;
    if (m) onMove(Math.max(0, offset + Number(m) * PAGE));
  });
  return div;
}

// ---------- 로그인 ----------

function logout(message = "") {
  sessionStorage.removeItem(TOKEN_KEY);
  $("#main-view").hidden = true;
  $("#login-view").hidden = false;
  $("#logout").hidden = true;
  $("#who").textContent = "";
  showMsg(message, !!message);
}

function enter(user) {
  $("#login-view").hidden = true;
  $("#main-view").hidden = false;
  $("#logout").hidden = false;
  $("#who").textContent = `${user.name} (${user.email || "이메일 없음"})`;
  me = user;
  showTab("dashboard");
}

let me = null;

$("#login-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const { email, password } = formParams(e.target);
  showMsg("");
  try {
    const res = await api("POST", "/auth/login", { email, password });
    if (res.user.role !== "admin") {
      showMsg("관리자 계정이 아니에요. 관리자 계정으로 로그인해 주세요.", true);
      return;
    }
    sessionStorage.setItem(TOKEN_KEY, res.access_token);
    e.target.reset();
    enter(res.user);
  } catch (err) {
    showMsg(err.message, true);
  }
});

$("#logout").addEventListener("click", () => logout());

// ---------- 탭 ----------

const loaders = {};
let currentTab = null;

function showTab(name) {
  currentTab = name;
  document.querySelectorAll(".tab").forEach((t) => { t.hidden = t.id !== `tab-${name}`; });
  document.querySelectorAll("nav button").forEach((b) => b.classList.toggle("on", b.dataset.tab === name));
  showMsg("");
  loaders[name]();
}

document.querySelector("nav").addEventListener("click", (e) => {
  if (e.target.dataset.tab) showTab(e.target.dataset.tab);
});
document.querySelectorAll(".refresh").forEach((b) => b.addEventListener("click", () => loaders[currentTab]()));

async function run(fn) {
  try { await fn(); } catch (err) { showMsg(err.message, true); }
}

// ---------- 1. 대시보드 ----------

loaders.dashboard = () => run(async () => {
  const s = await api("GET", "/admin/stats");
  const kv = (obj) => table(["값", "개수"], Object.entries(obj).map(([k, v]) => [esc(k || "(없음)"), esc(v)]));
  $("#dashboard-body").innerHTML =
    statCards([
      ["회원 수", s.users], ["관리자 수", s.admins], ["원본이 남은 영상", s.sources_kept],
      ["원본 저장 공간 (uploads)", fmtBytes(s.storage_bytes.uploads)],
      ["클립 저장 공간 (clips)", fmtBytes(s.storage_bytes.clips)],
    ]) +
    `<div class="grid-3">` +
    "<section><h3>영상 상태별</h3>" + kv(s.videos_by_status) + "</section>" +
    "<section><h3>사건 유형별</h3>" + kv(s.events_by_type) + "</section>" +
    "<section><h3>클립 상태별</h3>" + kv(s.events_by_clip_status) + "</section></div>";
});

// ---------- 2. 회원 관리 ----------

let usersOffset = 0;

loaders.users = () => run(async () => {
  const f = formParams($("#users-filter"));
  const page = await api("GET", `/admin/users${qs({ ...f, limit: PAGE, offset: usersOffset })}`);
  const body = $("#users-body");
  body.innerHTML = table(
    ["ID", "이름", "이메일", "역할", "가입 방식", "영상", "사건", "가입일", ""],
    page.items.map((u) => [
      esc(u.user_id),
      `<button class="link" data-act="uploads" data-id="${u.user_id}" title="올린 영상 목록 펼치기">${esc(u.name)}</button>`,
      esc(u.email || "-"), u.role === "admin" ? "<b>관리자</b>" : "일반", esc(u.login_type),
      `<button data-act="uploads" data-id="${u.user_id}" title="올린 영상 목록 펼치기">▸ ${esc(u.video_count)}개</button>`,
      esc(u.event_count), esc(fmtServerTime(u.created_at)),
      `<div class="actions"><button data-act="detail" data-id="${u.user_id}">상세</button> ` +
      (u.user_id === me.user_id ? "<span class='small'>(나)</span>" :
        `<button data-act="role" data-id="${u.user_id}" data-role="${u.role === "admin" ? "user" : "admin"}">` +
        `${u.role === "admin" ? "관리자 해제" : "관리자 지정"}</button> ` +
        `<button data-act="delete" data-id="${u.user_id}" data-name="${esc(u.name)}" class="danger">강제 탈퇴</button>`) +
      "</div>",
    ]));
  body.appendChild(pager(page.total, usersOffset, (o) => { usersOffset = o; loaders.users(); }));
});

$("#users-filter").addEventListener("submit", (e) => { e.preventDefault(); usersOffset = 0; loaders.users(); });

$("#users-body").addEventListener("click", (e) => run(async () => {
  const b = e.target.closest("button[data-act]");
  if (!b) return;
  const id = b.dataset.id;
  if (b.dataset.act === "uploads") {
    toggleUploads(b.closest("tr"), id);
  } else if (b.dataset.act === "detail") {
    const u = await api("GET", `/admin/users/${id}`);
    $("#user-detail").innerHTML =
      `<h3>회원 상세 #${esc(u.user_id)}</h3>` +
      table(["항목", "값"], [
        ["이름", esc(u.name)], ["이메일", esc(u.email || "-")], ["역할", esc(u.role)], ["가입 방식", esc(u.login_type)],
        ["영상 수", esc(u.video_count)], ["사건 수", esc(u.event_count)], ["가입일", esc(fmtServerTime(u.created_at))],
      ]) +
      `<div class="actions"><button data-goto="videos" data-id="${u.user_id}">이 회원 영상 보기</button> ` +
      `<button data-goto="events" data-id="${u.user_id}">이 회원 사건 보기</button> ` +
      `<button data-goto="close">닫기</button></div>`;
  } else if (b.dataset.act === "role") {
    const role = b.dataset.role;
    if (!confirm(role === "admin" ? `회원 #${id}을(를) 관리자로 지정할까요?` : `회원 #${id}의 관리자 권한을 해제할까요?`)) return;
    await api("PATCH", `/admin/users/${id}`, { role });
    showMsg(role === "admin" ? "관리자로 지정했어요." : "관리자 권한을 해제했어요.");
    loaders.users();
  } else if (b.dataset.act === "delete") {
    if (!confirm(`회원 #${id} (${b.dataset.name})을(를) 강제 탈퇴시킬까요?\n이 회원의 영상과 클립이 모두 지워지고 되돌릴 수 없어요.`)) return;
    await api("DELETE", `/admin/users/${id}`);
    $("#user-detail").innerHTML = "";
    showMsg("강제 탈퇴했어요.");
    loaders.users();
  }
}));

// 회원 줄 아래에 그 회원이 올린 영상 목록을 펼친다 (0.9.3). 다시 누르면 접힌다.
function toggleUploads(tr, userId) {
  const next = tr.nextElementSibling;
  const open = next && next.classList.contains("uploads-row") && next.dataset.user === String(userId);
  tr.querySelectorAll('button[data-act="uploads"]:not(.link)').forEach((btn) => {
    btn.textContent = btn.textContent.replace(open ? "▾" : "▸", open ? "▸" : "▾");
  });
  if (open) { next.remove(); return; }
  const row = document.createElement("tr");
  row.className = "uploads-row";
  row.dataset.user = userId;
  row.innerHTML = `<td colspan="${tr.children.length}"><span class="hint">불러오는 중…</span></td>`;
  tr.after(row);
  loadUploads(row.firstElementChild, userId, 0);
}

async function loadUploads(cell, userId, offset) {
  try {
    const d = await api("GET", `/admin/users/${userId}/uploads${qs({ limit: PAGE, offset })}`);
    const statusText = Object.entries(d.videos_by_status)
      .map(([k, n]) => `${esc(VIDEO_STATUS_LABELS[k] || k)} ${esc(n)}`).join(" · ");
    const types = d.events_by_type.length
      ? d.events_by_type.map((t) => `<span class="chip">${esc(t.type_label)} <b>${esc(t.count)}</b></span>`).join(" ")
      : "<span class='small'>사건 없음</span>";
    cell.innerHTML =
      `<p><b>올린 영상 ${esc(d.video_count)}개</b> · 사건 ${esc(d.event_count)}건` +
      (statusText ? ` <span class="small">(${statusText})</span>` : "") + "</p>" +
      `<p>위반 종류별 사건 수: ${types}</p>` +
      table(["영상 이름", "업로드 시각 (KST)", "분석 상태", "사건 수"], d.items.map((v) => [
        esc(v.name) + (v.name !== v.id ? `<br><span class="small">${esc(v.id)}</span>` : ""),
        esc(fmtServerTime(v.created_at)),
        esc(v.status_label) + (v.status === "failed" && v.error ? `<br><span class="danger small">${esc(v.error)}</span>` : ""),
        esc(v.event_count),
      ]));
    if (d.total > PAGE) cell.appendChild(pager(d.total, offset, (o) => loadUploads(cell, userId, o)));
  } catch (err) {
    cell.innerHTML = `<span class="danger">${esc(err.message)}</span>`;
  }
}

const VIDEO_STATUS_LABELS = { uploaded: "업로드됨", queued: "분석 대기", processing: "분석 중", done: "완료", failed: "실패", cancelled: "취소" };

$("#user-detail").addEventListener("click", (e) => {
  const g = e.target.dataset.goto;
  if (!g) return;
  if (g === "close") { $("#user-detail").innerHTML = ""; return; }
  const form = $(`#${g}-filter`);
  form.reset();
  form.elements.user_id.value = e.target.dataset.id;
  if (g === "videos") videosOffset = 0; else eventsOffset = 0;
  showTab(g);
});

// ---------- 3. 전체 영상 ----------

let videosOffset = 0;

const videoRow = (v, withDelete = true) => [
  esc(fmtServerTime(v.created_at)), esc(v.original_filename) + `<br><span class="small">${esc(v.id)}</span>`,
  esc(v.user_email || "-") + (v.user_id ? ` <span class="small">#${esc(v.user_id)}</span>` : ""),
  esc(v.status) + (v.error ? `<br><span class="danger">${esc(v.error)}</span>` : ""),
  esc(fmtSec(v.duration_sec)), esc(fmtBytes(v.size_bytes)), esc(`${v.event_count} / 클립 ${v.clips_done}`),
  v.source_deleted ? "삭제됨" : "있음",
  ...(withDelete ? [`<button data-del="${esc(v.id)}" data-name="${esc(v.original_filename)}" class="danger">삭제</button>`] : []),
];
const VIDEO_HEAD = ["올린 시각", "파일 / ID", "회원", "상태", "길이", "크기", "사건 / 클립", "원본"];

loaders.videos = () => run(async () => {
  const f = formParams($("#videos-filter"));
  const page = await api("GET", `/admin/videos${qs({ ...f, limit: PAGE, offset: videosOffset })}`);
  const body = $("#videos-body");
  body.innerHTML = table([...VIDEO_HEAD, ""], page.items.map((v) => videoRow(v)));
  body.appendChild(pager(page.total, videosOffset, (o) => { videosOffset = o; loaders.videos(); }));
});

$("#videos-filter").addEventListener("submit", (e) => { e.preventDefault(); videosOffset = 0; loaders.videos(); });

$("#videos-body").addEventListener("click", (e) => run(async () => {
  const id = e.target.dataset.del;
  if (!id) return;
  if (!confirm(`영상 "${e.target.dataset.name}"을(를) 강제 삭제할까요?\n클립과 사건도 같이 지워지고 되돌릴 수 없어요.`)) return;
  await api("DELETE", `/admin/videos/${id}`);
  showMsg("영상을 삭제했어요.");
  loaders.videos();
}));

// ---------- 4. 전체 사건 ----------

let eventsOffset = 0;
let eventsById = {};

// 0.9.2 번호판·촬영 위치 (GPU 워커 v3.4 이상). 위치는 촬영 차량 GPS라 사건 차량 위치로 확인된 값이 아님
const plateCell = (ev) => ev.plate_text ? `<b>${esc(ev.plate_text)}</b>`
  : `<span class="small">${ev.plate_status ? "번호판 미확정" : "번호판 정보 없음"}</span>`;
const locationCell = (loc) => {
  if (!loc) return '<span class="small">위치 정보 없음</span>';
  const where = loc.address || (loc.latitude != null ? `${loc.latitude}, ${loc.longitude}` : null);
  if (!where) return `<span class="small">위치 못 읽음 (${esc(loc.gps_status || loc.address_status || "-")})</span>`;
  const map = loc.latitude != null
    ? ` <a href="https://map.kakao.com/link/map/${encodeURIComponent("촬영 위치")},${Number(loc.latitude)},${Number(loc.longitude)}" target="_blank" rel="noopener">지도</a>` : "";
  return `<span class="small">${esc(where)}${map}</span>`;
};

loaders.events = () => run(async () => {
  const f = formParams($("#events-filter"));
  const page = await api("GET", `/admin/events${qs({ ...f, limit: PAGE, offset: eventsOffset })}`);
  eventsById = Object.fromEntries(page.items.map((ev) => [ev.id, ev]));
  const body = $("#events-body");
  body.innerHTML = table(
    ["ID", "사건 시각", "유형", "판정", "사유", "번호판 · 촬영 위치", "클립", "영상 파일", ""],
    page.items.map((ev) => [
      esc(ev.id), esc(fmtTime(ev.occurred_at)), esc(ev.type_label), esc(ev.status_label), esc(ev.reason_label || "-"),
      plateCell(ev) + "<br>" + locationCell(ev.location),
      esc(ev.clip_status) + (ev.clip_error ? `<br><span class="danger">${esc(ev.clip_error)}</span>` : ""),
      esc(ev.original_filename || "-") + `<br><span class="small">${esc(ev.video_id)}</span>`,
      ev.clip_url ? `<button data-play="${ev.id}">재생</button>` : "",
    ]));
  body.appendChild(pager(page.total, eventsOffset, (o) => { eventsOffset = o; loaders.events(); }));
});

$("#events-filter").addEventListener("submit", (e) => { e.preventDefault(); eventsOffset = 0; loaders.events(); });

$("#events-body").addEventListener("click", (e) => {
  const ev = eventsById[e.target.dataset.play];
  if (!ev) return;
  const video = $("#player-video");
  // clip_url에는 서명(1시간 유효)이 들어 있어 토큰 없이 재생된다. 사건 위치로 바로 이동
  const offset = ev.clip_offset_sec != null ? `#t=${Math.max(0, ev.clip_offset_sec - 3)}` : "";
  video.src = ev.clip_url + offset;
  $("#player-title").textContent = `사건 #${ev.id} · ${ev.type_label} · ${ev.status_label} · ${fmtTime(ev.occurred_at)}`;
  $("#player").hidden = false;
  video.play().catch(() => {});
  $("#player").scrollIntoView({ behavior: "smooth" });
});

$("#player-close").addEventListener("click", () => {
  const video = $("#player-video");
  video.pause();
  video.removeAttribute("src");
  video.load();
  $("#player").hidden = true;
});

// ---------- 5·6. 분석 대기열 ----------

loaders.queue = () => run(async () => {
  const q = await api("GET", "/admin/queue");
  const g = q.gpu;
  let gpu;
  if (g.mode !== "real") {
    gpu = `분석기: ${esc(g.mode)} (서버 안에서 분석, GPU 워커 없음)`;
  } else if (g.seconds_ago == null) {
    gpu = "<span class='danger'>GPU 워커: 서버를 켠 뒤 아직 접속 기록 없음</span>";
  } else {
    gpu = (g.online ? "<b>GPU 워커: 접속 중</b>" : "<span class='danger'>GPU 워커: 응답 없음</span>") +
      ` (마지막 접속 ${esc(Math.round(g.seconds_ago))}초 전)`;
  }
  const jobs = Object.entries(g.jobs_by_state || {}).map(([k, v]) => `${esc(k)} ${esc(v)}`).join(", ");
  const n = q.counts;
  $("#queue-body").innerHTML =
    `<div class="panel">${gpu}${jobs ? `<br><span class="small">GPU 작업 큐: ${jobs}</span>` : ""}</div>` +
    statCards([["대기 (queued)", n.queued], ["분석 중 (processing)", n.processing], ["실패 (failed)", n.failed]]) +
    `<p><button id="cancel-queued" class="danger" ${n.queued ? "" : "disabled"}>대기 영상 모두 취소 (${esc(n.queued)}건)</button></p>` +
    `<h3>대기 중 (${esc(n.queued)}건, 분석 순서)</h3>` + table(VIDEO_HEAD, q.queued.map((v) => videoRow(v, false))) +
    `<h3>분석 중 (${esc(n.processing)}건)</h3>` + table(VIDEO_HEAD, q.processing.map((v) => videoRow(v, false))) +
    `<h3>실패 (${esc(n.failed)}건, 최근 순)</h3>` + table(VIDEO_HEAD, q.failed.map((v) => videoRow(v, false)));
});

$("#queue-body").addEventListener("click", (e) => run(async () => {
  if (e.target.id !== "cancel-queued") return;
  if (!confirm("분석 대기 중인 영상을 모두 취소할까요?\n취소한 영상은 원본까지 지워지고 되돌릴 수 없어요.\n(이미 분석이 시작된 영상은 건너뜁니다)")) return;
  e.target.disabled = true;
  const r = await api("POST", "/admin/queue/cancel-queued");
  let text = `${r.cancelled.length}건을 취소했어요.`;
  if (r.skipped.length) text += ` ${r.skipped.length}건은 건너뛰었어요: ` + r.skipped.map((s) => `${s.id.slice(0, 8)}… ${s.reason}`).join(" / ");
  await loaders.queue();
  showMsg(text);
}));

// ---------- 시작 ----------

(async () => {
  if (!sessionStorage.getItem(TOKEN_KEY)) return logout();
  try {
    const user = await api("GET", "/auth/me");
    if (user.role !== "admin") return logout("관리자 계정이 아니에요. 관리자 계정으로 로그인해 주세요.");
    enter(user);
  } catch {
    logout();
  }
})();
