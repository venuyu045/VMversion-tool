"""
内嵌 Web 前端（单文件 HTML/CSS/JS，无需任何外部资源，离线可用）。
"""

from __future__ import annotations


def render_index(token: str) -> str:
    return INDEX_HTML.replace("__MCPACKUP_TOKEN__", token)


INDEX_HTML = r"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>mcpackup · Minecraft 整合包更新器</title>
<style>
:root {
  --bg: #111318;
  --bg2: #171a21;
  --bg3: #1f242e;
  --border: #2a313d;
  --text: #e6e9ef;
  --muted: #8b93a3;
  --accent: #4f8cff;
  --accent2: #6ee7b7;
  --danger: #f87171;
  --warn: #fbbf24;
  --radius: 12px;
}
* { box-sizing: border-box; }
body {
  margin: 0; background: var(--bg); color: var(--text);
  font-family: "Microsoft YaHei", "PingFang SC", system-ui, -apple-system, sans-serif;
  font-size: 14px;
}
header {
  display: flex; align-items: center; justify-content: space-between;
  padding: 16px 24px; border-bottom: 1px solid var(--border);
  background: linear-gradient(180deg, #181c24, #111318);
  position: sticky; top: 0; z-index: 20;
}
header h1 { font-size: 18px; margin: 0; letter-spacing: .5px; }
header h1 span { color: var(--accent); }
header .sub { color: var(--muted); font-size: 12px; margin-left: 10px; }
.layout { display: flex; min-height: calc(100vh - 61px); }
nav {
  width: 190px; padding: 16px 10px; border-right: 1px solid var(--border);
  background: var(--bg2); flex-shrink: 0;
}
nav button {
  display: block; width: 100%; text-align: left; margin-bottom: 4px;
  background: transparent; border: 0; color: var(--muted);
  padding: 10px 14px; border-radius: 8px; cursor: pointer; font-size: 14px;
}
nav button:hover { background: var(--bg3); color: var(--text); }
nav button.active { background: rgba(79,140,255,.15); color: var(--accent); font-weight: 600; }
main { flex: 1; padding: 24px 28px; max-width: 1200px; }
h2 { font-size: 17px; margin: 0 0 16px; }
h3 { font-size: 15px; margin: 20px 0 10px; color: var(--text); }
.muted { color: var(--muted); }
.small { font-size: 12px; }
.card {
  background: var(--bg2); border: 1px solid var(--border); border-radius: var(--radius);
  padding: 16px; margin-bottom: 14px;
}
.grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(260px, 1fr)); gap: 12px; }
.instance-card { cursor: pointer; transition: border-color .15s, transform .15s; }
.instance-card:hover { border-color: var(--accent); transform: translateY(-1px); }
.instance-card .name { font-size: 15px; font-weight: 600; margin-bottom: 6px; }
.badge {
  display: inline-block; padding: 2px 8px; border-radius: 999px; font-size: 11px;
  background: var(--bg3); color: var(--muted); margin-right: 6px;
}
.badge.ok { background: rgba(110,231,183,.12); color: var(--accent2); }
.badge.warn { background: rgba(251,191,36,.12); color: var(--warn); }
.badge.bad { background: rgba(248,113,113,.12); color: var(--danger); }
button.primary, button.ghost, button.danger {
  border-radius: 8px; padding: 9px 16px; font-size: 13px; cursor: pointer; border: 1px solid transparent;
}
button.primary { background: var(--accent); color: #fff; }
button.primary:hover { background: #3d7bf0; }
button.ghost { background: transparent; border-color: var(--border); color: var(--text); }
button.ghost:hover { border-color: var(--accent); color: var(--accent); }
button.danger { background: rgba(248,113,113,.15); color: var(--danger); border-color: rgba(248,113,113,.3); }
button:disabled { opacity: .45; cursor: not-allowed; }
.row { display: flex; gap: 10px; align-items: center; flex-wrap: wrap; }
.field { margin-bottom: 12px; }
.field label { display: block; margin-bottom: 5px; color: var(--muted); font-size: 12px; }
input, select, textarea {
  width: 100%; background: var(--bg); color: var(--text); border: 1px solid var(--border);
  border-radius: 8px; padding: 9px 11px; font-size: 13px; outline: none;
}
input:focus, select:focus, textarea:focus { border-color: var(--accent); }
input[type=checkbox] { width: auto; }
table { width: 100%; border-collapse: collapse; }
th, td { text-align: left; padding: 8px 10px; border-bottom: 1px solid var(--border); font-size: 13px; vertical-align: top; }
th { color: var(--muted); font-weight: 500; }
tr:hover td { background: rgba(255,255,255,.02); }
.tag { font-weight: 600; }
.tag.update { color: var(--accent); }
.tag.add { color: var(--accent2); }
.tag.remove { color: var(--danger); }
.tag.keep { color: var(--muted); }
.tag.merge { color: var(--warn); }
.progress { height: 8px; background: var(--bg3); border-radius: 999px; overflow: hidden; margin: 10px 0; }
.progress > div { height: 100%; width: 0; background: linear-gradient(90deg, var(--accent), var(--accent2)); transition: width .2s; }
.toast {
  position: fixed; right: 20px; bottom: 20px; padding: 12px 18px; border-radius: 10px;
  background: #232a36; border: 1px solid var(--border); box-shadow: 0 8px 30px rgba(0,0,0,.4);
  opacity: 0; transform: translateY(10px); transition: all .2s; z-index: 100; max-width: 420px;
}
.toast.show { opacity: 1; transform: translateY(0); }
.toast.error { border-color: rgba(248,113,113,.4); }
.hidden { display: none !important; }
pre.log { background: #0c0e12; border: 1px solid var(--border); border-radius: 8px; padding: 12px; max-height: 300px; overflow: auto; font-size: 12px; white-space: pre-wrap; }
</style>
</head>
<body>
<header>
  <div><h1>mcpackup <span>整合包更新器</span></h1><span class="sub">美西螈启动器专用 · 本地运行</span></div>
  <div class="row"><span class="muted small" id="statusText">就绪</span></div>
</header>
<div class="layout">
  <nav>
    <button data-tab="instances" class="active">📦 实例</button>
    <button data-tab="update">⬆️ 检查更新</button>
    <button data-tab="github">🐙 GitHub Mod</button>
    <button data-tab="backups">🗂️ 备份 / 回滚</button>
    <button data-tab="settings">⚙️ 设置</button>
  </nav>
  <main>
    <!-- 实例 -->
    <section id="tab-instances">
      <h2>我的实例</h2>
      <p class="muted small">自动读取美西螈启动器（Axolotl）的实例列表。如果没找到，可以直接填写游戏目录。</p>
      <div id="instanceList" class="grid"></div>
      <div class="card" style="margin-top:16px">
        <h3>手动添加游戏目录</h3>
        <div class="row">
          <input id="manualPath" placeholder="例如 D:\Games\MyPack\.minecraft" style="flex:1">
          <button class="ghost" onclick="addManualInstance()">添加目录</button>
        </div>
      </div>
    </section>

    <!-- 更新 -->
    <section id="tab-update" class="hidden">
      <h2>检查整合包更新</h2>
      <div class="card" id="updateInstanceInfo"><span class="muted">请先在「实例」中选择一个实例。</span></div>
      <div class="card">
        <h3>更新来源</h3>
        <div class="field">
          <label>来源类型</label>
          <select id="sourceType" onchange="updateSourceFields()">
            <option value="auto">自动（使用实例记录的整合包来源）</option>
            <option value="modrinth">Modrinth 项目</option>
            <option value="curseforge">CurseForge 项目</option>
            <option value="file">本地整合包文件</option>
            <option value="url">下载直链</option>
          </select>
        </div>
        <div class="field" id="fieldProject">
          <label>项目 slug / 数字 ID</label>
          <div class="row">
            <input id="sourceProject" placeholder="例如 fabulously-optimized 或 CurseForge 项目 ID" style="flex:1">
            <button class="ghost" onclick="searchProjects()">搜索整合包</button>
          </div>
          <div id="searchResults" class="small" style="margin-top:8px"></div>
        </div>
        <div class="field hidden" id="fieldFile">
          <label>整合包文件（.mrpack / .zip）</label>
          <div class="row">
            <input id="sourceFile" placeholder="本机文件路径" style="flex:1">
            <input type="file" id="filePicker" style="width:auto" accept=".mrpack,.zip" onchange="uploadFile(this)">
          </div>
        </div>
        <div class="field hidden" id="fieldUrl">
          <label>下载直链</label>
          <input id="sourceUrl" placeholder="https://...">
        </div>
        <div class="row">
          <div class="field" style="flex:1"><label>目标 MC 版本（留空沿用实例）</label><input id="targetMc" placeholder="例如 1.21.4"></div>
          <div class="field" style="flex:1"><label>目标加载器（留空沿用实例）</label><input id="targetLoader" placeholder="fabric / forge / neoforge"></div>
        </div>
        <div class="row" style="margin-top:6px">
          <button class="primary" id="btnPlan" onclick="buildPlan()">生成升级计划</button>
          <label class="muted small"><input type="checkbox" id="optBeta"> 允许 beta</label>
          <label class="muted small"><input type="checkbox" id="optAlpha"> 允许 alpha</label>
          <label class="muted small"><input type="checkbox" id="optUpdateLauncher" checked> 同时切换启动器实例版本（实验性）</label>
        </div>
      </div>
      <div id="planPanel" class="hidden">
        <div class="card">
          <div class="row" style="justify-content:space-between">
            <h3 style="margin:0">升级计划 <span class="muted small" id="planId"></span></h3>
            <div class="row">
              <button class="ghost" onclick="toggleNoop()">显示/隐藏无变化项</button>
              <button class="primary" id="btnApply" onclick="applyPlan()">执行更新</button>
            </div>
          </div>
          <div id="planSummary" class="row" style="margin:12px 0"></div>
          <div id="planWarnings"></div>
          <div style="max-height:420px;overflow:auto;margin-top:8px">
            <table id="planTable"><thead><tr><th>操作</th><th>路径</th><th>说明</th><th>大小</th></tr></thead><tbody></tbody></table>
          </div>
        </div>
        <div class="card">
          <h3>执行进度</h3>
          <div class="progress"><div id="applyProgress"></div></div>
          <div class="muted small" id="applyMessage">尚未执行</div>
          <pre class="log hidden" id="applyLog"></pre>
        </div>
      </div>
    </section>

    <!-- GitHub -->
    <section id="tab-github" class="hidden">
      <h2>GitHub-only Mod</h2>
      <p class="muted small">用于管理只在 GitHub Releases 发布的 mod。需要填写仓库、资产正则与本地文件匹配规则。</p>
      <div class="card">
        <h3>已配置</h3>
        <div id="githubList"><span class="muted">请先选择实例。</span></div>
        <div class="row" style="margin-top:12px">
          <button class="ghost" onclick="checkGithub()">检查更新</button>
          <button class="primary" onclick="updateGithub()">更新全部</button>
          <button class="ghost" onclick="scanGithub()">扫描本地 jar 中的 GitHub 地址</button>
        </div>
        <div id="githubScanResults" class="small" style="margin-top:10px"></div>
      </div>
      <div class="card">
        <h3>添加 GitHub Mod</h3>
        <div class="row">
          <div class="field" style="flex:1"><label>仓库 owner/repo</label><input id="ghRepo" placeholder="例如 owner/my-mod"></div>
          <div class="field" style="flex:1"><label>本地匹配 glob</label><input id="ghMatch" placeholder="mods/my-mod-*.jar"></div>
        </div>
        <div class="row">
          <div class="field" style="flex:1"><label>资产正则</label><input id="ghAssetRegex" value="\.jar$"></div>
          <div class="field" style="flex:1"><label>MC 版本正则（可选）</label><input id="ghMcRegex" placeholder="例如 (?P&lt;mc&gt;1\.[0-9]+(\.[0-9]+)?)"></div>
        </div>
        <label class="muted small"><input type="checkbox" id="ghPrerelease"> 接受预发布版本</label>
        <div style="margin-top:10px"><button class="primary" onclick="addGithub()">添加</button></div>
      </div>
    </section>

    <!-- 备份 -->
    <section id="tab-backups" class="hidden">
      <h2>备份与回滚</h2>
      <div class="card">
        <div class="row" style="justify-content:space-between">
          <h3 style="margin:0">备份列表</h3>
          <div class="row"><button class="ghost" onclick="loadBackups()">刷新</button><button class="primary" onclick="manualBackup()">立即备份</button></div>
        </div>
        <div id="backupList" style="margin-top:12px"><span class="muted">请先选择实例。</span></div>
      </div>
      <div class="card">
        <h3>回滚进度</h3>
        <div class="progress"><div id="rollbackProgress"></div></div>
        <div class="muted small" id="rollbackMessage">尚未执行</div>
      </div>
    </section>

    <!-- 设置 -->
    <section id="tab-settings" class="hidden">
      <h2>设置</h2>
      <div class="card">
        <h3>API 密钥</h3>
        <div class="field"><label>CurseForge API Key（可选，用于 CurseForge 整合包）</label><input id="cfgCurseforge" placeholder="未设置"></div>
        <div class="field"><label>GitHub Token（可选，避免 API 限流）</label><input id="cfgGithub" placeholder="未设置"></div>
        <p class="muted small">CurseForge 免费申请：https://console.curseforge.com/ ；GitHub Token 只需要 public_repo 读权限。</p>
      </div>
      <div class="card">
        <h3>同步选项</h3>
        <div class="field"><label>options.txt 永远保留本地的键（逗号分隔）</label><input id="cfgOptionsKeep" placeholder="例如 key_keyboard, soundCategory_master"></div>
        <div class="field"><label>options.txt 强制使用包内值的键（逗号分隔）</label><input id="cfgOptionsForce" placeholder="例如 renderDistance"></div>
        <div class="field"><label>下载并发数</label><input id="cfgConcurrency" type="number" min="1" max="16"></div>
        <div class="field"><label>保留最近备份数量</label><input id="cfgKeepBackups" type="number" min="1" max="100"></div>
        <button class="primary" onclick="saveSettings()">保存设置</button>
      </div>
      <div class="card">
        <h3>关于</h3>
        <p class="muted small">mcpackup 是一个本地运行的 Minecraft 整合包客户端更新器，兼容 Modrinth `.mrpack` 与 CurseForge 整合包格式。更新前会自动备份，可在「备份 / 回滚」中恢复。</p>
      </div>
    </section>
  </main>
</div>
<div class="toast" id="toast"></div>

<script>
const TOKEN = "__MCPACKUP_TOKEN__";
const state = {
  instances: [],
  currentInstance: null,
  currentPlan: null,
  showNoop: false,
  taskTimer: null,
};

async function api(path, options = {}) {
  const opts = Object.assign({headers: {}}, options);
  opts.headers["X-MCPACKUP-TOKEN"] = TOKEN;
  if (opts.body && typeof opts.body !== "string" && !(opts.body instanceof ArrayBuffer)) {
    opts.headers["Content-Type"] = "application/json";
    opts.body = JSON.stringify(opts.body);
  }
  const resp = await fetch(path, opts);
  if (!resp.ok) {
    let message = resp.statusText;
    try { const data = await resp.json(); message = data.error || message; } catch (e) {}
    throw new Error(message);
  }
  const type = resp.headers.get("Content-Type") || "";
  if (type.includes("application/json")) return resp.json();
  return resp.text();
}

function toast(message, isError = false) {
  const el = document.getElementById("toast");
  el.textContent = message;
  el.className = "toast show" + (isError ? " error" : "");
  setTimeout(() => { el.className = "toast"; }, 4200);
}

function setStatus(text) { document.getElementById("statusText").textContent = text; }

// ---------------- 导航 ----------------
document.querySelectorAll("nav button").forEach((button) => {
  button.addEventListener("click", () => {
    document.querySelectorAll("nav button").forEach((b) => b.classList.remove("active"));
    button.classList.add("active");
    document.querySelectorAll("main > section").forEach((section) => section.classList.add("hidden"));
    document.getElementById("tab-" + button.dataset.tab).classList.remove("hidden");
    if (button.dataset.tab === "backups") loadBackups();
    if (button.dataset.tab === "github") loadGithub();
    if (button.dataset.tab === "settings") loadSettings();
  });
});

// ---------------- 实例 ----------------
async function loadInstances() {
  try {
    const data = await api("/api/instances");
    state.instances = data.instances || [];
    renderInstances();
  } catch (err) { toast("读取实例失败：" + err.message, true); }
}

function renderInstances() {
  const el = document.getElementById("instanceList");
  if (!state.instances.length) {
    el.innerHTML = '<div class="card muted">没有找到 Axolotl 实例。请确认启动器已安装，或手动添加游戏目录。</div>';
    return;
  }
  el.innerHTML = state.instances.map((item) => `
    <div class="card instance-card" onclick="selectInstance(${attrJs(item.id)})">
      <div class="name">${escapeHtml(item.name)}</div>
      <div style="margin-bottom:8px">
        <span class="badge">MC ${escapeHtml(item.mc_version || "?")}</span>
        <span class="badge">${escapeHtml(item.loader || "?")} ${escapeHtml(item.loader_version || "")}</span>
      </div>
      <div class="muted small">${escapeHtml(item.pack_name || "来源未知")} ${escapeHtml(item.pack_version || "")}</div>
      <div class="muted small" style="margin-top:6px;word-break:break-all">${escapeHtml(item.game_dir)}</div>
    </div>`).join("");
}

async function selectInstance(id) {
  const instance = state.instances.find((item) => item.id === id);
  if (!instance) return;
  state.currentInstance = instance;
  document.getElementById("updateInstanceInfo").innerHTML = `
    <div class="row" style="justify-content:space-between">
      <div><strong>${escapeHtml(instance.name)}</strong>
        <span class="badge">MC ${escapeHtml(instance.mc_version || "?")}</span>
        <span class="badge">${escapeHtml(instance.loader || "?")}</span>
        <span class="badge">${escapeHtml(instance.source_type || "未知来源")}</span>
      </div>
      <div class="muted small" style="word-break:break-all">${escapeHtml(instance.game_dir)}</div>
    </div>`;
  document.querySelector('nav button[data-tab="update"]').click();
  document.getElementById("planPanel").classList.add("hidden");
  loadBackups();
  loadGithub();
}

async function addManualInstance() {
  const path = document.getElementById("manualPath").value.trim();
  if (!path) return toast("请填写游戏目录", true);
  try {
    const data = await api("/api/instances/add", {method: "POST", body: {path}});
    toast("已添加：" + data.instance.name);
    await loadInstances();
    selectInstance(data.instance.id);
  } catch (err) { toast("添加失败：" + err.message, true); }
}

// ---------------- 更新 ----------------
function updateSourceFields() {
  const type = document.getElementById("sourceType").value;
  document.getElementById("fieldProject").classList.toggle("hidden", !(type === "modrinth" || type === "curseforge" || type === "auto"));
  document.getElementById("fieldFile").classList.toggle("hidden", type !== "file");
  document.getElementById("fieldUrl").classList.toggle("hidden", type !== "url");
}

async function uploadFile(input) {
  const file = input.files[0];
  if (!file) return;
  try {
    setStatus("正在上传整合包...");
    const buffer = await file.arrayBuffer();
    const result = await api("/api/upload?filename=" + encodeURIComponent(file.name), {method: "POST", body: buffer, headers: {"Content-Type": "application/octet-stream"}});
    document.getElementById("sourceFile").value = result.path;
    toast("已上传：" + file.name);
  } catch (err) { toast("上传失败：" + err.message, true); }
  setStatus("就绪");
}

async function searchProjects() {
  const keyword = document.getElementById("sourceProject").value.trim() || (state.currentInstance ? state.currentInstance.name : "");
  if (!keyword) return toast("请输入搜索关键词", true);
  const type = document.getElementById("sourceType").value;
  const source = type === "curseforge" ? "curseforge" : "modrinth";
  try {
    setStatus("正在搜索...");
    const data = await api("/api/search?query=" + encodeURIComponent(keyword) + "&source=" + source);
    const results = data.results || [];
    const el = document.getElementById("searchResults");
    if (!results.length) { el.innerHTML = '<span class="muted">没有找到结果</span>'; return; }
    el.innerHTML = results.map((item) => `<div style="padding:6px 0;border-bottom:1px solid var(--border)">
      <strong>${escapeHtml(item.name)}</strong>
      <span class="muted">（${escapeHtml(item.id)}，下载 ${item.downloads || 0}）</span>
      <button class="ghost small" style="margin-left:8px;padding:4px 8px" onclick="useSearchResult(${attrJs(item.id)})">使用</button>
    </div>`).join("");
  } catch (err) { toast("搜索失败：" + err.message, true); }
  setStatus("就绪");
}

function useSearchResult(id) {
  document.getElementById("sourceProject").value = id;
  document.getElementById("searchResults").innerHTML = "";
  toast("已填入项目：" + id);
}

async function buildPlan() {
  if (!state.currentInstance) return toast("请先选择实例", true);
  const sourceType = document.getElementById("sourceType").value;
  const source = {type: sourceType};
  if (sourceType === "modrinth" || sourceType === "curseforge") source.project = document.getElementById("sourceProject").value.trim();
  if (sourceType === "file") source.path = document.getElementById("sourceFile").value.trim();
  if (sourceType === "url") source.url = document.getElementById("sourceUrl").value.trim();
  const payload = {
    instance_id: state.currentInstance.id,
    source,
    target_mc: document.getElementById("targetMc").value.trim(),
    target_loader: document.getElementById("targetLoader").value.trim(),
    allow_beta: document.getElementById("optBeta").checked,
    allow_alpha: document.getElementById("optAlpha").checked,
  };
  try {
    document.getElementById("btnPlan").disabled = true;
    setStatus("正在生成计划...");
    const plan = await api("/api/plan", {method: "POST", body: payload});
    state.currentPlan = plan;
    renderPlan(plan);
    document.getElementById("planPanel").classList.remove("hidden");
    setStatus("计划已生成");
  } catch (err) {
    toast("生成计划失败：" + err.message, true);
    setStatus("就绪");
  } finally {
    document.getElementById("btnPlan").disabled = false;
  }
}

const ACTION_LABELS = {update: "更新", add: "新增", remove: "删除", keep_user: "保留(自加)", keep_modified: "保留(已改)", merge: "合并", noop: "无变化"};
const ACTION_CLASS = {update: "update", add: "add", remove: "remove", keep_user: "keep", keep_modified: "keep", merge: "merge", noop: "keep"};

function renderPlan(plan) {
  document.getElementById("planId").textContent = plan.id;
  const summary = plan.summary || {};
  document.getElementById("planSummary").innerHTML = Object.entries(summary).map(([key, value]) =>
    `<span class="badge ${ACTION_CLASS[key] || ""}">${ACTION_LABELS[key] || key}：${value}</span>`).join("");
  const warnings = plan.warnings || [];
  document.getElementById("planWarnings").innerHTML = warnings.length
    ? `<div class="card" style="border-color:rgba(251,191,36,.35);margin:0"><div class="muted small">注意：</div>${warnings.map((w) => `<div style="color:#fbbf24;margin-top:4px">! ${escapeHtml(w)}</div>`).join("")}</div>`
    : "";
  const tbody = document.querySelector("#planTable tbody");
  tbody.innerHTML = plan.items.map((item) => {
    if (item.action === "noop" && !state.showNoop) return "";
    return `<tr><td><span class="tag ${ACTION_CLASS[item.action] || ""}">${ACTION_LABELS[item.action] || item.action}</span></td>
      <td style="word-break:break-all">${escapeHtml(item.path)}</td>
      <td class="muted">${escapeHtml(item.reason || "")}</td>
      <td class="muted">${item.size ? humanSize(item.size) : ""}</td></tr>`;
  }).join("");
}

function toggleNoop() { state.showNoop = !state.showNoop; if (state.currentPlan) renderPlan(state.currentPlan); }

async function applyPlan() {
  if (!state.currentPlan) return;
  if (!confirm("确认执行该计划？将先自动备份，然后修改实例文件。")) return;
  try {
    document.getElementById("btnApply").disabled = true;
    const result = await api("/api/apply", {method: "POST", body: {plan_id: state.currentPlan.id, update_launcher_version: document.getElementById("optUpdateLauncher").checked}});
    pollTask(result.task_id, "apply");
  } catch (err) {
    toast("执行失败：" + err.message, true);
    document.getElementById("btnApply").disabled = false;
  }
}

function pollTask(taskId, kind) {
  if (state.taskTimer) clearInterval(state.taskTimer);
  state.taskTimer = setInterval(async () => {
    try {
      const task = await api("/api/tasks/" + taskId);
      const progressEl = document.getElementById(kind === "apply" ? "applyProgress" : "rollbackProgress");
      const messageEl = document.getElementById(kind === "apply" ? "applyMessage" : "rollbackMessage");
      progressEl.style.width = Math.round((task.progress || 0) * 100) + "%";
      messageEl.textContent = task.message || task.status;
      if (task.status === "success" || task.status === "failed") {
        clearInterval(state.taskTimer);
        state.taskTimer = null;
        if (task.status === "success") {
          toast(kind === "apply" ? "更新完成！" : "回滚完成！");
          messageEl.textContent = "完成：" + JSON.stringify(task.result || {});
          document.getElementById("btnApply").disabled = false;
        } else {
          toast("任务失败：" + (task.error || "未知错误"), true);
          messageEl.textContent = "失败：" + (task.error || "");
          document.getElementById("btnApply").disabled = false;
        }
      }
    } catch (err) { clearInterval(state.taskTimer); state.taskTimer = null; }
  }, 800);
}

// ---------------- GitHub ----------------
async function loadGithub() {
  if (!state.currentInstance) return;
  try {
    const data = await api("/api/github?instance_id=" + encodeURIComponent(state.currentInstance.id));
    const mods = data.mods || [];
    const el = document.getElementById("githubList");
    if (!mods.length) { el.innerHTML = '<span class="muted">尚未配置 GitHub mod。</span>'; return; }
    el.innerHTML = `<table><thead><tr><th>仓库</th><th>当前 tag</th><th>本地匹配</th><th>资产正则</th><th></th></tr></thead><tbody>` +
      mods.map((mod) => `<tr><td>${escapeHtml(mod.repo)}</td><td>${escapeHtml(mod.current_tag || "-")}</td><td>${escapeHtml(mod.match || "-")}</td><td class="muted">${escapeHtml(mod.asset_regex)}</td>
      <td><button class="danger" onclick="removeGithub(${attrJs(mod.repo)})">删除</button></td></tr>`).join("") + "</tbody></table>";
  } catch (err) { toast("读取 GitHub mod 失败：" + err.message, true); }
}

async function scanGithub() {
  if (!state.currentInstance) return toast("请先选择实例", true);
  try {
    setStatus("正在扫描本地 jar...");
    const data = await api("/api/github/scan?instance_id=" + encodeURIComponent(state.currentInstance.id));
    const candidates = data.candidates || [];
    const el = document.getElementById("githubScanResults");
    if (!candidates.length) { el.innerHTML = '<span class="muted">没有发现包含 GitHub 地址的 mod 元数据。</span>'; return; }
    el.innerHTML = "<div class='muted'>发现以下 GitHub 仓库，可点击添加：</div>" + candidates.map((item) =>
      `<div style="padding:5px 0;border-bottom:1px solid var(--border)">
        <strong>${escapeHtml(item.mod_name)}</strong>
        <span class="muted">（${escapeHtml(item.jar_name)} → ${escapeHtml(item.repo)}）</span>
        <button class="ghost small" style="margin-left:8px;padding:3px 8px" onclick="addGithubCandidate(${attrJs(item.repo)},${attrJs(item.jar_name)})">添加</button>
      </div>`).join("");
  } catch (err) { toast("扫描失败：" + err.message, true); }
  setStatus("就绪");
}

async function addGithubCandidate(repo, jarName) {
  if (!state.currentInstance) return;
  try {
    await api("/api/github/add", {method: "POST", body: {
      instance_id: state.currentInstance.id, repo, match: "mods/" + jarName,
      asset_regex: "\\.jar$", mc_version_regex: "", prerelease: false,
    }});
    toast("已添加：" + repo);
    loadGithub();
  } catch (err) { toast("添加失败：" + err.message, true); }
}

async function addGithub() {
  if (!state.currentInstance) return toast("请先选择实例", true);
  const repo = document.getElementById("ghRepo").value.trim();
  if (!repo) return toast("请填写仓库", true);
  try {
    await api("/api/github/add", {method: "POST", body: {
      instance_id: state.currentInstance.id,
      repo,
      match: document.getElementById("ghMatch").value.trim(),
      asset_regex: document.getElementById("ghAssetRegex").value,
      mc_version_regex: document.getElementById("ghMcRegex").value,
      prerelease: document.getElementById("ghPrerelease").checked,
    }});
    toast("已添加");
    loadGithub();
  } catch (err) { toast("添加失败：" + err.message, true); }
}

async function removeGithub(repo) {
  if (!confirm("删除 " + repo + "？")) return;
  try {
    await api("/api/github/remove", {method: "POST", body: {instance_id: state.currentInstance.id, repo}});
    loadGithub();
  } catch (err) { toast("删除失败：" + err.message, true); }
}

async function checkGithub() {
  if (!state.currentInstance) return toast("请先选择实例", true);
  try {
    setStatus("正在检查 GitHub mod...");
    const data = await api("/api/github/check", {method: "POST", body: {instance_id: state.currentInstance.id}});
    const results = data.results || [];
    if (!results.length) return toast("没有配置 GitHub mod");
    const lines = results.map((item) => `${item.repo}: ${item.update_available ? "有更新 " + item.latest_tag : "已最新"}`).join("\n");
    alert(lines);
  } catch (err) { toast("检查失败：" + err.message, true); }
  setStatus("就绪");
}

async function updateGithub() {
  if (!state.currentInstance) return toast("请先选择实例", true);
  if (!confirm("确认更新所有有更新的 GitHub mod？")) return;
  try {
    const result = await api("/api/github/update", {method: "POST", body: {instance_id: state.currentInstance.id}});
    pollTask(result.task_id, "apply");
  } catch (err) { toast("更新失败：" + err.message, true); }
}

// ---------------- 备份 ----------------
async function loadBackups() {
  if (!state.currentInstance) return;
  try {
    const data = await api("/api/backups?instance_id=" + encodeURIComponent(state.currentInstance.id));
    const backups = data.backups || [];
    const el = document.getElementById("backupList");
    if (!backups.length) { el.innerHTML = '<span class="muted">暂无备份。</span>'; return; }
    el.innerHTML = `<table><thead><tr><th>备份 ID</th><th>时间</th><th>大小</th><th>文件数</th><th>备注</th><th></th></tr></thead><tbody>` +
      backups.map((item) => `<tr><td>${escapeHtml(item.id)}</td><td>${escapeHtml(item.created_at)}</td><td>${humanSize(item.size)}</td><td>${item.file_count}</td><td class="muted">${escapeHtml(item.note || "")}</td>
      <td><button class="danger" onclick="rollback(${attrJs(item.id)})">回滚</button></td></tr>`).join("") + "</tbody></table>";
  } catch (err) { toast("读取备份失败：" + err.message, true); }
}

async function manualBackup() {
  if (!state.currentInstance) return toast("请先选择实例", true);
  try {
    const data = await api("/api/backup", {method: "POST", body: {instance_id: state.currentInstance.id}});
    toast("备份完成：" + data.backup.id);
    loadBackups();
  } catch (err) { toast("备份失败：" + err.message, true); }
}

async function rollback(backupId) {
  if (!confirm("确认回滚到备份 " + backupId + "？当前状态会先自动备份。")) return;
  try {
    const result = await api("/api/rollback", {method: "POST", body: {instance_id: state.currentInstance.id, backup_id: backupId}});
    pollTask(result.task_id, "backup");
  } catch (err) { toast("回滚失败：" + err.message, true); }
}

// ---------------- 设置 ----------------
async function loadSettings() {
  try {
    const cfg = await api("/api/settings");
    document.getElementById("cfgCurseforge").value = cfg.curseforge_api_key_masked || "";
    document.getElementById("cfgGithub").value = cfg.github_token_masked || "";
    document.getElementById("cfgOptionsKeep").value = (cfg.options_keep || []).join(",");
    document.getElementById("cfgOptionsForce").value = (cfg.options_force || []).join(",");
    document.getElementById("cfgConcurrency").value = cfg.download_concurrency || 4;
    document.getElementById("cfgKeepBackups").value = cfg.keep_backups || 10;
  } catch (err) { toast("读取设置失败：" + err.message, true); }
}

async function saveSettings() {
  try {
    await api("/api/settings", {method: "POST", body: {
      curseforge_api_key: document.getElementById("cfgCurseforge").value.trim(),
      github_token: document.getElementById("cfgGithub").value.trim(),
      options_keep: document.getElementById("cfgOptionsKeep").value.split(",").map((s) => s.trim()).filter(Boolean),
      options_force: document.getElementById("cfgOptionsForce").value.split(",").map((s) => s.trim()).filter(Boolean),
      download_concurrency: parseInt(document.getElementById("cfgConcurrency").value, 10) || 4,
      keep_backups: parseInt(document.getElementById("cfgKeepBackups").value, 10) || 10,
    }});
    toast("设置已保存");
    loadSettings();
  } catch (err) { toast("保存失败：" + err.message, true); }
}

// ---------------- 工具 ----------------
function escapeHtml(text) {
  return String(text == null ? "" : text).replace(/[&<>"']/g, (c) => ({"&":"&amp;","<":"&lt;",">":"&gt;","\"":"&quot;","'":"&#39;"}[c]));
}
// 用于 onclick 内嵌 JS 参数：先 JSON.stringify 再转义 HTML 属性，避免单引号破坏 JS / XSS
function attrJs(value) {
  return JSON.stringify(value == null ? "" : String(value))
    .replace(/&/g, "&amp;")
    .replace(/"/g, "&quot;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;");
}
function humanSize(size) {
  let value = Number(size) || 0;
  const units = ["B", "KB", "MB", "GB"];
  for (const unit of units) { if (value < 1024) return (unit === "B" ? Math.round(value) : value.toFixed(1)) + " " + unit; value /= 1024; }
  return value.toFixed(1) + " TB";
}

// ---------------- 初始化 ----------------
updateSourceFields();
loadInstances();
</script>
</body>
</html>
"""
