/* LocalSubs 前端逻辑 —— 纯本地，无登录 */

const $ = (sel) => document.querySelector(sel);
const $$ = (sel) => Array.from(document.querySelectorAll(sel));

/* ---------------- 内联 SVG 图标（界面一律不用 emoji） ---------------- */
const ICON = {
  play: '<svg viewBox="0 0 24 24" width="13" height="13" fill="currentColor" aria-hidden="true"><path d="M7 5l12 7-12 7z"/></svg>',
  pause: '<svg viewBox="0 0 24 24" width="13" height="13" fill="currentColor" aria-hidden="true"><rect x="6" y="5" width="4" height="14"/><rect x="14" y="5" width="4" height="14"/></svg>',
  soundHigh: '<svg viewBox="0 0 24 24" width="18" height="18" aria-hidden="true"><path fill="currentColor" d="M4 9.5h3.6L12 5.5v13L7.6 14.5H4z"/><path fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" d="M15.4 9.2a4 4 0 0 1 0 5.6M18 6.8a7.4 7.4 0 0 1 0 10.4"/></svg>',
  soundLow: '<svg viewBox="0 0 24 24" width="18" height="18" aria-hidden="true"><path fill="currentColor" d="M4 9.5h3.6L12 5.5v13L7.6 14.5H4z"/><path fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" d="M15.4 9.2a4 4 0 0 1 0 5.6"/></svg>',
  soundMute: '<svg viewBox="0 0 24 24" width="18" height="18" aria-hidden="true"><path fill="currentColor" d="M4 9.5h3.6L12 5.5v13L7.6 14.5H4z"/><path fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" d="M15.4 9.4l5 5.2M20.4 9.4l-5 5.2"/></svg>',
  fs: '<svg viewBox="0 0 24 24" width="17" height="17" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M4 9V4h5M20 9V4h-5M4 15v5h5M20 15v5h-5"/></svg>',
  fsExit: '<svg viewBox="0 0 24 24" width="17" height="17" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M9 4v5H4M15 4v5h5M9 20v-5H4M15 20v-5h5"/></svg>',
  lock: '<svg viewBox="0 0 24 24" width="14" height="14" aria-hidden="true"><rect x="5" y="10.5" width="14" height="9.5" rx="2" fill="currentColor"/><path fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" d="M8.2 10.5V8a3.8 3.8 0 0 1 7.6 0v2.5"/></svg>',
  unlock: '<svg viewBox="0 0 24 24" width="14" height="14" aria-hidden="true"><rect x="5" y="10.5" width="14" height="9.5" rx="2" fill="currentColor"/><path fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" d="M8.2 10.5V8a3.8 3.8 0 0 1 7.2-1.9"/></svg>',
  gear: '<svg viewBox="0 0 24 24" width="17" height="17" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" aria-hidden="true"><circle cx="12" cy="12" r="3.2"/><path d="M12 3.2v2.6M12 18.2v2.6M3.2 12h2.6M18.2 12h2.6M5.8 5.8l1.9 1.9M16.3 16.3l1.9 1.9M5.8 18.2l1.9-1.9M16.3 7.7l1.9-1.9"/></svg>',
  music: '<svg viewBox="0 0 24 24" width="22" height="22" fill="currentColor" aria-hidden="true"><path d="M10 17.5a2.5 2.5 0 1 1-2.5-2.5c.36 0 .7.08 1 .22V5.5l10-2v10.2a2.5 2.5 0 1 1-2-2.45V6.6l-6.5 1.3z"/></svg>',
};

const state = {
  config: null,
  models: [],
  taskId: null,
  task: null,
  subs: [],
  pollTimer: null,
  listTimer: null,
  saveTimer: null,
  activeRow: -1,
  showSub: true,
  subScale: 1.3,
  trTaskId: null,
  trModels: [],
  viewLang: "src",
  trFile: "",
  trFromFile: false,
  audioMode: false,
  subOnly: false,
  undoStack: [],
  undoKey: "",
  undoTime: 0,
  dragDepth: 0,
};

const AUDIO_EXT = /\.(mp3|wav|m4a|aac|flac|ogg|opus|wma|aiff?|ape)$/i;

function isAudioFile(p) {
  return AUDIO_EXT.test(String(p || ""));
}

function fmtClock(t) {
  t = Math.max(0, Number(t) || 0);
  const h = Math.floor(t / 3600);
  const m = Math.floor((t % 3600) / 60);
  const s = Math.floor(t % 60);
  const p = (n) => String(n).padStart(2, "0");
  return h ? `${h}:${p(m)}:${p(s)}` : `${m}:${p(s)}`;
}

function api(path, opts) {
  return fetch(path, Object.assign({ headers: { "Content-Type": "application/json" } }, opts || {}))
    .then(async (r) => {
      const text = await r.text();
      let data = null;
      try { data = text ? JSON.parse(text) : null; } catch (e) { data = text; }
      if (!r.ok) throw new Error((data && data.error) || ("HTTP " + r.status));
      return data;
    });
}

function escapeHtml(s) {
  return String(s == null ? "" : s)
    .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

/* ---------------- 应用内确认框 / 提示框 ---------------- */

let cfResolve = null;

function closeConfirm(val) {
  const mask = $("#confirmMask");
  if (mask) mask.classList.add("hidden");
  const fn = cfResolve;
  cfResolve = null;
  if (fn) fn(val);
}

function confirmDialog(text, opts) {
  opts = opts || {};
  return new Promise((resolve) => {
    cfResolve = resolve;
    $("#cfTitle").textContent = opts.title || "确认";
    $("#cfText").textContent = text;
    const sub = $("#cfSub");
    if (sub) {
      sub.textContent = opts.sub || "";
      sub.classList.toggle("hidden", !opts.sub);
    }
    $("#cfOk").textContent = opts.okText || "确定";
    $("#cfCancel").classList.toggle("hidden", opts.alertOnly === true);
    $("#confirmMask").classList.remove("hidden");
    setTimeout(() => { try { $("#cfOk").focus(); } catch (e) { /* ignore */ } }, 30);
  });
}

function appAlert(text, title, sub) {
  return confirmDialog(text, { title: title || "提示", okText: "知道了", alertOnly: true, sub: sub || "" });
}

$("#cfOk").addEventListener("click", () => closeConfirm(true));
$("#cfCancel").addEventListener("click", () => closeConfirm(false));
$("#confirmMask").addEventListener("click", (e) => {
  if (e.target === $("#confirmMask")) closeConfirm(false);
});
document.addEventListener("keydown", (e) => {
  const mask = $("#confirmMask");
  if (!mask || mask.classList.contains("hidden")) return;
  if (e.key === "Escape") { e.preventDefault(); closeConfirm(false); }
  else if (e.key === "Enter") { e.preventDefault(); closeConfirm(true); }
});

/* ---------------- CUDA 运行库：检测 / 下载安装 ---------------- */

let cudaPoll = null;

function cudaShow(text, opts) {
  opts = opts || {};
  $("#cudaText").textContent = text;
  $("#cudaMask").classList.remove("hidden");
  $("#cudaLater").textContent = opts.laterText || "暂不下载";
  $("#cudaGo").textContent = opts.goText || "下载并安装";
  $("#cudaGo").classList.toggle("hidden", opts.goHidden === true);
  $("#cudaLater").classList.toggle("hidden", opts.laterHidden === true);
  $("#cudaBarWrap").style.display = opts.bar ? "block" : "none";
}

function cudaHide() {
  $("#cudaMask").classList.add("hidden");
}

function cudaSetProgress(got, total) {
  const pct = total ? Math.max(2, Math.min(100, (got * 100) / total)) : 0;
  $("#cudaBar").style.width = pct + "%";
}

function stopCudaPoll() {
  if (cudaPoll) { clearTimeout(cudaPoll); cudaPoll = null; }
}

async function cudaStatus() {
  try {
    return await api("/api/cuda/status", { method: "POST", body: "{}" });
  } catch (e) {
    return null;
  }
}

function cudaWatchProgress() {
  stopCudaPoll();
  const tick = async () => {
    if ($("#cudaMask").classList.contains("hidden")) { stopCudaPoll(); return; }
    const st = await cudaStatus();
    if ($("#cudaMask").classList.contains("hidden")) { stopCudaPoll(); return; }
    if (!st) { cudaPoll = setTimeout(tick, 1200); return; }
    if (st.state === "downloading" || st.state === "extracting") {
      cudaShow("正在下载 CUDA 运行库...（约 600MB）",
        { bar: true, laterHidden: true, goHidden: true });
      cudaSetProgress(st.got, st.total);
      $("#cudaMsg").textContent = st.message || "正在下载…";
      cudaPoll = setTimeout(tick, 700);
      return;
    }
    if (st.state === "done") {
      cudaSetProgress(st.total || 1, st.total || 1);
      cudaShow("CUDA已安装在你的电脑，现在可以用GPU进行任务。\n"
        + "若当前正在处理的任务是 CPU 运行，重新生成即可自动更换为显卡。",
        { bar: true, goHidden: false, goText: "知道了", laterHidden: true });
      $("#cudaMsg").textContent = st.message || "";
      return;
    }
    if (st.state === "error") {
      cudaShow("下载/安装失败了，可能是网络问题。\n" + (st.error || st.message || ""),
        { bar: true, goText: "重试", laterText: "取消" });
      $("#cudaMsg").textContent = "可以检查网络后重试。";
      return;
    }
    stopCudaPoll();
  };
  tick();
}

async function maybePromptCuda() {
  const st = await cudaStatus();
  if (!st || st.ok || !st.hasGpu || st.dismissed) return false;
  if (st.state === "downloading" || st.state === "extracting") {
    $("#cudaMask").classList.remove("hidden");
    cudaWatchProgress();
    return true;
  }
  cudaShow("检测到本机有NVIDIA显卡，但缺少 CUDA 运行库（cuBLAS），"
    + "是否安装CUDA运行库以保证软件正常运行？（安装目录为程序目录\\cuda\\，约600MB）");
  $("#cudaMsg").textContent = "安装后无需重启即可使用，不安装将使用CPU运行";
  return true;
}

$("#cudaGo").addEventListener("click", async () => {
  const txt = $("#cudaGo").textContent;
  if (txt === "知道了") { cudaHide(); return; }
  try {
    await api("/api/cuda/install", { method: "POST", body: "{}" });
  } catch (e) {
    cudaShow("启动下载失败：" + e.message, { goText: "重试", laterText: "取消" });
    return;
  }
  cudaWatchProgress();
});

$("#cudaLater").addEventListener("click", async () => {
  stopCudaPoll();
  cudaHide();
  try { await api("/api/cuda/dismiss", { method: "POST", body: "{}" }); } catch (e) { /* ignore */ }
});

$("#cudaClose").addEventListener("click", () => {
  // 下载中也可以关掉弹窗，后台会继续下；下次打开会接着显示进度
  stopCudaPoll();
  cudaHide();
});

/* ---------------- ffmpeg：检测 / 下载安装 ---------------- */

let ffPoll = null;

function ffShow(text, opts) {
  opts = opts || {};
  $("#ffText").textContent = text;
  $("#ffMsg").textContent = opts.msg || "";
  $("#ffLater").textContent = opts.laterText || "取消";
  $("#ffGo").textContent = opts.goText || "下载并安装";
  $("#ffGo").classList.toggle("hidden", opts.goHidden === true);
  $("#ffLater").classList.toggle("hidden", opts.laterHidden === true);
  $("#ffBarWrap").style.display = opts.bar ? "block" : "none";
  $("#ffmpegMask").classList.remove("hidden");
}

function ffHide() {
  $("#ffmpegMask").classList.add("hidden");
}

function ffSetProgress(got, total) {
  const pct = total ? Math.max(2, Math.min(100, (got * 100) / total)) : 0;
  $("#ffBar").style.width = pct + "%";
}

function stopFfPoll() {
  if (ffPoll) { clearTimeout(ffPoll); ffPoll = null; }
}

async function ffStatus() {
  try {
    return await api("/api/ffmpeg/status", { method: "POST", body: "{}" });
  } catch (e) {
    return null;
  }
}

function ffWatchProgress() {
  stopFfPoll();
  const tick = async () => {
    if ($("#ffmpegMask").classList.contains("hidden")) { stopFfPoll(); return; }
    const st = await ffStatus();
    if ($("#ffmpegMask").classList.contains("hidden")) { stopFfPoll(); return; }
    if (!st) { ffPoll = setTimeout(tick, 1200); return; }
    if (st.state === "downloading" || st.state === "extracting") {
      ffShow("正在下载 ffmpeg...（约 90MB）",
        { bar: true, laterHidden: true, goHidden: true });
      ffSetProgress(st.got, st.total);
      $("#ffMsg").textContent = st.message || "正在下载…";
      ffPoll = setTimeout(tick, 700);
      return;
    }
    if (st.state === "done") {
      ffSetProgress(st.total || 1, st.total || 1);
      ffShow("ffmpeg已经完成安装",
        { bar: true, goHidden: false, goText: "知道了", laterHidden: true });
      loadConfig().catch(() => {});
      refreshFfmpegState().catch(() => {});
      return;
    }
    if (st.state === "error") {
      ffShow("下载/安装失败了，可能是网络问题。",
        { bar: true, goText: "重试", laterText: "取消", msg: st.error || st.message || "" });
      return;
    }
    stopFfPoll();
  };
  tick();
}

async function maybePromptFfmpeg() {
  const st = await ffStatus();
  if (!st || st.ok || st.dismissed) return false;
  if (st.state === "downloading" || st.state === "extracting") {
    $("#ffmpegMask").classList.remove("hidden");
    ffWatchProgress();
    return true;
  }
  ffShow("未检测到 ffmpeg（音视频解码组件），是否下载并安装以保证软件正常运行？"
    + "（安装目录为程序目录\\ffmpeg\\，约 90MB）",
    { msg: "下载结束无需重启软件即可使用" });
  return true;
}

$("#ffGo").addEventListener("click", async () => {
  const txt = $("#ffGo").textContent;
  if (txt === "知道了") { ffHide(); return; }
  try {
    await api("/api/ffmpeg/install", { method: "POST", body: "{}" });
  } catch (e) {
    ffShow("下载/安装失败了，可能是网络问题。",
      { goText: "重试", laterText: "取消", msg: e.message });
    return;
  }
  ffWatchProgress();
});

$("#ffLater").addEventListener("click", async () => {
  stopFfPoll();
  ffHide();
  try { await api("/api/ffmpeg/dismiss", { method: "POST", body: "{}" }); } catch (e) { /* ignore */ }
});

$("#ffClose").addEventListener("click", () => {
  // 下载中也可以关掉弹窗，后台会继续下；下次打开会接着显示进度
  stopFfPoll();
  ffHide();
});

/* ---------------- 模型下载 ---------------- */

let mdPoll = null;
let mdCheckPoll = null;
let mdLastNames = [];
const MD_PROMPT_TEXT = "未检测到本地语音模型，是否下载模型以保证软件正常运行？"
  + "（安装目录为程序目录\\models\\）";
const MD_SETTINGS_TEXT = "下载whisper模型，用于保证音视频转字幕功能正常运行，"
  + "模型越大需要的显存越多";

function mdShow(text, opts) {
  opts = opts || {};
  if (opts.title) $("#mdTitle").textContent = opts.title;
  $("#mdText").textContent = text;
  $("#mdMsg").textContent = opts.msg || "";
  $("#mdLater").textContent = opts.laterText || "取消";
  $("#mdGo").textContent = opts.goText || "下载模型";
  $("#mdGo").classList.toggle("hidden", opts.goHidden === true);
  $("#mdLater").classList.toggle("hidden", opts.laterHidden === true);
  $("#mdBarWrap").style.display = opts.bar ? "block" : "none";
  $("#mdList").classList.toggle("hidden", opts.list !== true);
  if (opts.list) {
    renderMdList();
    mdWatchCheck();
  } else {
    stopMdCheckPoll();
    $("#mdGo").disabled = false;
  }
  $("#modelDlMask").classList.remove("hidden");
}

function mdHide() {
  $("#modelDlMask").classList.add("hidden");
}

function mdSetProgress(got, total) {
  const pct = total ? Math.max(2, Math.min(100, (got * 100) / total)) : 0;
  $("#mdBar").style.width = pct + "%";
}

function stopMdPoll() {
  if (mdPoll) { clearTimeout(mdPoll); mdPoll = null; }
}

async function mdStatus() {
  try {
    return await api("/api/models/status", { method: "POST", body: "{}" });
  } catch (e) {
    return null;
  }
}

function mdSelected() {
  return Array.from(document.querySelectorAll("#mdList input[type=checkbox]:checked"))
    .map((c) => c.value);
}

function updateMdGo() {
  if ($("#mdList").classList.contains("hidden")) return;
  $("#mdGo").disabled = mdSelected().length === 0;
}

function mdStateLabel(s) {
  if (s === "latest") return "已是最新";
  if (s === "outdated") return "有新版本";
  if (s === "none") return "未下载";
  if (s === "checking") return "校验中…";
  return "";
}

function applyMdStatus(st) {
  if (st && st.catalog) state.modelCatalog = st.catalog;
  state.modelsHasUpdate = !!(st && st.hasUpdate);
  if (!st) return;
  const listHidden = $("#mdList").classList.contains("hidden");
  if (!listHidden && !$("#modelDlMask").classList.contains("hidden")) renderMdList();
}

function stopMdCheckPoll() {
  if (mdCheckPoll) { clearTimeout(mdCheckPoll); mdCheckPoll = null; }
}

function mdWatchCheck() {
  stopMdCheckPoll();
  const tick = async () => {
    if ($("#modelDlMask").classList.contains("hidden")
        || $("#mdList").classList.contains("hidden")) {
      mdCheckPoll = null;
      return;
    }
    const st = await mdStatus();
    if (st) applyMdStatus(st);
    const still = (state.modelCatalog || []).some((m) => m.state === "checking");
    mdCheckPoll = still ? setTimeout(tick, 1500) : null;
  };
  mdCheckPoll = setTimeout(tick, 1200);
}

function renderMdList() {
  const box = $("#mdList");
  const checked = new Set(mdSelected());
  box.innerHTML = "";
  (state.modelCatalog || []).forEach((m) => {
    const lab = document.createElement("label");
    lab.className = "md-item";
    const cb = document.createElement("input");
    cb.type = "checkbox";
    cb.value = m.name;
    cb.checked = checked.has(m.name);
    cb.addEventListener("change", updateMdGo);
    const nm = document.createElement("span");
    nm.textContent = m.name;
    const sz = document.createElement("span");
    sz.className = "muted";
    sz.textContent = m.size;
    lab.appendChild(cb);
    lab.appendChild(nm);
    lab.appendChild(sz);
    const lbl = mdStateLabel(m.state || "none");
    if (lbl) {
      const tag = document.createElement("span");
      tag.className = "md-tag" + (m.state === "outdated" ? " outdated" : "");
      tag.textContent = lbl;
      lab.appendChild(tag);
    }
    box.appendChild(lab);
  });
  updateMdGo();
}

function mdWatchProgress() {
  stopMdPoll();
  const tick = async () => {
    if ($("#modelDlMask").classList.contains("hidden")) { stopMdPoll(); return; }
    const st = await mdStatus();
    if ($("#modelDlMask").classList.contains("hidden")) { stopMdPoll(); return; }
    if (!st) { mdPoll = setTimeout(tick, 1200); return; }
    applyMdStatus(st);
    if (st.state === "downloading" || st.state === "extracting") {
      const info = (st.catalog || []).find((m) => m.name === st.model);
      const sizeTxt = info ? "（" + info.size + "）" : "";
      mdShow(`正在下载模型 ${st.model}...${sizeTxt}`,
        { bar: true, laterHidden: true, goHidden: true });
      mdSetProgress(st.got, st.total);
      $("#mdMsg").textContent = st.message || "正在下载…";
      mdPoll = setTimeout(tick, 700);
      return;
    }
    if (st.state === "done") {
      mdSetProgress(st.total || 1, st.total || 1);
      mdShow("模型已经完成下载",
        { bar: true, goHidden: false, goText: "知道了", laterHidden: true });
      loadConfig().catch(() => {});
      refreshModelState().catch(() => {});
      return;
    }
    if (st.state === "error") {
      mdShow("下载/安装失败了，可能是网络问题。",
        { bar: true, goText: "重试", laterText: "取消", msg: st.error || st.message || "" });
      return;
    }
    stopMdPoll();
  };
  tick();
}

async function mdOpenSelector() {
  const st = await mdStatus();
  applyMdStatus(st);
  if (st && (st.state === "downloading" || st.state === "extracting")) {
    $("#mdTitle").textContent = "下载模型";
    $("#modelDlMask").classList.remove("hidden");
    mdWatchProgress();
    return;
  }
  mdShow(MD_SETTINGS_TEXT,
    { title: "下载模型", msg: "下载结束无需重启软件即可使用", list: true });
}

async function maybePromptModels() {
  const st = await mdStatus();
  if (!st) return false;
  applyMdStatus(st);
  if (st.ok || st.dismissed) return false;
  if (st.state === "downloading" || st.state === "extracting") {
    $("#modelDlMask").classList.remove("hidden");
    mdWatchProgress();
    return true;
  }
  mdShow(MD_PROMPT_TEXT,
    { title: "缺少模型", msg: "下载结束无需重启软件即可使用", list: true });
  return true;
}

async function mdStart(names) {
  mdLastNames = names.slice();
  try {
    await api("/api/models/install", { method: "POST", body: JSON.stringify({ names }) });
  } catch (e) {
    mdShow("下载/安装失败了，可能是网络问题。",
      { goText: "重试", laterText: "取消", msg: e.message });
    return;
  }
  mdWatchProgress();
}

$("#mdGo").addEventListener("click", async () => {
  const txt = $("#mdGo").textContent;
  if (txt === "知道了") { mdHide(); return; }
  if (txt === "重试") { mdStart(mdLastNames); return; }
  const names = mdSelected();
  if (!names.length) return;
  mdStart(names);
});

$("#mdLater").addEventListener("click", async () => {
  stopMdPoll();
  mdHide();
  try { await api("/api/models/dismiss", { method: "POST", body: "{}" }); } catch (e) { /* ignore */ }
});

$("#mdClose").addEventListener("click", () => {
  // 下载中也可以关掉弹窗，后台会继续下；下次打开会接着显示进度
  stopMdPoll();
  stopMdCheckPoll();
  mdHide();
});

async function refreshModelState(silent) {
  const el = $("#modelStateText");
  if (!el) return;
  if (!silent) el.textContent = "检测中…";
  const st = await mdStatus();
  if (!st) { el.textContent = "状态未知（无法连接本地服务）"; return; }
  applyMdStatus(st);
  if (st.ok) {
    el.textContent = st.hasUpdate ? "已就绪（有模型可更新）" : "已就绪";
  } else {
    el.textContent = "未安装（推荐下载模型）";
  }
  if ((st.catalog || []).some((m) => m.state === "checking")
      && !$("#settingsMask").classList.contains("hidden")) {
    setTimeout(() => {
      if (!$("#settingsMask").classList.contains("hidden")) {
        refreshModelState(true).catch(() => {});
      }
    }, 1800);
  }
}

$("#btnModelDownload").addEventListener("click", async () => {
  $("#settingsMask").classList.add("hidden");
  await mdOpenSelector();
});

/* ---------------- 原文 / 译文 / 双语 ---------------- */

const VIEW_KEY = "localsubs.viewLang";

/* ---------------- 深色模式 ---------------- */

function applyDarkMode(on) {
  state.darkMode = !!on;
  document.body.classList.toggle("dark", !!on);
}

function viewLangFromSelect() {
  const sel = $("#selExportLang");
  const v = sel ? sel.value : "src";
  return (v === "tr" || v === "both") ? v : "src";
}

function subDisplayText(s) {
  const src = (s.text || "").trim();
  const tr = (s.transText || "").trim();
  if (state.viewLang === "tr") return tr || src;
  if (state.viewLang === "both") return tr ? (src + "\n" + tr) : src;
  return src;
}

function applyViewLang(lang) {
  state.viewLang = (lang === "tr" || lang === "both") ? lang : "src";
  const list = $("#subsList");
  if (list) list.dataset.mode = state.viewLang;
  const head = $("#txtHead");
  if (head) {
    head.textContent = state.viewLang === "tr" ? "译文"
      : (state.viewLang === "both" ? "原文 + 译文" : "原文");
  }
  updateOverlay();
  refreshTrack();
}

function setSelectLang(lang) {
  const sel = $("#selExportLang");
  if (!sel || !lang) return;
  sel.value = (lang === "tr" || lang === "both") ? lang : "src";
}

function savedViewLang() {
  const cfgLang = state.config && state.config.viewLang;
  if (cfgLang === "src" || cfgLang === "tr" || cfgLang === "both") return cfgLang;
  try {
    return localStorage.getItem(VIEW_KEY) || "src";
  } catch (e) {
    return "src";
  }
}

/** 记住"原文 / 译文 / 双语"的选择：写进配置文件（退出再开还在），顺手存一份到 localStorage。 */
function saveViewLang(lang) {
  const v = (lang === "tr" || lang === "both") ? lang : "src";
  if (state.config) state.config.viewLang = v;
  try { localStorage.setItem(VIEW_KEY, v); } catch (e) { /* ignore */ }
  api("/api/config", { method: "POST", body: JSON.stringify({ viewLang: v }) }).catch(() => {});
}

function fmtTime(t) {
  t = Math.max(0, Number(t) || 0);
  const p = (n, w) => String(n).padStart(w, "0");
  const h = Math.floor(t / 3600);
  const m = Math.floor((t % 3600) / 60);
  const s = Math.floor(t % 60);
  const ms = Math.round((t - Math.floor(t)) * 1000);
  return `${p(h, 2)}:${p(m, 2)}:${p(s, 2)},${p(ms >= 1000 ? 999 : ms, 3)}`;
}

/* ---------------- 导航 ---------------- */

function showPage(name) {
  if (name !== "edit") stopPlayer();
  $$(".page").forEach((p) => p.classList.add("hidden"));
  const el = $("#page-" + name);
  if (el) el.classList.remove("hidden");
  const navKey = name === "edit" ? "list" : name;
  $$(".nav-item").forEach((a) => a.classList.toggle("active", a.dataset.page === navKey));
}

function stopPlayer() {
  const p = $("#player");
  if (p) {
    try { p.pause(); } catch (e) { /* ignore */ }
    p.removeAttribute("src");
    try { p.load(); } catch (e) { /* ignore */ }
  }
  const overlay = $("#subOverlay");
  if (overlay) {
    overlay.innerHTML = "";
    overlay.dataset.idx = "";
    overlay.dataset.text = "";
  }
  const tr = $("#subTrack");
  if (tr && tr.track) {
    try { tr.track.mode = "hidden"; } catch (e) { /* ignore */ }
  }
  state.activeRow = -1;
}

$$(".nav-item").forEach((a) => {
  a.addEventListener("click", (e) => {
    e.preventDefault();
    stopTaskPoll();
    state.taskId = null;
    history.replaceState(null, "", a.dataset.page === "list" ? "#/list" : "#/");
    if (a.dataset.page === "list") loadTaskList();
    showPage(a.dataset.page);
  });
});

/* ---------------- 首页 ---------------- */

function openPanel(show) {
  $("#panelMedia").classList.toggle("hidden", !show);
  if (show && (location.hash || "#/") === "#/") {
    history.replaceState(null, "", "#/new");
  } else if (!show && (location.hash || "").startsWith("#/new")) {
    history.replaceState(null, "", "#/");
  }
}

$$(".card").forEach((card) => {
  card.addEventListener("click", async () => {
    const action = card.dataset.action;
    if (action === "media") {
      openPanel(true);
      $("#mediaPath").focus();
    } else if (action === "import") {
      const res = await api("/api/pick", { method: "POST", body: JSON.stringify({ kind: "sub" }) });
      if (!res || !res.path) return;
      try {
        const r = await api("/api/import", { method: "POST", body: JSON.stringify({ path: res.path }) });
        openEditor(r.id);
      } catch (e) {
        appAlert("导入失败：" + e.message);
      }
    } else if (action === "translate") {
      const res = await api("/api/pick", { method: "POST", body: JSON.stringify({ kind: "sub" }) });
      if (!res || !res.path) return;
      openTranslate(null, { filePath: res.path });
    } else {
      appAlert("这个功能还没实现～");
    }
  });
});

$("#btnClosePanel").addEventListener("click", () => openPanel(false));

$("#btnPickMedia").addEventListener("click", async () => {
  const res = await api("/api/pick", { method: "POST", body: JSON.stringify({ kind: "media" }) });
  if (res && res.path) {
    $("#mediaPath").value = res.path;
    setSeg("segVad", (state.config && state.config.vadMode) || "auto");
  }
});

// 拖动媒体文件到窗口任意位置：模糊页面并显示虚线框，松开后填入对应路径。
const dragOverlay = $("#dragFileOverlay");
function isMediaDropActive() {
  const page = $("#page-home");
  const panel = $("#panelMedia");
  return !!page && !page.classList.contains("hidden")
    && !!panel && !panel.classList.contains("hidden");
}

function clearFileDrag() {
  state.dragDepth = 0;
  document.body.classList.remove("drag-file-active");
  if (dragOverlay) dragOverlay.classList.add("hidden");
}
window.addEventListener("dragenter", (e) => {
  if (!e.dataTransfer || !Array.from(e.dataTransfer.types || []).includes("Files")) return;
  if (!isMediaDropActive()) return;
  e.preventDefault();
  state.dragDepth++;
  document.body.classList.add("drag-file-active");
  if (dragOverlay) dragOverlay.classList.remove("hidden");
});
window.addEventListener("dragover", (e) => {
  if (isMediaDropActive() && e.dataTransfer
      && Array.from(e.dataTransfer.types || []).includes("Files")) {
    e.preventDefault();
    e.dataTransfer.dropEffect = "copy";
  }
});
window.addEventListener("dragleave", (e) => {
  if (!e.dataTransfer || !Array.from(e.dataTransfer.types || []).includes("Files")) return;
  state.dragDepth = Math.max(0, state.dragDepth - 1);
  if (state.dragDepth === 0) clearFileDrag();
});
window.addEventListener("drop", (e) => {
  if (!isMediaDropActive()) return;
  if (!e.dataTransfer || !e.dataTransfer.files || !e.dataTransfer.files.length) return;
  e.preventDefault();
  const file = e.dataTransfer.files[0];
  // WebView2 的 File 对象一般只有文件名（没有完整路径），
  // 只有拿到真正路径（含目录）时才用，否则交给原生的 WinForms 拖放事件处理。
  const rawPath = file.path || file.localPath || "";
  const path = String(rawPath).replace(/^file:\/\//i, "").replace(/^\/+/, "").replace(/\//g, "\\");
  clearFileDrag();
  if (!path || !/[\\/]/.test(path)) return;
  const ext = path.split(".").pop().toLowerCase();
  const media = /^(mp3|wav|m4a|aac|flac|ogg|opus|wma|aiff?|mp4|mkv|mov|avi|webm|m4v|wmv|flv|ts|mpeg|mpg)$/.test(ext);
  if (media) {
    $("#mediaPath").value = path;
    setSeg("segVad", (state.config && state.config.vadMode) || "auto");
    // 只有生成字幕卡片对应的面板允许拖放自动填入；非生成页面不处理。
    if (!$("#panelMedia").classList.contains("hidden")) {
      openPanel(true);
    }
  } else {
    appAlert("这个界面只接受音频或视频文件。", "添加文件");
  }
});
window.addEventListener("blur", clearFileDrag);

// Windows 外壳拖入 WebView2 时文件路径不一定暴露给浏览器 File 对象，
// 因此同时读取窗口过程的 WM_DROPFILES 原生路径列表。
let nativeDropTimer = null;
async function pollNativeDroppedFiles() {
  try {
    const r = await api("/api/win", {
      method: "POST", body: JSON.stringify({ action: "dropped_files" }),
    });
    const dragging = !!(r && r.dragging) && isMediaDropActive();
    document.body.classList.toggle("drag-file-active", dragging);
    if (dragOverlay) dragOverlay.classList.toggle("hidden", !dragging);
    const paths = (r && r.files) || [];
    if (paths.length && isMediaDropActive()) {
      const path = paths[0];
      const ext = String(path).split(".").pop().toLowerCase();
      if (/^(mp3|wav|m4a|aac|flac|ogg|opus|wma|aiff?|mp4|mkv|mov|avi|webm|m4v|wmv|flv|ts|mpeg|mpg)$/.test(ext)) {
        openPanel(true);
        $("#mediaPath").value = path;
        setSeg("segVad", (state.config && state.config.vadMode) || "auto");
      } else {
        appAlert("这个界面只接受音频或视频文件。", "添加文件");
      }
    }
  } catch (e) { /* 当前不是桌面窗口时忽略 */ }
  nativeDropTimer = setTimeout(pollNativeDroppedFiles, 200);
}
if (new URLSearchParams(location.search).get("desktop") === "1") {
  setTimeout(pollNativeDroppedFiles, 700);
}

$("#btnStart").addEventListener("click", async () => {
  const path = $("#mediaPath").value.trim();
  if (!path) { appAlert("请先选择或粘贴一个音视频文件路径"); return; }
  if (!state.ffmpegOk) {
    const go = await confirmDialog("无法开始生成：缺少 ffmpeg，是否现在下载安装？",
      { title: "下载ffmpeg", okText: "下载并安装" });
    if (go) {
      try {
        await api("/api/ffmpeg/install", { method: "POST", body: "{}" });
      } catch (e) {
        appAlert("启动下载失败：" + e.message, "下载ffmpeg");
        return;
      }
      $("#ffmpegMask").classList.remove("hidden");
      ffWatchProgress();
    }
    return;
  }
  const model = $("#selModel").value;
  if (!model) { appAlert("没有可用的模型，请先在设置里指定模型目录"); return; }

  const btn = $("#btnStart");
  btn.disabled = true;
  btn.textContent = "提交中…";
  try {
    await api("/api/tasks", {
      method: "POST",
      body: JSON.stringify({
        path,
        model,
        language: $("#selLang").value,
        maxLen: Number($("#inpMaxLen").value) || 0,
        prompt: $("#inpPrompt").value,
        vadMode: getSeg("segVad"),
      }),
    });
    openPanel(false);
    $("#mediaPath").value = "";
    history.replaceState(null, "", "#");
    showPage("list");
    await loadTaskList();
  } catch (e) {
    appAlert("提交失败：" + e.message, "提交失败");
  } finally {
    btn.disabled = false;
    btn.textContent = "开始生成";
  }
});

/* ---------------- 字幕列表 ---------------- */

/* ---------------- 键盘：空格播放 / Enter 结束编辑 ---------------- */

function isEditableTarget(t) {
  if (!t || !t.closest) return false;
  return !!t.closest('input, textarea, select, button, a, [contenteditable="true"], [contenteditable=""]');
}

/** 真的在"写文字/改时间"吗？（按钮、链接不算） */
function isTextEditing(t) {
  if (!t || !t.closest) return false;
  return !!t.closest('input, textarea, select, [contenteditable="true"], [contenteditable=""]');
}

/** 空格会被当成"打字"的目标：真正的文字输入框（下拉框、按钮、滑杆、复选框不算） */
function isTypingTarget(el) {
  if (!el) return false;
  // 视频控件（含它 shadow DOM 里的原生按钮/滑条）永远不算"在打字"
  if (el.id === "player" || (el.closest && el.closest("#playerBox"))) return false;
  try {
    const root = el.getRootNode && el.getRootNode();
    if (root && root !== document) return false;      // 在 shadow 树里的也不算
  } catch (e) { /* ignore */ }
  if (el.isContentEditable) return true;
  const tag = (el.tagName || "").toUpperCase();
  if (tag === "TEXTAREA") return true;
  if (tag === "INPUT") {
    const ty = (el.getAttribute("type") || "text").toLowerCase();
    return ["checkbox", "radio", "range", "button", "submit", "reset", "file", "color", "hidden"]
      .indexOf(ty) < 0;
  }
  return false;
}

function bindEditKeys(el) {
  // 编辑字幕/译文时：Enter = 完成编辑并退出，Ctrl+Enter = 换行
  el.addEventListener("keydown", (ev) => {
    if (ev.key !== "Enter") return;
    if (ev.ctrlKey || ev.metaKey) {
      ev.preventDefault();
      try {
        document.execCommand("insertLineBreak");
      } catch (e) { /* ignore */ }
      el.dispatchEvent(new Event("input", { bubbles: true }));
      return;
    }
    ev.preventDefault();
    el.blur();
  });
}

// 空格永远只做播放/暂停（编辑文字时除外）。
// 用捕获阶段 + 看 document.activeElement：点过视频后焦点可能落在原生控件的按钮上
// （它们在 video 的 shadow DOM 里，e.target 拿不到），不拦住的话空格会变成"再点一次那个按钮"。
function onSpaceKey(e) {
  if (e.code !== "Space" && e.key !== " ") return;
  if (e.ctrlKey || e.altKey || e.metaKey || e.shiftKey) return;
  const ae = document.activeElement;
  if (isTypingTarget(ae)) return;                               // 只在真正打字时让空格输入
  if (document.querySelector(".modal-mask:not(.hidden)")) return; // 有弹窗时不抢空格
  const page = $("#page-edit");
  if (!page || page.classList.contains("hidden")) return;
  const p = $("#player");
  if (!p || !p.getAttribute("src")) return;
  e.preventDefault();
  e.stopPropagation();      // 别让 shadow DOM 里的原生按钮看到这次空格
  if (ae && ae !== document.body && typeof ae.blur === "function") {
    try { ae.blur(); } catch (err) { /* ignore */ }
  }
  if (p.paused) p.play().catch(() => {});
  else p.pause();
}

window.addEventListener("keydown", onSpaceKey, true);

// 按钮类的空格是"松开才触发"，所以 keyup 也一并拦掉
function onSpaceKeyUp(e) {
  if (e.code !== "Space" && e.key !== " ") return;
  if (e.ctrlKey || e.altKey || e.metaKey || e.shiftKey) return;
  if (isTypingTarget(document.activeElement)) return;
  if (document.querySelector(".modal-mask:not(.hidden)")) return;
  const page = $("#page-edit");
  if (!page || page.classList.contains("hidden")) return;
  const p = $("#player");
  if (!p || !p.getAttribute("src")) return;
  e.preventDefault();
  e.stopPropagation();
}
window.addEventListener("keyup", onSpaceKeyUp, true);

// 点过播放器 / 音频面板上的按钮、音量滑杆之后把焦点收回来，
// 免得它们一直"占着"空格键（空格只负责播放/暂停）。
document.addEventListener("pointerup", () => {
  setTimeout(() => {
    const ae = document.activeElement;
    if (!ae || ae === document.body) return;
    if (isTypingTarget(ae)) return;
    const tag = (ae.tagName || "").toUpperCase();
    if (tag === "SELECT") return;
    if (ae.closest && (ae.closest("#playerBox") || ae.closest("#audioPanel"))) {
      try { ae.blur(); } catch (e) { /* ignore */ }
      // 视频原生控件在 shadow DOM 里，blur 宿主不一定能清干净：把焦点收回到 body
      try {
        if (ae.id === "player" || document.activeElement === ae) {
          document.body.setAttribute("tabindex", "-1");
          document.body.focus({ preventScroll: true });
        }
      } catch (e) { /* ignore */ }
    }
  }, 0);
}, true);

// Ctrl+Z 撤回（正在写文字时交给输入框自己的撤回）
document.addEventListener("keydown", (e) => {
  if (!(e.ctrlKey || e.metaKey) || e.altKey || e.shiftKey) return;
  if (e.key !== "z" && e.key !== "Z") return;
  if (isTextEditing(e.target)) return;
  const page = $("#page-edit");
  if (!page || page.classList.contains("hidden")) return;
  e.preventDefault();
  undoLast();
});

function statusPill(t) {
  const msg = escapeHtml(t.message || "");
  const tip = msg ? ' title="' + msg + '"' : "";
  if (t.status === "complete") {
    return '<span class="pill ok"' + tip + ">已完成</span>";
  }
  if (t.status === "stopped") {
    return '<span class="pill stop"' + tip + ">已停止</span>";
  }
  if (t.status === "fail") {
    return '<span class="pill fail"' + tip + ">失败</span>";
  }
  const label = t.status === "waiting" ? "排队中" : "处理中";
  const pct = Math.round(t.progress || 0);
  return '<span class="pill run"' + tip + ">" + label + (pct ? " " + pct + "%" : "") + "</span>";
}

function trBadge(t) {
  const n = t.translated || 0;
  if (t.trStatus === "running") {
    return '<span class="pill run ml6">译 ' + Math.round(t.trProgress || 0) + "%</span>";
  }
  if (t.trStatus === "idle" && /^(已停止|已取消)$/.test((t.trMessage || "").trim())) {
    return '<span class="pill stop ml6" title="' + escapeHtml(t.trMessage || "") + '">已停止</span>';
  }
  if (n > 0) {
    return '<span class="pill ok ml6" title="' + escapeHtml(t.trMessage || "") + '">已译 '
      + n + " 条</span>";
  }
  return "";
}

async function loadTaskList() {
  let list;
  try {
    list = await api("/api/tasks");
  } catch (e) {
    return;
  }
  const tbody = $("#tblTasks tbody");
  tbody.innerHTML = "";
  $("#listEmpty").classList.toggle("hidden", list.length > 0);

  const polling = list.some((t) => t.status === "waiting" || t.status === "processing"
    || t.trStatus === "running");

  for (const t of list) {
    const tr = document.createElement("tr");
    const canExport = t.status === "complete" && (t.count || 0) > 0;
    const canTranslate = t.status === "complete" && (t.count || 0) > 0;
    const running = t.status === "waiting" || t.status === "processing"
      || t.trStatus === "running";
    tr.innerHTML = `
      <td class="name" title="${escapeHtml(t.path)}">${escapeHtml(t.name)}</td>
      <td>${statusPill(t)}${trBadge(t)}</td>
      <td>${t.count || 0}</td>
      <td>${escapeHtml(t.createTime || "")}</td>
      <td class="ops">
        <button class="btn ghost btn-sm btn-open">打开</button>
        ${running ? '<button class="btn danger btn-sm btn-stop">停止</button>' : ""}
        ${(t.status === "fail" || t.status === "stopped") ? '<button class="btn primary btn-sm btn-retry">重新生成</button>' : ""}
        ${(canTranslate && t.trStatus !== "running") ? '<button class="btn ghost btn-sm btn-tr">翻译</button>' : ""}
        ${canExport ? '<button class="btn primary btn-sm btn-export">导出</button>' : ""}
        <button class="btn danger btn-sm btn-del">删除</button>
      </td>`;
    tr.querySelector(".btn-open").addEventListener("click", () => openEditor(t.id));
    const stopBtn = tr.querySelector(".btn-stop");
    if (stopBtn) stopBtn.addEventListener("click", async () => {
      const ok = await confirmDialog(
        "确定停止「" + (t.name || "") + "」的处理？已经处理出来的部分会保留。",
        { title: "停止任务", okText: "停止" });
      if (!ok) return;
      stopBtn.disabled = true;
      try {
        await api("/api/tasks/" + t.id + "/cancel", { method: "POST", body: "{}" });
      } catch (e) {
        appAlert("停止失败：" + e.message, "停止失败");
      }
      loadTaskList();
    });
    const trBtn = tr.querySelector(".btn-tr");
    if (trBtn) trBtn.addEventListener("click", () => openTranslate(t.id));
    const retryBtn = tr.querySelector(".btn-retry");
    if (retryBtn) retryBtn.addEventListener("click", async () => {
      retryBtn.disabled = true;
      try {
        await api("/api/tasks/" + t.id + "/retry", { method: "POST", body: "{}" });
        showToast("已重新加入生成队列");
      } catch (e) {
        appAlert("重新生成失败：" + e.message, "重新生成");
      }
      loadTaskList();
    });
    const exp = tr.querySelector(".btn-export");
    if (exp) exp.addEventListener("click", () => exportTask(t.id));
    tr.querySelector(".btn-del").addEventListener("click", async () => {
      const ok = await confirmDialog(
        "确定删除「" + (t.name || "") + "」这条任务？" +
        ((t.status === "waiting" || t.status === "processing" || t.trStatus === "running")
          ? "它正在处理中，删除会同时中止正在进行的任务。" : "") +
        "删除后任务记录会一起清掉，源文件不受影响。",
        { title: "删除任务", okText: "删除" });
      if (!ok) return;
      try {
        await api("/api/tasks/" + t.id, { method: "DELETE" });
      } catch (e) {
        appAlert("删除失败：" + e.message, "删除失败");
      }
      loadTaskList();
    });
    tbody.appendChild(tr);
  }

  if (state.listTimer) { clearTimeout(state.listTimer); state.listTimer = null; }
  if (polling) {
    state.listTimer = setTimeout(() => {
      if (!$("#page-list").classList.contains("hidden")) loadTaskList();
    }, 1500);
  }
}

$("#btnRefreshList").addEventListener("click", loadTaskList);

async function exportTask(id, raw) {
  // 桌面版走"另存为"：WebView2 里 <a download> 会被静默吞掉，点了像没反应
  const pageEdit = $("#page-edit");
  const editing = !!pageEdit && !pageEdit.classList.contains("hidden");
  let format = "srt";
  let lang = "src";
  if (raw && String(raw).indexOf(":") >= 0) {
    const [f, l] = String(raw).split(":");
    format = f || "srt";
    lang = l || "src";
  } else if (raw) {
    format = String(raw);
    lang = viewLangFromSelect();
  } else if (editing) {
    format = ($("#selExportFmt") && $("#selExportFmt").value) || "srt";
    lang = viewLangFromSelect();
  }
  if (format === "embed") lang = "src";      // 内嵌用的是当前字幕，不分原文/译文
  const btn = $("#btnExport");
  const oldText = btn ? btn.textContent : "";
  if (btn) {
    btn.disabled = true;
    btn.textContent = "导出中…";
  }
  try {
    const r = await api("/api/export", {
      method: "POST",
      body: JSON.stringify({ id: id, fmt: format, lang: lang || "src" }),
    });
    if (r && r.path) showToast("已导出到 " + r.path);
  } catch (e) {
    appAlert("导出失败：" + e.message, "导出失败");
  } finally {
    if (btn) {
      btn.disabled = false;
      btn.textContent = oldText || "导出";
    }
  }
}

/* ---------------- 编辑页 ---------------- */

function stopTaskPoll() {
  if (state.pollTimer) {
    clearInterval(state.pollTimer);
    state.pollTimer = null;
  }
}

async function openEditor(id) {
  const rawHash = location.hash || "";
  const wantTime = (rawHash.match(/[?&]t=([\d.]+)/) || [])[1];
  const wantTr = /[?&]tr=1/.test(rawHash);
  const hashLang = (rawHash.match(/[?&]lang=(src|tr|both)/) || [])[1];
  let data;
  try {
    data = await api("/api/tasks/" + id + "/subs");
  } catch (e) {
    appAlert("打开失败：" + e.message, "打开失败");
    return;
  }
  stopTaskPoll();
  state.taskId = id;
  state.task = data.task;
  state.subs = data.subs || [];
  state.activeRow = -1;
  state.undoStack = [];
  state.undoKey = "";
  state.undoTime = 0;
  updateUndoButton();

  if (location.hash !== "#/task/" + id) {
    history.replaceState(null, "", "#/task/" + id);
  }

  $("#editTitle").textContent = data.task.name || "-";
  const player = $("#player");

  // 仅导入字幕：没有媒体文件，左栏整块不要
  const subOnly = data.task.kind === "import"
    || /\.(srt|vtt|ass|ssa|sub)$/i.test(data.task.path || "");
  state.subOnly = subOnly;
  const body = document.querySelector(".edit-body");
  if (body) body.classList.toggle("no-player", subOnly);
  if (subOnly) {
    player.removeAttribute("src");
    try { player.load(); } catch (e) { /* ignore */ }
  } else {
    player.src = data.task.path ? "/media?path=" + encodeURIComponent(data.task.path) : "";
  }
  $("#playerTip").textContent = data.task.path || "";

  // 音频素材：用紧凑的音频面板代替黑色视频框
  const audio = !subOnly && isAudioFile(data.task.path);
  state.audioMode = audio;
  $("#playerBox").classList.toggle("hidden-media", audio);
  $("#audioPanel").classList.toggle("hidden", !audio);
  $("#audioSub").textContent = "";
  if (audio) {
    $("#audioName").textContent = data.task.name || "";
  $("#audioToggle").innerHTML = ICON.play;
    $("#audioBarInner").style.width = "0%";
    $("#audioTime").textContent = "0:00 / " + fmtClock(data.task.duration || 0);
  }
  player.onloadedmetadata = () => {
    if (wantTime) {
      player.currentTime = Math.max(0, parseFloat(wantTime) - 0.05);
    }
    updateOverlay();
    updateAudioProgress();
  };

  renderSubs();
  updateStatus();
  showPage("edit");
  player.pause();
  updateVideoBar();
  applySubScale();
  const lang0 = hashLang || savedViewLang();
  setSelectLang(lang0);
  applyViewLang(lang0);
  syncExportControls();          // 音频/纯字幕时禁用"视频（内嵌软字幕）"

  if (data.task.status === "waiting" || data.task.status === "processing") {
    state.pollTimer = setInterval(pollTask, 900);
  }
  if (data.task.trStatus === "running") {
    watchTranslate(id, true);        // 打开时就在翻译：翻完自动刷新字幕
  }

  if (wantTr) {
    openTranslate(id);
  }
}

async function pollTask() {
  if (!state.taskId) return;
  let t;
  try {
    t = await api("/api/tasks/" + state.taskId);
  } catch (e) {
    return;
  }
  state.task = t;
  updateStatus();

  if (t.status === "complete" || t.status === "fail") {
    stopTaskPoll();
    try {
      const data = await api("/api/tasks/" + state.taskId + "/subs");
      state.subs = data.subs || [];
      state.undoStack = [];
      state.undoKey = "";
      state.undoTime = 0;
      updateUndoButton();
      renderSubs();
      updateStatus();
    } catch (e) { /* ignore */ }
  }
}

function updateStatus() {
  const t = state.task;
  if (!t) return;
  const pct = Math.round(t.progress || 0);
  $("#progressBar").style.width = (t.status === "complete" ? 100 : pct) + "%";
  if (t.status === "complete") {
    $("#taskStatus").textContent = `已完成，共 ${state.subs.length} 条`;
  } else if (t.status === "fail") {
    $("#taskStatus").textContent = "失败：" + (t.message || "");
  } else {
    $("#taskStatus").textContent = (t.message || "处理中") + (pct ? ` ${pct}%` : "");
  }
}

function renderSubs() {
  const box = $("#subsList");
  const frag = document.createDocumentFragment();
  state.subs.forEach((s, i) => {
    const row = document.createElement("div");
    row.className = "sub-row";
    row.dataset.i = i;
    const rowLocked = !!(s.lockedSrc || s.lockedTr);
    row.innerHTML = `
      <span class="idx">${i + 1}</span>
      <span class="ts-edit">
        <input class="ts-in start" value="${fmtTime(s.start)}" spellcheck="false" />
        <span class="ts-arrow">→</span>
        <input class="ts-in end" value="${fmtTime(s.end)}" spellcheck="false" />
      </span>
      <span class="txt-wrap">
        <span class="txt src${s.lockedSrc ? " locked" : ""}" contenteditable="${s.lockedSrc ? "false" : "true"}" spellcheck="false">${escapeHtml(s.text)}</span>
        <span class="txt tr${s.lockedTr ? " locked" : ""}" contenteditable="${s.lockedTr ? "false" : "true"}" spellcheck="false">${escapeHtml(s.transText || "")}</span>
      </span>
      <span class="row-ops">
        <button class="row-btn lock-row${rowLocked ? " on" : ""}" title="${rowLocked ? "解锁" : "锁定"}">${rowLocked ? ICON.lock : ICON.unlock}</button>
        <button class="row-btn play" title="从这里播放">${ICON.play}</button>
        <button class="row-btn del" title="删除这条字幕"><svg viewBox="0 0 24 24" width="11" height="11" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" aria-hidden="true"><path d="M6 6l12 12M18 6L6 18"/></svg></button>
      </span>`;

    // 时间轴编辑
    const inStart = row.querySelector(".ts-in.start");
    const inEnd = row.querySelector(".ts-in.end");
    const commitTs = () => {
      const a = parseTs(inStart.value);
      const b = parseTs(inEnd.value);
      const cur = state.subs[i];
      if (!cur) return;
      if (a === null && b === null) {
        inStart.value = fmtTime(cur.start);
        inEnd.value = fmtTime(cur.end);
        return;
      }
      let start = a === null ? cur.start : a;
      let end = b === null ? cur.end : b;
      if (end <= start) end = start + 0.5;
      if (Math.abs(start - cur.start) > 0.001 || Math.abs(end - cur.end) > 0.001) {
        pushUndo("修改时间轴", "ts" + i);
      }
      cur.start = Math.round(start * 100) / 100;
      cur.end = Math.round(end * 100) / 100;
      inStart.value = fmtTime(cur.start);
      inEnd.value = fmtTime(cur.end);
      scheduleSave();
      refreshTrackSoon();
      updateOverlay();
    };
    [inStart, inEnd].forEach((el) => {
      el.addEventListener("blur", commitTs);
      el.addEventListener("keydown", (ev) => {
        if (ev.key === "Enter") { ev.preventDefault(); el.blur(); }
      });
    });

    row.querySelector(".row-btn.play").addEventListener("click", () => {
      const p = $("#player");
      p.currentTime = Math.max(0, (s.start || 0) - 0.05);
      p.play().catch(() => {});
    });

    row.querySelector(".row-btn.del").addEventListener("click", () => {
      pushUndo("删除字幕");
      const removed = state.subs.splice(i, 1)[0];
      renumberSubs();
      renderSubs();
      updateStatus();
      scheduleSave();
      showToast("已删除第 " + (i + 1) + " 条字幕", () => {
        pushUndo("恢复删除的字幕");
        state.subs.splice(Math.min(i, state.subs.length), 0, removed);
        renumberSubs();
        renderSubs();
        updateStatus();
        scheduleSave();
      });
    });

    const txt = row.querySelector(".txt.src");
    txt.addEventListener("input", () => {
      pushUndo("修改字幕原文", "txt" + i);
      state.subs[i].text = txt.textContent;
      scheduleSave();
      refreshTrackSoon();
    });
    txt.addEventListener("blur", saveSubs);
    bindEditKeys(txt);

    const trTxt = row.querySelector(".txt.tr");
    trTxt.addEventListener("input", () => {
      pushUndo("修改字幕译文", "tr" + i);
      state.subs[i].transText = trTxt.textContent;
      scheduleSave();
    });
    trTxt.addEventListener("blur", saveSubs);
    bindEditKeys(trTxt);

    // 一行一个锁：原文和译文一起锁/解锁；锁上后变灰、不可编辑，AI 翻译也不会覆盖译文
    const lockBtn = row.querySelector(".lock-row");
    if (lockBtn) {
      lockBtn.addEventListener("click", () => {
        const cur = state.subs[i];
        if (!cur) return;
        const was = !!(cur.lockedSrc || cur.lockedTr);
        pushUndo(was ? "解锁字幕" : "锁定字幕");
        cur.lockedSrc = !was;
        cur.lockedTr = !was;
        renderSubs();
        updateStatus();
        scheduleSave();
        showToast(was ? "已解锁" : "已锁定");
      });
    }

    // 生成中的任务：只读，避免把半成品改回去
    if (!(state.task && state.task.status === "complete")) {
      [inStart, inEnd].forEach((el) => { el.disabled = true; });
      row.querySelectorAll(".txt").forEach((el) => { el.contentEditable = "false"; });
      row.querySelector(".row-btn.del").disabled = true;
      row.querySelector(".row-btn.del").style.opacity = ".3";
    }
    // 锁定的行：时间轴（起始/结束）也不能编辑
    if (rowLocked) {
      [inStart, inEnd].forEach((el) => { el.disabled = true; });
    }
    if (state.subOnly) {
      const pb = row.querySelector(".row-btn.play");
      if (pb) pb.style.display = "none";
    }
    frag.appendChild(row);
  });
  box.innerHTML = "";
  box.appendChild(frag);
  updateOverlay();
  refreshTrack();
}

/* ---------------- 播放器字幕叠加 ---------------- */

const SUB_SCALE_KEY = "localsubs.subScale";

function currentSubIndex() {
  const p = $("#player");
  const t = p ? p.currentTime : 0;
  for (let i = 0; i < state.subs.length; i++) {
    const s = state.subs[i];
    if (s.start <= t + 0.02 && t < s.end + 0.02) return i;
  }
  return -1;
}

function applySubScale() {
  const sel = $("#selSubShow");
  const val = sel ? sel.value : "1.3";
  state.showSub = val !== "off";
  state.subScale = state.showSub ? parseFloat(val) || 1.3 : 1.3;
  try { localStorage.setItem(SUB_SCALE_KEY, val); } catch (e) { /* ignore */ }

  const box = $("#playerBox");
  const overlay = $("#subOverlay");
  if (!box || !overlay) return;
  overlay.classList.toggle("hidden", !state.showSub);

  // 音频模式没有视频画面，用音频面板宽度做基准
  const panel = $("#audioPanel");
  const baseW = (state.audioMode && panel && panel.clientWidth)
    ? panel.clientWidth
    : (box.clientWidth || 640);
  const size = Math.max(13, Math.min(40, baseW * 0.026)) * state.subScale;
  overlay.style.fontSize = size.toFixed(1) + "px";

  const audioSub = $("#audioSub");
  if (audioSub) {
    audioSub.style.fontSize = size.toFixed(1) + "px";
    audioSub.classList.toggle("hidden", !state.showSub);
  }
  setNativeCues(isFullscreenVideo());
  updateOverlay();
}

function updateOverlay() {
  const overlay = $("#subOverlay");
  if (!overlay) return;
  const audioSub = $("#audioSub");
  const clearAudioSub = () => { if (audioSub) audioSub.textContent = ""; };
  const page = $("#page-edit");
  if (page && page.classList.contains("hidden")) {
    overlay.innerHTML = "";
    clearAudioSub();
    return;
  }
  if (!state.showSub) {
    overlay.innerHTML = "";
    clearAudioSub();
    return;
  }
  const idx = currentSubIndex();
  const text = idx >= 0 ? subDisplayText(state.subs[idx]) : "";
  if (audioSub) audioSub.textContent = state.audioMode ? text : "";
  if (overlay.dataset.idx === String(idx) && overlay.dataset.text === text) return;
  overlay.dataset.idx = String(idx);
  overlay.dataset.text = text;
  overlay.innerHTML = "";
  if (!text) return;
  for (const line of text.split("\n")) {
    const span = document.createElement("span");
    span.textContent = line;
    overlay.appendChild(span);
  }
}

/* ---------------- 原生字幕轨（全屏时使用） ---------------- */

let vttUrl = null;
let vttTimer = null;

function isFullscreenVideo() {
  const p = $("#player");
  const box = $("#playerBox");
  const el = document.fullscreenElement || document.webkitFullscreenElement;
  return !!el && (el === p || el === box);
}

function buildVtt() {
  const ts = (x) => fmtTime(x).replace(",", ".");
  const out = ["WEBVTT", ""];
  state.subs.forEach((s, i) => {
    const text = subDisplayText(s);
    if (!text) return;
    out.push(String(i + 1));
    out.push(ts(s.start) + " --> " + ts(s.end));
    out.push(text.replace(/\r/g, ""));
    out.push("");
  });
  return out.join("\n");
}

/* 字幕全部由页面自己画（窗口内和全屏都一样），不再用原生字幕轨，
   所以这里只负责显隐，不再动 track。 */
function setNativeCues() {
  const overlay = $("#subOverlay");
  if (overlay) overlay.classList.toggle("hidden", !state.showSub);
}

function refreshTrack() {
  const tr = $("#subTrack");
  if (!tr) return;
  try {
    if (vttUrl) URL.revokeObjectURL(vttUrl);
    vttUrl = URL.createObjectURL(new Blob([buildVtt()], { type: "text/vtt;charset=utf-8" }));
    tr.src = vttUrl;
    tr.addEventListener("load", () => setNativeCues(isFullscreenVideo()), { once: true });
  } catch (e) {
    return;
  }
  setNativeCues(isFullscreenVideo());
}

function refreshTrackSoon() {
  if (vttTimer) clearTimeout(vttTimer);
  vttTimer = setTimeout(refreshTrack, 600);
}

function onFullscreenChanged() {
  const fsBtn = $("#btnFs");
  if (fsBtn) {
    const on = isFullscreenVideo();
    fsBtn.innerHTML = on ? ICON.fsExit : ICON.fs;
    fsBtn.title = on ? "退出全屏（Esc）" : "全屏（也可以双击画面）";
  }
  setNativeCues();
  applySubScale();          // 全屏后按新宽度重算字幕字号
  updateOverlay();
}

document.addEventListener("fullscreenchange", onFullscreenChanged);
document.addEventListener("webkitfullscreenchange", onFullscreenChanged);

function togglePlayerFullscreen() {
  const box = $("#playerBox");
  if (!box) return;
  const el = document.fullscreenElement || document.webkitFullscreenElement;
  if (el) {
    try { document.exitFullscreen && document.exitFullscreen(); } catch (e) { /* ignore */ }
    return;
  }
  const tip = $("#playerTip");
  const fail = (err) => {
    if (tip) tip.textContent = "全屏失败：" + ((err && err.message) || err || "未知原因");
  };
  try {
    if (!box.requestFullscreen) return fail("这个内核不支持全屏接口");
    const req = box.requestFullscreen();
    if (req && typeof req.catch === "function") req.catch(fail);
  } catch (e) {
    fail(e);
  }
}

/* 时间轴解析 / 序号重排 / 提示条 */

function parseTs(str) {
  if (str == null) return null;
  const t = String(str).trim().replace("，", ",").replace(/\s+/g, "");
  if (!t) return null;
  if (/^\d+(\.\d+)?$/.test(t)) return parseFloat(t);
  const m = t.match(/^(?:(\d+):)?(\d{1,2}):(\d{1,2})(?:[.,](\d{1,3}))?$/);
  if (!m) return null;
  const h = m[1] ? parseInt(m[1], 10) : 0;
  const mi = parseInt(m[2], 10);
  const se = parseInt(m[3], 10);
  if (mi > 59 || se > 59) return null;
  const ms = m[4] ? parseInt((m[4] + "00").slice(0, 3), 10) : 0;
  return h * 3600 + mi * 60 + se + ms / 1000;
}

function renumberSubs() {
  state.subs.forEach((s, idx) => { s.index = idx + 1; });
}

/* ---------------- 撤回（Ctrl+Z / 撤回按钮） ---------------- */

const UNDO_MAX = 60;

function updateUndoButton() {
  const btn = $("#btnUndo");
  if (!btn) return;
  const n = (state.undoStack || []).length;
  btn.disabled = !n;
  btn.style.opacity = n ? "" : ".45";
  btn.title = n
    ? "撤回：" + state.undoStack[n - 1].label + "（Ctrl+Z）"
    : "没有可撤回的操作（Ctrl+Z）";
}

/** 记一步可撤回的状态。key 相同且间隔很短时合并（连续打字只算一步）。 */
function pushUndo(label, key) {
  if (!state.taskId) return;
  const now = Date.now();
  if (key && key === state.undoKey && now - state.undoTime < 1200) {
    state.undoTime = now;
    return;
  }
  state.undoKey = key || "";
  state.undoTime = now;
  state.undoStack.push({
    subs: JSON.parse(JSON.stringify(state.subs || [])),
    label: label || "上一步操作",
  });
  if (state.undoStack.length > UNDO_MAX) state.undoStack.shift();
  updateUndoButton();
}

function undoLast() {
  const stack = state.undoStack || [];
  if (!stack.length) {
    showToast("没有可撤回的操作");
    return;
  }
  const last = stack.pop();
  state.subs = last.subs || [];
  state.undoKey = "";
  state.undoTime = 0;
  renumberSubs();
  renderSubs();
  updateStatus();
  updateUndoButton();
  saveSubs();
  showToast("已撤回：" + last.label);
}

let toastTimer = null;
let toastUndo = null;

function showToast(text, undoFn) {
  const box = $("#toast");
  if (!box) return;
  $("#toastText").textContent = text;
  toastUndo = undoFn || null;
  const btn = $("#toastUndo");
  if (btn) btn.classList.toggle("hidden", !toastUndo);
  box.classList.remove("hidden");
  if (toastTimer) clearTimeout(toastTimer);
  toastTimer = setTimeout(hideToast, 6000);
}

function hideToast() {
  const box = $("#toast");
  if (box) box.classList.add("hidden");
  toastUndo = null;
  if (toastTimer) { clearTimeout(toastTimer); toastTimer = null; }
}

function scheduleSave() {
  if (state.saveTimer) clearTimeout(state.saveTimer);
  state.saveTimer = setTimeout(saveSubs, 800);
}

function saveSubs() {
  if (state.saveTimer) { clearTimeout(state.saveTimer); state.saveTimer = null; }
  if (!state.taskId) return Promise.resolve();
  // 还在生成中的任务不接受保存，避免把半成品写回去覆盖最终结果
  if (!state.task || state.task.status !== "complete") return Promise.resolve();
  return api("/api/tasks/" + state.taskId + "/subs", {
    method: "PUT",
    body: JSON.stringify({ subs: state.subs }),
  }).catch(() => {});
}

/** 立刻把编辑内容写回服务器（翻译前要等它落地，否则翻译会用到旧原文）。 */
async function flushSave() {
  if (state.saveTimer) { clearTimeout(state.saveTimer); state.saveTimer = null; }
  try { await saveSubs(); } catch (e) { /* ignore */ }
}

$("#player").addEventListener("timeupdate", () => {
  const t = $("#player").currentTime;
  let idx = -1;
  for (let i = 0; i < state.subs.length; i++) {
    if (state.subs[i].start <= t && t <= state.subs[i].end) { idx = i; break; }
  }
  updateOverlay();
  if (idx === state.activeRow) return;
  state.activeRow = idx;
  $$(".sub-row").forEach((r, i) => r.classList.toggle("active", i === idx));
  if (idx >= 0) {
    const row = $(`.sub-row[data-i="${idx}"]`);
    if (row) row.scrollIntoView({ block: "nearest", behavior: "smooth" });
  }
});

["seeked", "play", "pause", "loadeddata"].forEach((ev) => {
  $("#player").addEventListener(ev, updateOverlay);
});

/* ---------------- 音频面板 ---------------- */

function mediaDuration() {
  const p = $("#player");
  if (isFinite(p.duration) && p.duration > 0) return p.duration;
  return (state.task && state.task.duration) || 0;
}

let audioScrubbing = false;
let audioScrubAt = 0;

function updateAudioProgress() {
  if (!state.audioMode) return;
  if (audioScrubbing) return;      // 拖动进度条时以指针位置为准，别被 timeupdate 冲掉
  const p = $("#player");
  const dur = mediaDuration();
  const cur = p.currentTime || 0;
  const pct = dur ? Math.min(100, (cur / dur) * 100) : 0;
  const inner = $("#audioBarInner");
  if (inner) inner.style.width = pct + "%";
  const tEl = $("#audioTime");
  if (tEl) tEl.textContent = fmtClock(cur) + " / " + fmtClock(dur);
}

$("#btnFs").addEventListener("click", (e) => {
  e.stopPropagation();
  togglePlayerFullscreen();
});

// 双击画面全屏：必须抢在 Chromium 自带的"双击视频全屏"前面挡住，
// 否则进的是 video 自己的全屏，字幕层不在里面就会消失。
function inPlayer(e) {
  const box = $("#playerBox");
  if (!box) return false;
  return e.target === box || box.contains(e.target);
}

window.addEventListener("dblclick", (e) => {
  if (!inPlayer(e)) return;
  const page = $("#page-edit");
  if (!page || page.classList.contains("hidden")) return;
  e.preventDefault();
  e.stopPropagation();
  togglePlayerFullscreen();
}, true);

// Chromium 自带"双击视频进全屏"是靠 click 的 detail 计数触发的，
// 光拦 dblclick 不够，这里把第二次点击也吃掉。
window.addEventListener("click", (e) => {
  if (e.detail < 2 || !inPlayer(e)) return;
  const page = $("#page-edit");
  if (!page || page.classList.contains("hidden")) return;
  e.preventDefault();
  e.stopPropagation();
}, true);

$("#audioToggle").addEventListener("click", () => {
  const p = $("#player");
  if (p.paused) p.play().catch(() => {});
  else p.pause();
});

$("#player").addEventListener("play", () => { $("#audioToggle").innerHTML = ICON.pause; });
$("#player").addEventListener("pause", () => { $("#audioToggle").innerHTML = ICON.play; });
$("#player").addEventListener("timeupdate", updateAudioProgress);
$("#player").addEventListener("seeked", updateAudioProgress);

$("#audioBack").addEventListener("click", () => {
  const p = $("#player");
  p.currentTime = Math.max(0, p.currentTime - 5);
});
$("#audioFwd").addEventListener("click", () => {
  const p = $("#player");
  p.currentTime = Math.min(mediaDuration() || 1e9, p.currentTime + 5);
});
/* 音频进度条：按下/拖动都能 seek，过程中时间和进度条实时跟着走 */
function audioSeekFrom(ev) {
  const box = $("#audioBar");
  const dur = mediaDuration();
  if (!box || !dur) return;
  const rect = box.getBoundingClientRect();
  const ratio = Math.min(1, Math.max(0, (ev.clientX - rect.left) / (rect.width || 1)));
  const t = ratio * dur;
  const inner = $("#audioBarInner");
  if (inner) inner.style.width = (ratio * 100) + "%";
  const tEl = $("#audioTime");
  if (tEl) tEl.textContent = fmtClock(t) + " / " + fmtClock(dur);
  const now = Date.now();
  if (audioScrubbing && now - audioScrubAt < 60) return;   // 拖的时候别把播放器刷爆
  audioScrubAt = now;
  const p = $("#player");
  try { p.currentTime = Math.max(0, Math.min(dur - 0.05, t)); } catch (e) { /* ignore */ }
}

$("#audioBar").addEventListener("pointerdown", (ev) => {
  if (ev.button !== 0) return;
  audioScrubbing = true;
  audioScrubAt = 0;
  try { $("#audioBar").setPointerCapture(ev.pointerId); } catch (e) { /* ignore */ }
  audioSeekFrom(ev);
  ev.preventDefault();
});

$("#audioBar").addEventListener("pointermove", (ev) => {
  if (!audioScrubbing) return;
  audioSeekFrom(ev);
  ev.preventDefault();
});

function endAudioScrub(ev) {
  if (!audioScrubbing) return;
  audioScrubbing = false;
  try { $("#audioBar").releasePointerCapture(ev.pointerId); } catch (e) { /* ignore */ }
  updateAudioProgress();
}

$("#audioBar").addEventListener("pointerup", endAudioScrub);
$("#audioBar").addEventListener("pointercancel", endAudioScrub);

/* ---------------- 音量（记忆到配置里） ---------------- */

let volTimer = null;
let applyingVol = false;
let volBeforeMute = 0.5;      // 记住静音/滑到 0 之前的音量，取消静音时恢复它

function updateMuteIcon() {
  const p = $("#player");
  if (!p) return;
  const icon = (p.muted || p.volume === 0) ? ICON.soundMute
    : (p.volume < 0.5 ? ICON.soundLow : ICON.soundHigh);
  ["#audioMute", "#btnMute"].forEach((sel) => {
    const btn = $(sel);
    if (btn) btn.innerHTML = icon;
  });
}

function applyVolume(v) {
  const p = $("#player");
  if (!p) return;
  let val = (typeof v === "number" && isFinite(v)) ? v : 1;
  val = Math.min(1, Math.max(0, val));
  if (val > 0) volBeforeMute = val;      // 只要不是 0，就记成"上次的音量"
  applyingVol = true;
  p.volume = val;
  p.muted = val === 0;
  applyingVol = false;
  ["#audioVol", "#vidVol"].forEach((sel) => {
    const slider = $(sel);
    if (slider) slider.value = String(Math.round(val * 100));
  });
  updateMuteIcon();
}

function persistVolume(v) {
  if (applyingVol) return;
  if (volTimer) clearTimeout(volTimer);
  volTimer = setTimeout(() => {
    api("/api/config", { method: "POST", body: JSON.stringify({ volume: v }) }).catch(() => {});
  }, 400);
}

function onVolumeSlider(el) {
  const p = $("#player");
  const v = Number(el.value) / 100;
  if (v > 0) volBeforeMute = v;
  applyingVol = true;
  p.volume = v;
  p.muted = v === 0;
  applyingVol = false;
  updateMuteIcon();
  persistVolume(v);
}

$("#audioVol").addEventListener("input", (e) => onVolumeSlider(e.target));
$("#vidVol").addEventListener("input", (e) => onVolumeSlider(e.target));

function toggleMute() {
  const p = $("#player");
  if (p.muted || p.volume === 0) {
    // 取消静音：恢复上一次的音量（不是满音量）
    applyVolume(volBeforeMute || 0.5);
  } else {
    // 只静音，不动滑杆、不改记忆的音量；配置里也保留原音量
    p.muted = true;
    updateMuteIcon();
  }
}

$("#audioMute").addEventListener("click", toggleMute);
$("#btnMute").addEventListener("click", toggleMute);

$("#player").addEventListener("volumechange", () => {
  const p = $("#player");
  // 静音时别把滑杆拉到 0（否则下次"取消静音"就找不回原音量了）
  if (!p.muted) {
    ["#audioVol", "#vidVol"].forEach((sel) => {
      const slider = $(sel);
      if (slider) slider.value = String(Math.round(p.volume * 100));
    });
  }
  updateMuteIcon();
  if (!p.muted) persistVolume(p.volume);      // 静音不写配置，保留用户的音量设置
});

/* ---------------- 视频播放条（自己的控件，<video> 不再用原生 controls） ---------------- */

let vidScrubbing = false;

function vidDuration() {
  const p = $("#player");
  if (!p) return 0;
  if (isFinite(p.duration) && p.duration > 0) return p.duration;
  return (state.task && state.task.duration) || 0;
}

function updateVideoBar() {
  const p = $("#player");
  if (!p) return;
  const btn = $("#btnPlay");
  if (btn) btn.innerHTML = p.paused ? ICON.play : ICON.pause;
  const dur = vidDuration();
  const time = $("#vidTime");
  if (time) time.textContent = fmtClock(p.currentTime || 0) + " / " + fmtClock(dur);
  const seek = $("#vidSeek");
  if (seek && !vidScrubbing && dur > 0) {
    seek.value = String(Math.round((p.currentTime || 0) / dur * 1000));
  }
  const box = $("#playerBox");
  if (box) box.classList.toggle("paused", p.paused);
}

function toggleVideoPlay() {
  const p = $("#player");
  if (!p || !p.getAttribute("src")) return;
  if (p.paused) p.play().catch(() => {});
  else p.pause();
}

$("#btnPlay").addEventListener("click", toggleVideoPlay);

$("#vidSeek").addEventListener("pointerdown", () => { vidScrubbing = true; });
$("#vidSeek").addEventListener("input", (e) => {
  const p = $("#player");
  const dur = vidDuration();
  if (!p || !dur) return;
  const t = (Number(e.target.value) / 1000) * dur;
  try { p.currentTime = Math.max(0, Math.min(dur - 0.02, t)); } catch (err) { /* ignore */ }
  const time = $("#vidTime");
  if (time) time.textContent = fmtClock(t) + " / " + fmtClock(dur);
});
function endVidScrub() { vidScrubbing = false; updateVideoBar(); }
$("#vidSeek").addEventListener("change", endVidScrub);
// 在 window 上收尾更稳：滑杆可能在 pointerup 时被 blur 掉，收不到自己的事件
window.addEventListener("pointerup", () => { if (vidScrubbing) endVidScrub(); }, true);
window.addEventListener("pointercancel", () => { if (vidScrubbing) endVidScrub(); }, true);

["timeupdate", "play", "pause", "loadedmetadata", "durationchange", "seeked", "emptied"]
  .forEach((ev) => $("#player").addEventListener(ev, updateVideoBar));

// 单击画面播放/暂停；双击是全屏，所以延迟一下再切，避免双击时来回切两次
let vidClickTimer = null;
$("#player").addEventListener("click", () => {
  if (vidClickTimer) { clearTimeout(vidClickTimer); vidClickTimer = null; return; }
  vidClickTimer = setTimeout(() => { vidClickTimer = null; toggleVideoPlay(); }, 220);
});

/** 把界面上的选择写进配置文件（退出再开还在）。 */
function savePref(k, v) {
  if (state.config) state.config[k] = v;
  api("/api/config", { method: "POST", body: JSON.stringify({ [k]: v }) }).catch(() => {});
}

$("#selSubShow").addEventListener("change", () => {
  applySubScale();
  savePref("subScale", $("#selSubShow").value);
});

(function initSubScale() {
  const sel = $("#selSubShow");
  let saved = null;
  try { saved = localStorage.getItem(SUB_SCALE_KEY); } catch (e) { saved = null; }
  if (saved && sel && Array.prototype.some.call(sel.options, (o) => o.value === saved)) {
    sel.value = saved;
  }
  applySubScale();
})();

if (window.ResizeObserver) {
  const ro = new ResizeObserver(() => {
    const box = $("#playerBox");
    const panel = $("#audioPanel");
    const baseW = (state.audioMode && panel && panel.clientWidth)
      ? panel.clientWidth
      : ((box && box.clientWidth) || 640);
    const size = Math.max(13, Math.min(40, baseW * 0.026)) * (state.subScale || 1.3);
    if (state.showSub) {
      const overlay = $("#subOverlay");
      if (overlay) overlay.style.fontSize = size.toFixed(1) + "px";
      const audioSub = $("#audioSub");
      if (audioSub) audioSub.style.fontSize = size.toFixed(1) + "px";
    }
  });
  const box = $("#playerBox");
  const panel = $("#audioPanel");
  if (box) ro.observe(box);
  if (panel) ro.observe(panel);
}

$("#btnBack").addEventListener("click", () => {
  stopTaskPoll();
  saveSubs();
  state.taskId = null;
  history.replaceState(null, "", "#");
  showPage("list");
  loadTaskList();
});

$("#btnExport").addEventListener("click", () => {
  if (!state.taskId) return;
  saveSubs();
  exportTask(state.taskId);
});

$("#selExportLang").addEventListener("change", () => {
  const lang = viewLangFromSelect();
  applyViewLang(lang);
  saveViewLang(lang);
});

/** 格式/语言两个下拉的联动：内嵌视频时语言无意义；音频或纯字幕时不能内嵌。 */
function syncExportControls() {
  const fmtSel = $("#selExportFmt");
  const langSel = $("#selExportLang");
  if (!fmtSel || !langSel) return;
  const embedOpt = Array.prototype.find.call(fmtSel.options, (o) => o.value === "embed");
  const noVideo = !!state.audioMode || !!state.subOnly;
  if (embedOpt) {
    embedOpt.disabled = noVideo;
    embedOpt.hidden = noVideo;
    if (noVideo && fmtSel.value === "embed") fmtSel.value = "srt";
  }
  langSel.disabled = fmtSel.value === "embed";
  langSel.title = langSel.disabled
    ? "内嵌视频固定用当前显示的字幕，不再区分原文/译文"
    : "显示/导出原文、译文还是双语";
}

$("#selExportFmt").addEventListener("change", () => {
  syncExportControls();
  savePref("exportFmt", $("#selExportFmt").value);
});

$("#btnTranslate").addEventListener("click", async () => {
  if (!state.taskId) return;
  await flushSave();          // 先把改过的原文写回服务器，再开翻译
  openTranslate(state.taskId);
});

$("#btnUndo").addEventListener("click", () => {
  undoLast();
});

$("#btnAddSub").addEventListener("click", () => {
  if (!state.taskId) return;
  if (!state.task || state.task.status !== "complete") {
    showToast("任务还在生成中，完成后再添加字幕");
    return;
  }
  const p = $("#player");
  const subs = state.subs;
  pushUndo("新增字幕");
  // 没有媒体（仅导入字幕）时，就接在最后一条后面
  const t = state.subOnly
    ? (subs.length ? Number(subs[subs.length - 1].end) || 0 : 0)
    : Math.max(0, Number(p.currentTime) || 0);

  // 按时间找到该插到哪一行后面
  let pos = subs.length;
  for (let i = 0; i < subs.length; i++) {
    const s = subs[i];
    if (t < s.start) { pos = i; break; }                    // 落在这一句之前
    if (s.start <= t && t < s.end) { pos = i + 1; break; }  // 落在这一句里面 → 插到它后面
  }

  const start = Math.round(t * 100) / 100;
  // 默认：新句从当前时间开始、占 2 秒（不压到下一句）
  let end = Math.round((start + 2) * 100) / 100;
  const next = subs[pos];
  if (next && next.start > start && next.start < end) {
    end = Math.round(next.start * 100) / 100;   // 不要压到下一句
  }
  if (end <= start) end = start + 0.5;

  // 有上一句时：把它原来的时间段从中间切开——
  // 上一句收到"新句起点 - 0.1s"，新句接住上一句原来的结尾
  const prev = pos > 0 ? subs[pos - 1] : null;
  if (prev) {
    const prevOldEnd = Math.round((Number(prev.end) || 0) * 100) / 100;
    if (prevOldEnd - start >= 0.1) {
      prev.end = Math.round((start - 0.1) * 100) / 100;
      if (prev.end <= Number(prev.start)) {
        prev.end = Math.round((Number(prev.start) + 0.01) * 100) / 100;
      }
      end = prevOldEnd;
    }
  }

  subs.splice(pos, 0, { index: pos + 1, start: start, end: end, text: "", transText: "" });
  renumberSubs();
  renderSubs();
  updateStatus();
  scheduleSave();

  const row = document.querySelector('.sub-row[data-i="' + pos + '"]');
  if (row) {
    row.scrollIntoView({ block: "nearest" });
    const el = row.querySelector(".txt.src");
    if (el) {
      el.focus();
      const rng = document.createRange();
      rng.selectNodeContents(el);
      rng.collapse(false);
      const sel = window.getSelection();
      sel.removeAllRanges();
      sel.addRange(rng);
    }
  }
  showToast("已在 " + fmtTime(start) + " 新增一条字幕");
});

/* ---------------- 翻译弹窗 ---------------- */

let trTimer = null;

function stopTrPoll() {
  if (trTimer) {
    clearInterval(trTimer);
    trTimer = null;
  }
}

/* 翻译弹窗：只有连上本地模型服务、且当前没在提交/翻译时，「开始翻译」才可点 */
let trConnected = false;

function updateTrStartBtn() {
  const btn = $("#btnTrStart");
  if (!btn) return;
  if (state.trRunning) {
    // 翻译进行中：同一个按钮变成红色「停止翻译」
    btn.disabled = false;
    btn.textContent = "停止翻译";
    btn.classList.remove("primary");
    btn.classList.add("danger");
  } else {
    btn.textContent = "开始翻译";
    btn.classList.remove("danger");
    btn.classList.add("primary");
    btn.disabled = !trConnected || !!state.trBusy;
  }
}

async function openTranslate(taskId, opts) {
  opts = opts || {};
  state.trTaskId = taskId || null;
  state.trFile = opts.filePath || "";
  $("#trMask").classList.remove("hidden");
  state.trFromFile = !!state.trFile;
  $("#trTaskName").textContent = state.trFile
    ? ("文件：" + state.trFile)
    : ((state.task && state.task.id === taskId) ? state.task.name : "");
  if (state.trTaskId && !$("#trTaskName").textContent) {
    api("/api/tasks/" + state.trTaskId).then((t) => {
      if (state.trTaskId === taskId && t && t.name) {
        $("#trTaskName").textContent = t.name;
      }
    }).catch(() => {});
  }
  $("#trStatus").textContent = "";
  $("#trBar").style.width = "0%";
  $("#trBarWrap").classList.add("hidden");
  state.trBusy = false;
  state.trRunning = false;
  trConnected = false;
  updateTrStartBtn();
  await loadTrModelList();
  // 若任务正在翻译，直接进入轮询
  if (state.trTaskId) {
    pollTranslate(true);
  }
}

async function loadTrModelList(manual) {
  const sel = $("#selTrModel");
  const prev = sel.value;
  const btn = $("#btnTrReload");
  if (btn) { btn.disabled = true; btn.textContent = "连接中…"; }
  $("#trHint").textContent = "正在连接本地大模型服务…";
  trConnected = false;
  updateTrStartBtn();

  let info = { ok: false, models: [], error: "" };
  try {
    // 加时间戳绕开任何可能的 HTTP 缓存：新拉的模型要能立刻看到
    info = await api("/api/llm/models?t=" + Date.now());
  } catch (e) {
    info = { ok: false, models: [], error: e.message };
  }

  sel.innerHTML = "";
  state.trModels = info.models || [];

  if (!info.ok) {
    const o = document.createElement("option");
    o.value = "";
    o.textContent = "（未连接）";
    sel.appendChild(o);
    $("#trHint").innerHTML =
      '<span style="color:#f56c6c">连不上本地大模型服务（' +
      escapeHtml(info.base || "Ollama") + "）：" + escapeHtml(info.error || "") +
      "</span><br>先启动 Ollama（托盘图标，或命令行 <code>ollama serve</code>），再点上面的「刷新」重试。";
  } else if (!info.models.length) {
    const o = document.createElement("option");
    o.value = "";
    o.textContent = "（没有模型）";
    sel.appendChild(o);
    $("#trHint").innerHTML = "本地服务里还没有模型，先执行 <code>ollama pull gemma3:4b</code>，再点「刷新」。";
  } else {
    info.models.forEach((m) => {
      const o = document.createElement("option");
      o.value = m.name;
      o.textContent = m.name + (m.thinking ? "（思考模型·较慢）" : "") +
        (m.params ? "  (" + m.params + ")" : "");
      sel.appendChild(o);
    });
    const def = (state.config && state.config.translateModel) || "";
    if (prev && info.models.some((m) => m.name === prev)) sel.value = prev;
    else if (def && info.models.some((m) => m.name === def)) sel.value = def;
    trConnected = true;
    updateTrStartBtn();
    updateTrModelHint();
    const n = info.models.length;
    if (btn) btn.title = "共 " + n + " 个模型，最后更新 "
      + new Date().toLocaleTimeString();
    // 手动刷新时给个明确反馈，避免"列表没变化"的错觉
    if (manual) {
      const hint = $("#trHint");
      hint.textContent = "模型列表已更新：共 " + n + " 个";
      setTimeout(() => updateTrModelHint(), 1800);
    }
  }

  if (btn) { btn.disabled = false; btn.textContent = "刷新"; }
  updateTrStartBtn();
  return info;
}

function updateTrModelHint() {
  const hint = $("#trHint");
  if (!hint) return;
  const name = $("#selTrModel").value;
  const m = (state.trModels || []).find((x) => x.name === name);
  if (m && m.thinking) {
    // 推荐的替代模型从当前列表里动态取（不思考的那些）
    const plain = (state.trModels || []).filter((x) => x && !x.thinking && x.name)
      .map((x) => x.name);
    const rec = plain.length ? plain.slice(0, 3).join("、") : "列表里不思考的模型";
    hint.innerHTML = '<span style="color:#e6a23c">此模型会进行思考后再提交结果，精准度更高但容易解析失败，'
      + "建议更换为" + escapeHtml(rec) + "</span>";
  } else {
    hint.textContent = "条数多可能增加耗时，可关闭弹窗";
  }
}

async function pollTranslate(once) {
  const id = state.trTaskId;
  if (!id) return;
  let t;
  try {
    t = await api("/api/tasks/" + id);
  } catch (e) {
    return;
  }
  const st = t.trStatus || "idle";
  const pct = Math.round(t.trProgress || 0);
  if (st === "running") {
    $("#trBarWrap").classList.remove("hidden");
    $("#trBar").style.width = pct + "%";
    $("#trStatus").textContent = t.trMessage || "翻译中…";
    state.trRunning = true;
    updateTrStartBtn();
    if (!trTimer) trTimer = setInterval(() => pollTranslate(false), 900);
    return;
  }
  stopTrPoll();
  state.trRunning = false;
  state.trBusy = false;
  updateTrStartBtn();
  if (st === "complete") {
    $("#trBarWrap").classList.remove("hidden");
    $("#trBar").style.width = "100%";
    $("#trStatus").textContent = t.trMessage || "翻译完成";
    await reloadSubsIfOpen(id);
    if (state.viewLang === "src" && (t.translated || 0) > 0) {
      setSelectLang("both");
      applyViewLang("both");
      saveViewLang("both");
    }
  } else if (st === "fail") {
    const msg = t.trMessage || "";
    // 老数据：以前"字幕全部锁定"记成了失败，这里按已完成显示
    $("#trStatus").textContent = (msg.indexOf("全部锁定") >= 0 ? "已完成：" : "失败：") + msg;
  } else {
    $("#trBarWrap").classList.add("hidden");
    $("#trBar").style.width = "0%";
  }
}

/* 后台监听翻译：不管弹窗是开着还是被关掉，
   翻译一结束就把编辑器里的字幕重新拉一遍，避免"新译文不覆盖旧译文"的错觉。 */
let trWatch = null;

function stopTrWatch() {
  if (trWatch) { clearTimeout(trWatch); trWatch = null; }
}

function watchTranslate(id, quiet) {
  if (!id) return;
  stopTrWatch();
  const tick = async () => {
    let t;
    try {
      t = await api("/api/tasks/" + id);
    } catch (e) {
      trWatch = setTimeout(tick, 3000);
      return;
    }
    const st = t.trStatus || "idle";
    if (st === "running") {
      trWatch = setTimeout(tick, 1800);
      return;
    }
    trWatch = null;
    await reloadSubsIfOpen(id);
    if (!quiet) {
      if (st === "complete") showToast("翻译完成：" + (t.trMessage || ""));
    }
  };
  trWatch = setTimeout(tick, 1200);
}

async function reloadSubsIfOpen(id) {
  if (state.taskId !== id) return;
  try {
    const data = await api("/api/tasks/" + id + "/subs");
    pushUndo("翻译结果");
    state.subs = data.subs || [];
    state.task = data.task;
    renderSubs();
    updateStatus();
  } catch (e) { /* ignore */ }
}

$("#selTrModel").addEventListener("change", updateTrModelHint);

$("#toastUndo").addEventListener("click", () => {
  const fn = toastUndo;
  hideToast();
  if (fn) fn();
});

$("#btnTrReload").addEventListener("click", () => { loadTrModelList(true); });

$("#btnTrStart").addEventListener("click", async () => {
  if (state.trRunning && state.trTaskId) {
    // 正在翻译：这个按钮此刻是「停止翻译」
    const id = state.trTaskId;
    const name = ($("#trTaskName").textContent || "").replace(/^文件：/, "");
    const ok = await confirmDialog(
      "确定停止「" + name + "」的处理？已经处理出来的部分会保留。",
      { title: "停止任务", okText: "停止" });
    if (!ok) return;                 // 取消：回到翻译弹窗
    const stopBtn = $("#btnTrStart");
    stopBtn.disabled = true;
    try {
      await api("/api/tasks/" + id + "/translate/cancel", { method: "POST", body: "{}" });
      stopTrPoll();
      state.trRunning = false;
      state.trBusy = false;
      $("#trStatus").textContent = "已停止";
      loadTaskList().catch(() => {});
      $("#trMask").classList.add("hidden");     // 停止后关闭翻译弹窗
    } catch (e) {
      appAlert("停止失败：" + e.message, "停止失败");
    } finally {
      updateTrStartBtn();
    }
    return;
  }
  const model = $("#selTrModel").value;
  const target = $("#selTrLang").value;
  if (!trConnected) return;                 // 没连上模型服务时不让点
  state.trBusy = true;
  updateTrStartBtn();
  $("#trStatus").textContent = "正在启动…";
  try {
    let id = state.trTaskId;
    if (!id) {
      if (!state.trFile) {
        $("#trStatus").textContent = "没有可翻译的内容";
        state.trBusy = false;
        updateTrStartBtn();
        return;
      }
      const imp = await api("/api/import", {
        method: "POST",
        body: JSON.stringify({ path: state.trFile }),
      });
      id = imp.id;
      state.trTaskId = id;
      state.trFile = "";
    }
    if (state.taskId === id) await flushSave();   // 编辑过的原文先落地再翻译
    await api("/api/tasks/" + id + "/translate", {
      method: "POST",
      body: JSON.stringify({ model, target }),
    });
    $("#trStatus").textContent = "已提交，开始翻译…";
    watchTranslate(id);            // 弹窗关掉也照样盯着，翻完自动刷新字幕
    if (state.trFromFile) {
      // 从首页选文件进来的：任务已进列表，直接回列表看进度
      stopTrPoll();
      $("#trMask").classList.add("hidden");
      state.trFromFile = false;
      state.trTaskId = null;
      history.replaceState(null, "", "#/list");
      showPage("list");
      await loadTaskList();
    } else {
      pollTranslate(false);
      loadTaskList().catch(() => {});     // 字幕列表立刻显示"译 xx%"和停止按钮
    }
  } catch (e) {
    $("#trStatus").textContent = "启动失败：" + e.message;
    state.trBusy = false;
    updateTrStartBtn();
  }
});

$("#btnTrCancel").addEventListener("click", () => {
  stopTrPoll();
  $("#trMask").classList.add("hidden");
});

$("#btnCloseTr").addEventListener("click", () => {
  stopTrPoll();
  $("#trMask").classList.add("hidden");
});

/* ---------------- 设置 ---------------- */

async function loadConfig() {
  const data = await api("/api/config");
  state.config = data.config;
  setSeg("segVad", data.config.vadMode || "auto");
  state.models = data.models || [];
  state.modelScan = data.modelScan || [];
  state.ffmpegOk = !!data.ffmpegOk;
  applyVolume(typeof data.config.volume === "number" ? data.config.volume : 1);
  applyDarkMode(!!data.config.darkMode);
  // 字幕大小 / 导出格式也用配置里的（退出再开还在）
  {
    const subSel = $("#selSubShow");
    const sc = data.config.subScale;
    if (subSel && sc && Array.prototype.some.call(subSel.options, (o) => o.value === sc)) {
      subSel.value = sc;
      applySubScale();
    }
    const fmtSel = $("#selExportFmt");
    const fm = data.config.exportFmt;
    if (fmtSel && fm && Array.prototype.some.call(fmtSel.options, (o) => o.value === fm)) {
      fmtSel.value = fm;
      syncExportControls();
    }
  }

  const sel = $("#selModel");
  const prev = sel.value;
  sel.innerHTML = "";
  if (state.models.length === 0) {
    const opt = document.createElement("option");
    opt.value = "";
    const dirs = (data.config && data.config.modelDirs) || [];
    opt.textContent = dirs.length
      ? "没有找到模型（可在设置里下载模型）"
      : "没有找到模型（去设置里指定目录）";
    sel.appendChild(opt);
  } else {
    state.models.forEach((m) => {
      const opt = document.createElement("option");
      opt.value = m.path;
      opt.textContent = `${m.name}  (${(m.size / 1073741824).toFixed(2)} GB)`;
      sel.appendChild(opt);
    });
    if (prev && state.models.some((m) => m.path === prev)) sel.value = prev;
  }

  const dirs = (data.config && data.config.modelDirs) || [];
  let modelInfo;
  if (state.models.length > 0) {
    modelInfo = `模型 ${state.models.length} 个`;
  } else if (dirs.length === 0) {
    modelInfo = "未设置模型目录";
  } else {
    const missing = (state.modelScan || [])
      .filter((s) => !s.exists && !s.default).map((s) => s.dir);
    modelInfo = missing.length
      ? `模型目录不存在：${missing.join("；")}`
      : "已设置模型目录，但未找到含 model.bin 的模型";
  }
  $("#engineInfo").textContent = (data.ffmpegOk
    ? "ffmpeg 就绪"
    : "未找到 ffmpeg，请在设置里下载安装或指定路径") + " · " + modelInfo;
}

function modelScanError() {
  const dirs = (state.config && state.config.modelDirs) || [];
  const scan = (state.modelScan || []).filter((s) => !s.default);
  const anyExists = dirs.length > 0 && scan.some((s) => s.exists);
  return {
    text: "设置已保存，但未在指定目录查询到模型。",
    sub: anyExists ? "错误原因：目录无对应模型" : "错误原因：目录不存在",
  };
}

// 首页"模型"旁边的刷新：重新扫描设置里的模型目录
$("#btnModelReload").addEventListener("click", async () => {
  const btn = $("#btnModelReload");
  btn.disabled = true;
  const old = btn.textContent;
  btn.textContent = "扫描中…";
  try {
    await loadConfig();
    const n = (state.models || []).length;
    if (n) {
      showToast("模型列表已刷新：共 " + n + " 个");
    } else {
      const err = modelScanError();
      appAlert(err.text, "未找到模型", err.sub);
    }
  } catch (e) {
    appAlert("刷新失败：" + e.message, "刷新模型");
  } finally {
    btn.disabled = false;
    btn.textContent = old || "刷新";
  }
});

$("#btnSettings").addEventListener("click", () => {
  const c = state.config || {};
  $("#inpModelDirs").value = (c.modelDirs || []).join("\n");
  $("#inpFfmpeg").value = c.ffmpeg || "";
  setSeg("segDevice", c.device || "auto");
  setSeg("segCompute", c.computeType || "auto");
  $("#chkNotify").checked = c.notify !== false;
  setSeg("segDark", c.darkMode ? "on" : "off");
  applyDarkMode(!!c.darkMode);
  $("#inpOllama").value = c.ollamaBase || "http://127.0.0.1:11434";
  loadTrModelsForSettings(c.translateModel || "");
  $("#settingsMask").classList.remove("hidden");
  refreshCudaState();
  refreshFfmpegState();
  refreshModelState();
});

async function refreshCudaState() {
  const el = $("#cudaStateText");
  if (!el) return;
  const btn = $("#btnCudaCheck");
  const t0 = Date.now();
  el.classList.add("cuda-checking");
  el.textContent = "检测中…";
  if (btn) {
    btn.disabled = true;
    btn.dataset.label = btn.dataset.label || btn.textContent;
    btn.textContent = "检测中…";
  }
  // 失败重试一次，避免刚启动时偶发的请求失败把状态钉在"未知"
  let st = await cudaStatus();
  if (!st) {
    await new Promise((r) => setTimeout(r, 400));
    st = await cudaStatus();
  }
  // 本地检测通常只要几十毫秒，太快会一闪而过看不见，至少停留 600ms
  const rest = 600 - (Date.now() - t0);
  if (rest > 0) await new Promise((r) => setTimeout(r, rest));
  if (btn) {
    btn.disabled = false;
    btn.textContent = btn.dataset.label || "重新检测";
  }
  el.classList.remove("cuda-checking");
  if (!st) { el.textContent = "状态未知（无法连接本地服务）"; return; }
  if (st.error && !st.ok) { el.textContent = "状态未知（" + st.error + "）"; return; }
  if (st.ok) { el.textContent = "已就绪"; return; }
  if (!st.hasGpu) { el.textContent = "未检测到 NVIDIA 显卡，使用 CPU"; return; }
  el.textContent = "未安装（推荐安装CUDA运行库）";
}

$("#btnCudaCheck").addEventListener("click", refreshCudaState);

async function refreshFfmpegState() {
  const el = $("#ffmpegStateText");
  if (!el) return;
  const btn = $("#btnFfmpegCheck");
  const t0 = Date.now();
  el.textContent = "检测中…";
  if (btn) {
    btn.disabled = true;
    btn.dataset.label = btn.dataset.label || btn.textContent;
    btn.textContent = "检测中…";
  }
  let st = await ffStatus();
  if (!st) {
    await new Promise((r) => setTimeout(r, 400));
    st = await ffStatus();
  }
  const rest = 600 - (Date.now() - t0);
  if (rest > 0) await new Promise((r) => setTimeout(r, rest));
  if (btn) {
    btn.disabled = false;
    btn.textContent = btn.dataset.label || "重新检测";
  }
  if (!st) { el.textContent = "状态未知（无法连接本地服务）"; return; }
  if (st.ok) { el.textContent = "已就绪"; return; }
  el.textContent = "未安装（推荐下载安装）";
}

$("#btnFfmpegCheck").addEventListener("click", refreshFfmpegState);
$("#btnFfmpegInstall").addEventListener("click", async () => {
  const st = await ffStatus();
  if (st && st.ok) { refreshFfmpegState(); return; }
  $("#settingsMask").classList.add("hidden");
  if (!st || !(st.state === "downloading" || st.state === "extracting")) {
    try {
      await api("/api/ffmpeg/install", { method: "POST", body: "{}" });
    } catch (e) {
      ffShow("下载/安装失败了，可能是网络问题。",
        { goText: "重试", laterText: "取消", msg: e.message });
      return;
    }
  }
  $("#ffmpegMask").classList.remove("hidden");
  ffWatchProgress();
});
$("#btnNotifyTest").addEventListener("click", async () => {
  try {
    const r = await api("/api/notify/test", { method: "POST", body: "{}" });
    if (!r || !r.ok) appAlert("通知没有弹出来：可能被系统通知设置或勿扰模式挡住了。", "通知测试");
  } catch (e) {
    appAlert("通知测试失败：" + e.message, "通知测试");
  }
});

$("#btnCudaInstall").addEventListener("click", async () => {
  const st = await cudaStatus();
  if (st && st.ok) {
    appAlert("CUDA 运行库已经就绪，不需要再安装。", "CUDA 安装");
    return;
  }
  $("#settingsMask").classList.add("hidden");
  if (st && st.state === "downloading") {
    $("#cudaMask").classList.remove("hidden");
    cudaWatchProgress();
    return;
  }
  try {
    await api("/api/cuda/install", { method: "POST", body: "{}" });
  } catch (e) {
    appAlert("启动下载失败：" + e.message, "CUDA 安装");
    return;
  }
  $("#cudaMask").classList.remove("hidden");
  cudaWatchProgress();
});

async function loadTrModelsForSettings(selected) {
  const sel = $("#selTrDefault");
  sel.innerHTML = "";
  const first = document.createElement("option");
  first.value = "";
  first.textContent = "（默认列表首个）";
  sel.appendChild(first);
  try {
    const info = await api("/api/llm/models?t=" + Date.now());
    if (info.ok) {
      info.models.forEach((m) => {
        const o = document.createElement("option");
        o.value = m.name;
        o.textContent = m.name + (m.params ? "  (" + m.params + ")" : "");
        sel.appendChild(o);
      });
    }
  } catch (e) { /* ignore */ }
  if (selected && Array.prototype.some.call(sel.options, (o) => o.value === selected)) {
    sel.value = selected;
  }
}

$("#btnCloseSettings").addEventListener("click", () => $("#settingsMask").classList.add("hidden"));

function setSeg(id, value) {
  $$("#" + id + " button").forEach((b) => b.classList.toggle("on", b.dataset.v === value));
}

function getSeg(id) {
  const on = $("#" + id + " button.on");
  return on ? on.dataset.v : "auto";
}

$$(".seg button").forEach((b) => {
  b.addEventListener("click", () => {
    b.parentElement.querySelectorAll("button").forEach((x) => x.classList.remove("on"));
    b.classList.add("on");
  });
});

$("#btnPickModelDir").addEventListener("click", async () => {
  const res = await api("/api/pick", { method: "POST", body: JSON.stringify({ kind: "dir" }) });
  if (res && res.path) {
    const cur = $("#inpModelDirs").value.trim();
    $("#inpModelDirs").value = cur ? cur + "\n" + res.path : res.path;
  }
});

$("#btnSaveSettings").addEventListener("click", async () => {
  const dirs = $("#inpModelDirs").value.split(/\r?\n/).map((s) => s.trim()).filter(Boolean);
  try {
    await api("/api/config", {
      method: "POST",
      body: JSON.stringify({
        modelDirs: dirs,
        ffmpeg: $("#inpFfmpeg").value.trim(),
        device: getSeg("segDevice"),
        computeType: getSeg("segCompute"),
        notify: $("#chkNotify").checked,
        darkMode: getSeg("segDark") === "on",
        ollamaBase: $("#inpOllama").value.trim() || "http://127.0.0.1:11434",
        translateModel: $("#selTrDefault").value || "",
      }),
    });
    $("#settingsMask").classList.add("hidden");
    await loadConfig();
    if ((state.models || []).length === 0) {
      const err = modelScanError();
      appAlert(err.text, "未找到模型", err.sub);
    }
  } catch (e) {
    appAlert("保存失败：" + e.message, "保存失败");
  }
});

/* ---------------- 启动 ---------------- */

loadConfig().catch((e) => {
  $("#engineInfo").textContent = "加载配置失败：" + e.message;
});

/* ---------------- 桌面窗口（无边框）控制 ---------------- */

function winAction(action, extra) {
  const body = Object.assign({ action: action }, extra || {});
  return api("/api/win", { method: "POST", body: JSON.stringify(body) })
    .catch(() => null);
}

function winSetRect(x, y, w, h) {
  const body = { action: "set" };
  if (x !== undefined && x !== null) body.x = Math.round(x);
  if (y !== undefined && y !== null) body.y = Math.round(y);
  if (w !== undefined && w !== null) body.w = Math.round(w);
  if (h !== undefined && h !== null) body.h = Math.round(h);
  return api("/api/win", { method: "POST", body: JSON.stringify(body) }).catch(() => null);
}

/* 拖动和缩放交给 Windows 自己处理。
   WebView2 的渲染子窗口铺满整个客户区，WM_NCHITTEST 到不了顶层窗口，
   所以命中测试那条路走不通；改成在标题栏按下时把"按住标题栏"告诉后端，
   由系统跑自己的窗口移动循环（贴边吸附、移动动画、最大化后拖动自动还原
   都是原生的）。下面仍然上报一次区域，给边框缩放/命中测试留个兜底。 */

function reportDragZones() {
  const rects = [];
  document.querySelectorAll(".win-drag").forEach((el) => {
    const r = el.getBoundingClientRect();
    if (r.width > 4 && r.height > 4) {
      rects.push([Math.round(r.left), Math.round(r.top),
        Math.round(r.width), Math.round(r.height)]);
    }
  });
  api("/api/win", {
    method: "POST",
    body: JSON.stringify({
      action: "dragzone", rects,
      vw: innerWidth, vh: innerHeight, dpr: devicePixelRatio,
    }),
  }).then((res) => {
    // 顺手同步真实的"最大化"状态（拖动最大化窗口还原后这里会变）
    if (res && typeof res.zoomed === "boolean") zoomedState = res.zoomed;
  }).catch(() => {});
}

let zoomedState = false;

function initDesktopWindow() {
  document.body.classList.add("desktop");

  const btnMin = $("#winMin");
  const btnMax = $("#winMax");
  const btnClose = $("#winClose");
  if (btnMin) btnMin.addEventListener("click", () => winAction("min"));
  const toggleMax = () => {
    const to = zoomedState ? "restore" : "max";
    // 以后端返回的真实状态为准（动画中前端不好自己推断）
    winAction("max", { to }).then((res) => {
      if (res && typeof res.ok === "boolean") zoomedState = res.ok;
    });
  };
  if (btnMax) btnMax.addEventListener("click", toggleMax);
  if (btnClose) btnClose.addEventListener("click", () => winAction("close"));

  // 起始状态（上次可能是最大化）
  api("/api/win", { method: "POST", body: JSON.stringify({ action: "hookinfo" }) })
    .then((res) => {
      if (res && typeof res.zoomed === "boolean") zoomedState = res.zoomed;
    }).catch(() => {});

  // 标题栏拖动 / 双击最大化
  // 每次点击按当前布局判断，避免依赖缓存的矩形（窗口尺寸变化后容易失效）
  const inTopbar = (e) => {
    const bar = document.querySelector(".topbar");
    if (!bar) return false;
    const r = bar.getBoundingClientRect();
    return e.clientY >= r.top && e.clientY <= r.bottom;
  };
  const noDrag = (t) => !!(t && t.closest &&
    t.closest("button, a, input, select, textarea, .win-controls, .topbar-right, .nav"));

  // 边框缩放：客户区被 WebView2 铺满，系统拿不到命中测试，
  // 所以由前端判断"鼠标在哪个边"，再交给系统的缩放循环。
  const EDGE = 6;
  const hitEdge = (e) => {
    const w = innerWidth, h = innerHeight;
    const left = e.clientX <= EDGE;
    const right = e.clientX >= w - EDGE;
    const top = e.clientY <= EDGE;
    const bottom = e.clientY >= h - EDGE;
    if (top && left) return 13;
    if (top && right) return 14;
    if (bottom && left) return 16;
    if (bottom && right) return 17;
    if (left) return 10;
    if (right) return 11;
    if (top) return 12;
    if (bottom) return 15;
    return 0;
  };
  const EDGE_CURSOR = {
    10: "ew-resize", 11: "ew-resize", 12: "ns-resize", 15: "ns-resize",
    13: "nwse-resize", 17: "nwse-resize", 14: "nesw-resize", 16: "nesw-resize",
  };
  let lastHt = 0;
  document.addEventListener("mousemove", (e) => {
    const ht = hitEdge(e);
    if (ht === lastHt) return;
    lastHt = ht;
    document.documentElement.style.cursor = EDGE_CURSOR[ht] || "";
  }, true);

  // 四边/四角的透明热区：光标由 CSS 负责，按下就交给系统缩放
  document.querySelectorAll(".win-edge").forEach((el) => {
    el.addEventListener("mousedown", (e) => {
      if (e.button !== 0) return;
      e.preventDefault();
      e.stopPropagation();
      winAction("resize", { ht: Number(el.dataset.ht) || 0 });
    });
  });

  let lastDownAt = 0;
  let dragPending = null;
  document.addEventListener("mousedown", (e) => {
    if (e.button !== 0) return;
    const ht = hitEdge(e);
    if (ht) {
      winAction("resize", { ht });
      return;
    }
    if (noDrag(e.target) || !inTopbar(e)) return;
    const now = Date.now();
    if (now - lastDownAt < 400) {
      // 双击标题栏 = 最大化/还原
      lastDownAt = 0;
      dragPending = null;
      toggleMax();
      return;
    }
    lastDownAt = now;
    // 按下先不拖：等鼠标真的移动几像素再进系统的移动循环。
    // 这样单击不会误拖，双击也能稳定被我们自己接管
    // （否则第二次点击会被系统当成"标题栏双击"抢走）。
    dragPending = { x: e.screenX, y: e.screenY };
  });

  document.addEventListener("mousemove", (e) => {
    if (!dragPending) return;
    if (Math.abs(e.screenX - dragPending.x) + Math.abs(e.screenY - dragPending.y) <= 3) return;
    dragPending = null;
    winAction("drag");
  });

  document.addEventListener("mouseup", () => { dragPending = null; });

  // 把标题栏（可拖动区域）位置同步给后端，供系统命中测试
  reportDragZones();
  setTimeout(reportDragZones, 300);
  window.addEventListener("resize", reportDragZones);
}

if (new URLSearchParams(location.search).get("desktop") === "1") {
  initDesktopWindow();
}

// 有显卡但缺 CUDA 运行库时，问一下要不要现在装
if (new URLSearchParams(location.search).get("desktop") === "1") {
  setTimeout(async () => {
    try {
      const cudaShown = await maybePromptCuda();
      if (!cudaShown) {
        const ffShown = await maybePromptFfmpeg();
        if (!ffShown) await maybePromptModels();
      }
    } catch (e) { /* ignore */ }
  }, 1500);
}

const hashTask = (location.hash || "").match(/^#\/task\/([\w-]+)/);
if (hashTask) {
  openEditor(hashTask[1]).catch(() => showPage("home"));
} else if ((location.hash || "").startsWith("#/list")) {
  showPage("list");
  loadTaskList().catch(() => {});
} else if ((location.hash || "").startsWith("#/new")) {
  showPage("home");
  openPanel(true);
} else {
  showPage("home");
  loadTaskList().catch(() => {});
}

/* 浏览器前进/后退离开编辑页时，同样要停掉播放 */
window.addEventListener("hashchange", () => {
  const h = location.hash || "";
  if (h.startsWith("#/task/")) return;
  if (state.taskId) {
    stopTaskPoll();
    saveSubs();
    state.taskId = null;
  }
  if (h.startsWith("#/list")) {
    showPage("list");
    loadTaskList().catch(() => {});
  } else if (h.startsWith("#/new")) {
    showPage("home");
    openPanel(true);
  } else {
    showPage("home");
  }
});
