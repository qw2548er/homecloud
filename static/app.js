/* 我的云盘 · HomeCloud — 前端逻辑 */
'use strict';

const $ = (id) => document.getElementById(id);
const API = '/api';

function readSortPref(storageKey, fallback, allowed) {
  try {
    const j = JSON.parse(localStorage.getItem(storageKey) || 'null');
    if (j && allowed.includes(j.key) && (j.dir === 1 || j.dir === -1)) return { key: j.key, dir: j.dir };
  } catch (e) {}
  return { ...fallback };
}

const state = {
  view: 'all',           // all | image | video | doc | trash
  path: '',
  entries: [],
  usage: null,
  selected: new Set(),
  sort: readSortPref('hc_sort_general', { key: 'name', dir: 1 }, ['name', 'size', 'mtime']),
  imageSort: readSortPref('hc_sort_image', { key: 'shot', dir: -1 }, ['shot', 'name', 'size']),
  viewMode: localStorage.getItem('hc_viewmode') || 'list',
  search: '',
  authRequired: false,
  loading: false,
  system: null,
  sysTimer: null,
  ping: null,
  me: null,
  usersData: null,
  photoData: null,
  backupData: null,
  backupTimer: null,
  guestData: [],
  serverTab: localStorage.getItem('hc_servertab') || 'monitor',
  serverTimer: null,
  serverData: null,
  serverLogName: '',
  serverPortProbe: '',
  termOut: '',
  termBusy: false,
  sysTab: localStorage.getItem('hc_systab') || 'overview',
  sysHoldPoll: false,
  tasksTimer: null,
  tasksData: null,
  deferredPrompt: null,
  deleteMode: false,
  dirSizes: {},
  favPaths: new Set(),
  favLoaded: false,
  newTheme: null,
  newDensity: null,
  dragMode: false,
  tray: [],
  traySelected: new Set(),
  trayCollapsed: false,
  trayDragOpen: false,
  trayOpen: false,
  trayGuardUntil: 0,
};
const THEME_PACKS = {
  default: { name: '晴空蓝', color: '#2563eb' },
  ocean: { name: '海盐青', color: '#0d9488' },
  sakura: { name: '樱花粉', color: '#db2777' },
  nord: { name: '极光', color: '#5e81ac' },
  dark: { name: '暗夜', color: '#6ea8ff' },
  amber: { name: '琥珀', color: '#d97706' },
};

/* ---------------- 工具 ---------------- */
function fmtSize(n) {
  if (n === null || n === undefined || isNaN(n)) return '—';
  if (n < 1024) return n + ' B';
  const units = ['KB', 'MB', 'GB', 'TB'];
  let v = n, i = -1;
  while (v >= 1024 && i < units.length - 1) { v /= 1024; i++; }
  return (v >= 100 ? v.toFixed(0) : v >= 10 ? v.toFixed(1) : v.toFixed(2)) + ' ' + units[i];
}
function fmtTime(ts) {
  if (!ts) return '—';
  const d = new Date(ts * 1000);
  const p = (x) => String(x).padStart(2, '0');
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`;
}
const NAME_SHOT_RE = /(?:^|[^\d])((?:19|20)\d{2})[-_.]?(0[1-9]|1[0-2])[-_.]?(0[1-9]|[12]\d|3[01])[-_. T]?([01]\d|2[0-3])[-_.:]?([0-5]\d)[-_.:]?([0-5]\d)(?:\d{1,3})?(?!\d)/;
function shotAtOf(item) {
  if (!item) return null;
  if (item.shot_at != null) return item.shot_at;
  if (item.kind !== 'image') return null;
  const m = NAME_SHOT_RE.exec(String(item.name || ''));
  if (!m) return null;
  const d = new Date(+m[1], +m[2] - 1, +m[3], +m[4], +m[5], +m[6]);
  const t = Math.floor(d.getTime() / 1000);
  return (isNaN(t) || t <= 0) ? null : t;
}
function shotSourceOf(item) {
  if (item && item.shot_source) return item.shot_source;
  return (item && item.shot_at == null && shotAtOf(item) != null) ? 'name' : '';
}
function escapeHtml(s) {
  return String(s == null ? '' : s).replace(/[&<>"']/g, (c) => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
  }[c]));
}
function joinPath(dir, name) { return dir ? dir + '/' + name : name; }
function iconOf(kind) {
  const m = { folder: 'folder', image: 'image', video: 'video', audio: 'audio', doc: 'doc', archive: 'archive', code: 'code', file: 'file' };
  return 'i-' + (m[kind] || 'file');
}
function toast(msg, type) {
  const el = document.createElement('div');
  el.className = 'toast' + (type ? ' ' + type : '');
  el.textContent = msg;
  $('toasts').appendChild(el);
  setTimeout(() => { el.style.opacity = '0'; el.style.transition = 'opacity .25s'; }, 2400);
  setTimeout(() => el.remove(), 2750);
}
function debounce(fn, ms) {
  let t = null;
  return (...args) => { clearTimeout(t); t = setTimeout(() => fn(...args), ms); };
}
function downloadUrl(p) { return '/download?path=' + encodeURIComponent(p); }
function inlineUrl(p) { return '/file?path=' + encodeURIComponent(p); }
function thumbUrl(p, w) { return '/api/thumb?path=' + encodeURIComponent(p) + '&w=' + (w || 160); }
async function copyText(text) {
  try {
    await navigator.clipboard.writeText(text);
    toast('已复制', 'ok');
  } catch (e) {
    const ta = document.createElement('textarea');
    ta.value = text;
    document.body.appendChild(ta);
    ta.select();
    try { document.execCommand('copy'); toast('已复制', 'ok'); }
    catch (err) { toast('复制失败：' + text, 'err'); }
    ta.remove();
  }
}

/* ---------------- API ---------------- */
async function api(path, opts) {
  const r = await fetch(path, opts || {});
  let j = null;
  try { j = await r.json(); } catch (e) { j = null; }
  if (r.status === 401) { showLogin(); throw new Error('需要密码登录'); }
  if (!j || !j.ok) throw new Error((j && j.error) || '操作失败（' + r.status + '）');
  return j;
}

/* ---------------- 启动 ---------------- */
async function boot() {
  try {
    try {
      const ar = await fetch(API + '/appearance');
      const aj = await ar.json();
      applyAppearance(aj.appearance || {});
    } catch (e) {}
    const r = await fetch(API + '/ping');
    const p = await r.json();
    state.ping = p;
    document.title = p.name || '我的云盘';
    $('loginTitle').textContent = p.name || '我的云盘';
    if (p.auth_required) {
      // 先看浏览器里有没有已登录会话，有就直接进，不重复要密码
      try {
        const mr = await fetch(API + '/me');
        if (mr.ok) {
          const mj = await mr.json();
          if (mj && mj.me) { await enterApp(); return; }
        }
      } catch (e) { /* 没会话就走登录 */ }
      showLogin();
      return;
    }
    await enterApp();
  } catch (e) {
    $('boot').innerHTML = '<div class="boot-text">连不上云盘服务</div>' +
      '<div class="boot-text" style="font-size:12px;color:#9db0c8">请确认手机上的服务还在运行，然后刷新页面</div>';
  }
}
function applyAppearance(app) {
  const color = (app && app.color) || '#2563eb';
  const icon = (app && app.icon) || 'cloud';
  const theme = (app && app.theme) || 'default';
  const density = (app && app.density) || 'normal';
  document.documentElement.setAttribute('data-theme', THEME_PACKS[theme] ? theme : 'default');
  document.documentElement.setAttribute('data-density', density === 'compact' ? 'compact' : 'normal');
  document.documentElement.style.setProperty('--hc-accent', color);
  const meta = document.querySelector('meta[name="theme-color"]');
  if (meta) meta.setAttribute('content', color);
  const fav = document.querySelector('link[rel="icon"]');
  if (fav) fav.setAttribute('href', '/app-icon.svg');
  const known = ['cloud', 'folder', 'star', 'heart', 'bolt', 'moon'];
  const use = known.includes(icon) ? icon : 'cloud';
  document.querySelectorAll('.brand-icon use, .boot-logo use, .login-logo use').forEach((u) => {
    u.setAttribute('href', '#i-' + use);
  });
}

function renderAccount(me) {
  const card = $('accountTop');
  if (!card) return;
  const name = me && me.username ? me.username : '我的云盘';
  $('accountName').textContent = name === 'admin' ? '管理员' : name;
  $('accountRole').textContent = me && me.admin ? '管理员' : (me && me.readonly ? '只读账号' : '普通账号');
  const av = $('accountAvatar');
  av.innerHTML = '';
  av.style.background = 'linear-gradient(150deg, var(--hc-accent, #2563eb), #7fb0ff)';
  if (me && me.has_avatar) {
    const img = document.createElement('img');
    img.src = (me.avatar || '/avatar/admin') + '?t=' + Date.now();
    img.alt = name;
    av.appendChild(img);
  } else {
    av.textContent = String(name === 'admin' ? '管' : name).trim().slice(0, 1) || '云';
  }
  card.onclick = openAccountDialog;
}

function openAccountDialog() {
  const me = state.me || {};
  const name = me.username === 'admin' ? '管理员' : (me.username || '未登录');
  const role = me.admin ? '管理员' : (me.readonly ? '只读账号' : '普通账号');
  const preview = me.has_avatar
    ? '<img src="' + escapeHtml(me.avatar || '/avatar/admin') + '?t=' + Date.now() + '" alt="avatar">'
    : escapeHtml(String(name).slice(0, 1) || '云');
  const d = $('dialog');
  d.innerHTML =
    '<h3>账号设置</h3>' +
    '<div class="acct-dialog"><div class="acct-avatar-big">' + preview + '</div>' +
    '<div class="acct-dialog-info"><b>' + escapeHtml(name) + '</b><span>' + escapeHtml(role) + '</span></div></div>' +
    '<input type="file" id="avatarFile" accept="image/png,image/jpeg,image/webp,image/gif" hidden>' +
    '<div class="dialog-actions" style="flex-wrap:wrap">' +
    '<button class="btn" id="btnPickAvatar">选择头像图片</button>' +
    '<button class="btn" id="btnRemoveAvatar">移除头像</button>' +
    '<button class="btn" id="btnLogout2">退出登录</button>' +
    '<button class="btn primary" id="dlgClose">关闭</button></div>' +
    '<p class="sys-note">支持 PNG / JPG / WebP / GIF，2MB 以内；头像会显示在侧栏顶部。</p>';
  $('overlay').hidden = false;
  $('dlgClose').onclick = closeDialog;
  const fileInput = $('avatarFile');
  $('btnPickAvatar').onclick = () => fileInput.click();
  fileInput.onchange = () => {
    const file = fileInput.files && fileInput.files[0];
    if (file) uploadAvatar(file);
  };
  $('btnRemoveAvatar').onclick = async () => {
    try {
      await api(API + '/avatar', { method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ action: 'remove' }) });
      toast('头像已移除', 'ok');
      state.me = (await api(API + '/me')).me;
      renderAccount(state.me);
      openAccountDialog();
    } catch (e) { toast(e.message, 'err'); }
  };
  $('btnLogout2').onclick = async () => {
    try { await api(API + '/logout', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' }); }
    catch (e) {}
    location.reload();
  };
}

async function uploadAvatar(file) {
  if (file.size > 2 * 1024 * 1024) return toast('头像不能超过 2MB', 'err');
  try {
    const buf = await file.arrayBuffer();
    const r = await fetch(API + '/avatar', {
      method: 'POST',
      headers: { 'Content-Type': file.type || 'image/png' },
      body: buf,
    });
    const j = await r.json().catch(() => ({}));
    if (!r.ok || !j.ok) return toast(j.error || '上传失败', 'err');
    state.me = (await api(API + '/me')).me;
    renderAccount(state.me);
    openAccountDialog();
    toast('头像已更新', 'ok');
  } catch (e) { toast('上传失败：' + e.message, 'err'); }
}

function showLogin() {
  $('app').hidden = true;
  $('boot').hidden = true;
  $('login').hidden = false;
  const multi = !!(state.ping && state.ping.multi_user);
  const userInput = $('loginUser');
  if (userInput) {
    userInput.style.display = multi ? '' : 'none';
    userInput.value = '';
  }
  const sub = $('loginSub');
  if (sub) sub.textContent = multi ? '请输入用户名和密码（管理员用户名填 admin）' : '请输入访问密码';
  setTimeout(() => {
    try { (multi && $('loginUser') ? $('loginUser') : $('loginPwd')).focus(); } catch (e) {}
  }, 50);
}
async function enterApp() {
  $('login').hidden = true;
  $('boot').hidden = true;
  $('app').hidden = false;
  try {
    const h = decodeURIComponent(location.hash.replace(/^#\/?/, ''));
    if (h) {
      if (['system', 'shares', 'trash', 'offline', 'image', 'video', 'doc', 'backup', 'server', 'favorites', 'recent'].includes(h)) state.view = h;
      else state.path = h;
    }
  } catch (e) {}
  try {
    const me = await api(API + '/me');
    state.me = me.me;
  } catch (e) { state.me = null; }
  renderAccount(state.me);
  applyViewMode();
  await load();
}

/* ---------------- 数据加载 ---------------- */
async function load() {
  state.loading = true;
  try {
    let j;
    if (state.view === 'trash') {
      j = await api(API + '/trash');
      state.entries = (j.items || []).map((e) => ({ ...e, _path: e.orig, _dir: '', kind: e.kind || 'file' }));
      state.usage = j.usage;
    } else if (state.view === 'all') {
      const q = state.path ? '?path=' + encodeURIComponent(state.path) : '';
      j = await api(API + '/list' + q);
      state.entries = (j.entries || []).map((e) => ({ ...e, _path: joinPath(j.path, e.name), _dir: j.path }));
      state.usage = j.usage;
      state.path = j.path || '';
    } else if (state.view === 'favorites') {
      j = await api(API + '/favorites');
      state.entries = (j.items || []).map((e) => ({ ...e, _path: e.path, _dir: e.dir || '' }));
      state.favPaths = new Set(state.entries.map((e) => e._path));
      state.favLoaded = true;
      try { state.usage = (await api(API + '/usage')).usage; } catch (e) {}
    } else if (state.view === 'recent') {
      j = await api(API + '/recent');
      state.entries = (j.items || []).map((e) => ({ ...e, _path: e.path, _dir: e.dir || '' }));
      try { state.usage = (await api(API + '/usage')).usage; } catch (e) {}
    } else if (state.view === 'system') {
      await refreshSystem();
      const u = await api(API + '/usage');
      state.usage = u.usage;
      state.entries = [];
      j = {};
    } else if (state.view === 'backup') {
      await refreshBackup();
      const u = await api(API + '/usage');
      state.usage = u.usage;
      state.entries = [];
      j = {};
    } else if (state.view === 'server') {
      await refreshServerData();
      const u = await api(API + '/usage');
      state.usage = u.usage;
      state.entries = [];
      j = {};
    } else if (state.view === 'shares') {
      j = await api(API + '/shares');
      state.entries = (j.shares || []).map((s) => ({ ...s, _path: s.path || '', _token: s.token }));
      state.usage = j.usage || state.usage;
    } else if (state.view === 'offline') {
      await refreshTasks();
      state.entries = [];
      j = {};
    } else {
      j = await api(API + '/type?kind=' + encodeURIComponent(state.view));
      state.entries = (j.entries || []).map((e) => ({ ...e, _path: e.path, _dir: e.dir || '' }));
      state.usage = j.usage || state.usage;
    }
  } catch (e) {
    toast(e.message, 'err');
    state.entries = [];
  } finally {
    state.loading = false;
  }
  state.selected.clear();
  render();
}

function sortedEntries() {
  const list = state.entries.slice();
  const active = state.view === 'image' ? state.imageSort : state.sort;
  const { key, dir } = active;
  const foldersFirst = state.view === 'all' && !state.search;
  list.sort((a, b) => {
    if (foldersFirst && !!a.is_dir !== !!b.is_dir) return a.is_dir ? -1 : 1;
    if (key === 'shot') {
      const av = shotAtOf(a), bv = shotAtOf(b);
      if (av == null && bv == null) return a.name.localeCompare(b.name, 'zh-Hans-CN', { numeric: true }) * dir;
      if (av == null) return 1;
      if (bv == null) return -1;
      return (av - bv) * dir;
    }
    let r = 0;
    if (key === 'name') r = a.name.localeCompare(b.name, 'zh-Hans-CN', { numeric: true });
    else if (key === 'size') r = (a.size || 0) - (b.size || 0);
    else r = (a.mtime || 0) - (b.mtime || 0);
    return r * dir;
  });
  return list;
}

/* ---------------- 渲染 ---------------- */
function render() {
  renderNav();
  renderCrumbs();
  const fileView = ['all', 'image', 'video', 'doc'].includes(state.view);
  const showChk = state.view === 'trash' || (fileView && (state.deleteMode || (state.dragMode && state.view === 'all')));
  $('content').classList.toggle('hide-chk', !showChk);
  const isSys = state.view === 'system';
  const isTasks = state.view === 'offline';
  const isBackup = state.view === 'backup';
  const isServer = state.view === 'server';
  const searchBox = $('searchInput') ? $('searchInput').closest('.search') : null;
  if (searchBox) searchBox.style.display = isServer ? 'none' : '';
  $('sysPage').hidden = !isSys;
  $('taskPage').hidden = !isTasks;
  const bpPage = $('backupPage');
  if (bpPage) bpPage.hidden = !isBackup;
  const spPage = $('serverPage');
  if (spPage) spPage.hidden = !isServer;
  if (isSys) {
    $('fileList').hidden = true;
    $('tableHead').hidden = true;
    $('empty').hidden = true;
    renderSystemView();
    startSysPoll();
    stopTasksPoll();
    stopBackupPoll();
    stopServerPoll();
  } else if (isServer) {
    $('fileList').hidden = true;
    $('tableHead').hidden = true;
    $('empty').hidden = true;
    stopSysPoll();
    stopTasksPoll();
    stopBackupPoll();
    if (!state.serverData) refreshServerData();
    renderServerView();
    startServerPoll();
  } else if (isBackup) {
    $('fileList').hidden = true;
    $('tableHead').hidden = true;
    $('empty').hidden = true;
    stopSysPoll();
    stopTasksPoll();
    stopServerPoll();
    if (!state.backupData) refreshBackup();
    renderBackupView();
    startBackupPoll();
  } else if (isTasks) {
    $('fileList').hidden = true;
    $('tableHead').hidden = true;
    $('empty').hidden = true;
    stopSysPoll();
    stopBackupPoll();
    stopServerPoll();
    renderTaskView();
    startTasksPoll();
  } else {
    $('fileList').hidden = false;
    stopSysPoll();
    stopTasksPoll();
    stopBackupPoll();
    stopServerPoll();
    if (state.view === 'shares') renderShares(); else renderList();
    syncRowSelection();
  }
  renderStorage();
  renderStatus();
  renderToolbar();
}

function renderNav() {
  document.querySelectorAll('.nav-item').forEach((b) => {
    const view = b.getAttribute('data-view');
    if ((view === 'system' || view === 'backup' || view === 'server') && state.me && !state.me.admin) {
      b.hidden = true;
      return;
    }
    b.hidden = false;
    b.classList.toggle('active', view === state.view);
  });
}

function renderCrumbs() {
  const box = $('crumbs');
  let html = '';
  const sep = '<span class="crumb-sep"><svg><use href="#i-right"/></svg></span>';
  if (state.search) {
    html += '<button class="crumb" data-path="">全部文件</button>' + sep +
      '<span class="crumb current">搜索「' + escapeHtml(state.search) + '」</span>';
  } else if (state.view === 'trash') {
    html = '<span class="crumb current"><svg style="width:15px;height:15px;margin-right:5px"><use href="#i-trash"/></svg>回收站</span>';
  } else if (state.view === 'favorites') {
    html = '<span class="crumb current"><svg style="width:15px;height:15px;margin-right:5px"><use href="#i-star"/></svg>收藏夹</span>';
  } else if (state.view === 'recent') {
    html = '<span class="crumb current"><svg style="width:15px;height:15px;margin-right:5px"><use href="#i-clock"/></svg>最近访问</span>';
  } else if (state.view === 'shares') {
    html = '<span class="crumb current"><svg style="width:15px;height:15px;margin-right:5px"><use href="#i-share"/></svg>我的分享</span>';
  } else if (state.view === 'system') {
    html = '<span class="crumb current"><svg style="width:15px;height:15px;margin-right:5px"><use href="#i-gear"/></svg>系统设置</span>';
  } else if (state.view === 'backup') {
    html = '<span class="crumb current"><svg style="width:15px;height:15px;margin-right:5px"><use href="#i-backup"/></svg>手机备份</span>';
  } else if (state.view === 'server') {
    html = '<span class="crumb current"><svg style="width:15px;height:15px;margin-right:5px"><use href="#i-server"/></svg>服务器</span>';
  } else if (state.view === 'offline') {
    html = '<span class="crumb current"><svg style="width:15px;height:15px;margin-right:5px"><use href="#i-download"/></svg>离线下载</span>';
  } else if (state.view !== 'all') {
    const names = { image: '图片', video: '视频', doc: '文档' };
    html = '<button class="crumb" data-path="">全部文件</button>' + sep +
      '<span class="crumb current">' + (names[state.view] || '') + '</span>';
  } else {
    html += '<button class="crumb' + (state.path ? '' : ' current') + '" data-path="">全部文件</button>';
    const parts = state.path ? state.path.split('/') : [];
    let acc = '';
    parts.forEach((p, i) => {
      acc = acc ? acc + '/' + p : p;
      html += sep;
      if (i === parts.length - 1) {
        html += '<span class="crumb current">' + escapeHtml(p) + '</span>';
      } else {
        html += '<button class="crumb" data-path="' + escapeHtml(acc) + '">' + escapeHtml(p) + '</button>';
      }
    });
  }
  box.innerHTML = html;
  box.querySelectorAll('.crumb[data-path]').forEach((el) => {
    el.onclick = () => { state.selected.clear(); navigate(el.getAttribute('data-path')); };
  });
}

function typeIconHtml(item) {
  const kind = item.kind || (item.is_dir ? 'folder' : 'file');
  return '<span class="type-icon ' + kind + '"><svg><use href="#' + iconOf(kind) + '"/></svg></span>';
}
function thumbIconHtml(item, w) {
  if (item.kind === 'image') {
    return '<span class="type-icon image"><img loading="lazy" decoding="async" src="' + escapeHtml(thumbUrl(item._path, w || 320)) + '" alt=""></span>';
  }
  return typeIconHtml(item);
}

function renderList() {
  const listEl = $('fileList');
  const emptyEl = $('empty');
  listEl.className = 'file-list' + (state.view === 'trash' ? ' trash' : '') + (state.viewMode === 'grid' ? ' grid' : '');
  $('tableHead').hidden = state.viewMode === 'grid';

  const items = sortedEntries();
  if (!items.length) {
    listEl.innerHTML = '';
    emptyEl.hidden = false;
    if (state.view === 'trash') {
      $('emptyTitle').textContent = '回收站是空的';
      $('emptySub').textContent = '删除的文件会先进回收站，误删了可以还原';
    } else if (state.search) {
      $('emptyTitle').textContent = '没有找到匹配的文件';
      $('emptySub').textContent = '换个关键词试试';
    } else if (state.view !== 'all') {
      $('emptyTitle').textContent = '还没有这类文件';
      $('emptySub').textContent = '上传后会自动归到这里';
    } else {
      $('emptyTitle').textContent = state.path ? '这个文件夹是空的' : '这里还什么都没有';
      $('emptySub').textContent = '把文件拖进来，或者点右上角「上传」';
    }
    return;
  }
  emptyEl.hidden = true;

  const folderFirstLine = (item) => {
    if (state.view === 'all') return '';
    const dir = item._dir || '';
    const where = dir ? dir : '根目录';
    return '<span class="name-sub">' + escapeHtml('所在位置：' + where) + '</span>';
  };
  const subLine = (item) => {
    if (state.search && item.snippet) {
      return '<span class="name-sub" style="display:block">' + escapeHtml((item.match === 'content' ? '内容匹配：' : '') + item.snippet) + '</span>';
    }
    return folderFirstLine(item);
  };

  const html = items.map((item) => {
    const sel = state.selected.has(item._path);
    const useShot = state.view === 'image' && !item.is_dir;
    const shotTs = useShot ? shotAtOf(item) : null;
    const timeLabel = state.view === 'trash' ? fmtTime(item.deleted_at)
      : (useShot ? (shotTs ? fmtTime(shotTs) : '未知') : fmtTime(item.mtime));
    const timeTitle = useShot ? (shotTs ? '拍摄时间' : '拍摄时间未知（无 EXIF 或文件名时间）') : '';
    const actionBtn = state.view === 'trash'
      ? '<button class="icon-btn" data-act="restore" title="还原"><svg><use href="#i-restore"/></svg></button>'
      : '<button class="icon-btn" data-act="more" title="更多"><svg><use href="#i-more"/></svg></button>';
    return (
      '<div class="row' + (sel ? ' selected' : '') + '" data-path="' + escapeHtml(item._path) + '" data-dir="' + (item.is_dir ? '1' : '0') + '"' +
        (state.dragMode && ['all', 'image', 'video', 'doc', 'favorites', 'recent'].includes(state.view) && !(state.me && state.me.readonly) ? ' draggable="true"' : '') + '>' +
        '<label class="chk"><input type="checkbox"' + (sel ? ' checked' : '') + '></label>' +
        '<div class="name-cell">' +
          ((state.viewMode === 'grid' || item.kind === 'image') ? thumbIconHtml(item, state.viewMode === 'grid' ? 320 : 96) : typeIconHtml(item)) +
          '<div class="name-main"><span class="name-text">' + escapeHtml(item.name) + '</span>' + subLine(item) + '</div>' +
        '</div>' +
        '<span class="size-cell"' + (item.is_dir && state.view !== 'trash' ? ' data-dir-size="' + escapeHtml(item._path) + '"' : '') + '>' +
          (item.is_dir ? '—' : fmtSize(item.size)) + '</span>' +
        '<span class="time-cell"' + (timeTitle ? ' title="' + escapeHtml(timeTitle) + '"' : '') + '>' + timeLabel + '</span>' +
        '<span class="ops-cell">' + actionBtn + '</span>' +
      '</div>'
    );
  }).join('');
  listEl.innerHTML = html;
  if (state.view !== 'trash') fillDirSizes();
}

async function fillDirSizes() {
  const els = $('fileList').querySelectorAll('[data-dir-size]');
  for (const el of els) {
    const path = el.getAttribute('data-dir-size');
    const cached = state.dirSizes[path];
    if (cached && Date.now() - cached.ts < 60000) {
      el.textContent = fmtSize(cached.size);
      continue;
    }
    el.textContent = '…';
    try {
      const j = await api(API + '/dirsize?path=' + encodeURIComponent(path));
      const size = Number(j.size) || 0;
      state.dirSizes[path] = { size, files: j.files || 0, ts: Date.now() };
      el.textContent = fmtSize(size);
    } catch (e) {
      el.textContent = '—';
    }
  }
}

function renderShares() {
  const listEl = $('fileList');
  const emptyEl = $('empty');
  listEl.className = 'file-list';
  $('tableHead').hidden = false;
  const items = state.entries;
  if (!items.length) {
    listEl.innerHTML = '';
    emptyEl.hidden = false;
    $('emptyTitle').textContent = '还没有分享链接';
    $('emptySub').textContent = '在文件上点「更多 → 分享链接…」，生成一个对方不用登录的下载链接';
    return;
  }
  emptyEl.hidden = true;
  listEl.innerHTML = items.map((s) => {
    const expText = s.expires_at ? ('有效期至 ' + fmtTime(s.expires_at)) : '永久有效';
    const sub = (s.path || '') + ' · ' + expText +
      ' · 访问 ' + (s.views || 0) + ' 次 · 下载 ' + (s.downloads || 0) + ' 次' +
      (s.expired ? ' · 已过期' : '');
    return (
      '<div class="row share-row" data-token="' + escapeHtml(s.token) + '">' +
        '<label class="chk"></label>' +
        '<div class="name-cell">' + typeIconHtml(s) +
          '<div class="name-main"><span class="name-text">' + escapeHtml(s.name || '未命名') + '</span>' +
          '<span class="name-sub">' + escapeHtml(sub) + '</span></div></div>' +
        '<span class="size-cell">' + (s.downloads || 0) + ' 下载</span>' +
        '<span class="time-cell">' + (s.expires_at ? fmtTime(s.expires_at) : '永久') + '</span>' +
        '<span class="ops-cell">' +
          '<button class="icon-btn" data-act="stats" title="访问统计"><svg><use href="#i-list"/></svg></button>' +
          '<button class="icon-btn" data-act="copy" title="复制分享链接"><svg><use href="#i-link"/></svg></button>' +
          '<button class="icon-btn" data-act="revoke" title="取消分享"><svg><use href="#i-trash"/></svg></button>' +
        '</span>' +
      '</div>'
    );
  }).join('');
}

/* ---------------- 离线下载 / 解压任务 ---------------- */
async function refreshTasks() {
  const j = await api(API + '/tasks');
  state.tasksData = j.tasks;
  return state.tasksData;
}
function startTasksPoll() {
  if (state.tasksTimer) return;
  state.tasksTimer = setInterval(async () => {
    if (state.view !== 'offline') return;
    try { await refreshTasks(); renderTaskView(); renderStatus(); } catch (e) {}
  }, 2500);
}
function stopTasksPoll() {
  if (state.tasksTimer) { clearInterval(state.tasksTimer); state.tasksTimer = null; }
}
function fmtSpeed(n) {
  if (!n) return '';
  if (n < 1024) return n + ' B/s';
  if (n < 1024 * 1024) return (n / 1024).toFixed(0) + ' KB/s';
  return (n / 1024 / 1024).toFixed(1) + ' MB/s';
}
function renderOfflineRow(t) {
  const pct = t.total ? Math.min(100, Math.floor(t.done / t.total * 100)) : 0;
  const stateText = { waiting: '等待中', running: '下载中', done: '已完成', error: '失败', canceled: '已取消' }[t.state] || t.state;
  const right = t.state === 'running'
    ? (fmtSize(t.done) + (t.total ? ' / ' + fmtSize(t.total) : '') + (t.speed ? ' · ' + fmtSpeed(t.speed) : ''))
    : (t.total ? fmtSize(t.total) : '');
  return '<div class="task-row"><div class="task-info">' +
    '<div class="task-name">' + (t.mode === 'bt' ? '🧲 ' : '🌐 ') + escapeHtml(t.name || t.url) + '</div>' +
    '<div class="task-meta">' + stateText + ' · ' + escapeHtml(t.dest || '根目录') +
    (t.error ? ' · ' + escapeHtml(t.error) : '') + '</div>' +
    '<div class="task-bar"><i style="width:' + pct + '%"></i></div></div>' +
    '<div class="task-right">' + right + '</div>' +
    '<div class="task-ops">' +
    ((t.state === 'running' || t.state === 'waiting') ? '<button class="icon-btn" data-task-cancel="' + t.id + '" title="取消"><svg><use href="#i-close"/></svg></button>' : '') +
    '<button class="icon-btn" data-task-remove="' + t.id + '" title="移除"><svg><use href="#i-trash"/></svg></button></div></div>';
}
function renderExtractRow(t) {
  const pct = t.total ? Math.min(100, Math.floor(t.done / t.total * 100)) : 0;
  const stateText = { waiting: '等待中', running: '解压中', done: '已完成', error: '失败' }[t.state] || t.state;
  return '<div class="task-row"><div class="task-info"><div class="task-name">' + escapeHtml(t.name) + '</div>' +
    '<div class="task-meta">' + stateText + ' → ' + escapeHtml(t.dest) +
    (t.state === 'running' ? ' · ' + t.done + '/' + (t.total || '?') : '') +
    (t.error ? ' · ' + escapeHtml(t.error) : '') + '</div>' +
    '<div class="task-bar"><i style="width:' + pct + '%"></i></div></div><div class="task-right"></div></div>';
}
function renderTaskView() {
  const p = $('taskPage');
  if (!p) return;
  const data = state.tasksData || { offline: [], extract: [] };
  if (!state.taskMode) state.taskMode = 'http';
  const mode = state.taskMode;
  p.innerHTML =
    '<div class="task-card"><div class="task-head">离线下载<span class="task-sub">粘贴链接，服务端帮你拉到云盘，支持断点续传</span></div>' +
      '<div class="seg task-mode" id="taskMode">' +
        '<button class="seg-item' + (mode === 'http' ? ' active' : '') + '" data-task-mode="http">直链下载</button>' +
        '<button class="seg-item' + (mode === 'bt' ? ' active' : '') + '" data-task-mode="bt">BT / 磁力</button>' +
      '</div>' +
      '<div class="task-form">' +
        '<input class="sys-input" id="taskUrl" placeholder="' + (mode === 'bt' ? '粘贴 magnet:?xt=... 磁力链接' : '粘贴 http(s) 直链，比如安装包 / 整合包地址') + '">' +
        '<input class="sys-input" id="taskDest" placeholder="保存到云盘目录（默认根目录）">' +
        '<button class="btn primary" id="taskAdd">开始下载</button>' +
      '</div>' +
      (mode === 'bt' ? '<p class="sys-note">BT 模式用 aria2，下载完自动停；没安装时会提示。</p>' : '') +
    '</div>' +
    '<div class="task-card"><div class="task-head">下载任务</div>' +
      (data.offline.length ? data.offline.map(renderOfflineRow).join('') : '<div class="task-empty">还没有下载任务</div>') +
    '</div>' +
    '<div class="task-card"><div class="task-head">解压任务</div>' +
      (data.extract.length ? data.extract.map(renderExtractRow).join('') : '<div class="task-empty">在文件「更多」菜单里选「解压到…」</div>') +
    '</div>';
  p.querySelectorAll('[data-task-mode]').forEach((b) => {
    b.onclick = () => { state.taskMode = b.getAttribute('data-task-mode'); renderTaskView(); };
  });
  const addBtn = $('taskAdd');
  if (addBtn) addBtn.onclick = async () => {
    const url = $('taskUrl').value.trim();
    if (!url) return toast('先粘贴链接', 'err');
    try {
      await api(API + '/tasks/offline', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ action: 'add', url, dest: $('taskDest').value.trim(), mode: state.taskMode }),
      });
      toast('已加入下载队列', 'ok');
      await refreshTasks();
      renderTaskView();
    } catch (e) { toast(e.message, 'err'); }
  };
  p.querySelectorAll('[data-task-cancel]').forEach((b) => {
    b.onclick = async () => {
      try {
        await api(API + '/tasks/offline', { method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ action: 'cancel', id: b.getAttribute('data-task-cancel') }) });
        await refreshTasks(); renderTaskView();
      } catch (e) { toast(e.message, 'err'); }
    };
  });
  p.querySelectorAll('[data-task-remove]').forEach((b) => {
    b.onclick = async () => {
      try {
        await api(API + '/tasks/offline', { method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ action: 'remove', id: b.getAttribute('data-task-remove') }) });
        await refreshTasks(); renderTaskView();
      } catch (e) { toast(e.message, 'err'); }
    };
  });
}
async function extractItem(item) {
  try {
    await api(API + '/tasks/extract', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ path: item._path }),
    });
    toast('已开始解压，可到「离线下载」页看进度', 'ok');
  } catch (e) { toast(e.message, 'err'); }
}

/* ---------------- 服务器（学宝塔） ---------------- */
function fmtUptime(sec) {
  if (sec === null || sec === undefined) return '—';
  sec = Math.max(0, Math.floor(sec));
  const d = Math.floor(sec / 86400), h = Math.floor((sec % 86400) / 3600), m = Math.floor((sec % 3600) / 60);
  if (d) return d + ' 天 ' + h + ' 小时';
  if (h) return h + ' 小时 ' + m + ' 分';
  return m + ' 分 ' + (sec % 60) + ' 秒';
}
function svgSpark(values, color) {
  const vals = (values || []).map((v) => (typeof v === 'number' ? v : null));
  const real = vals.filter((v) => v !== null);
  if (!real.length) return '<svg viewBox="0 0 300 80" preserveAspectRatio="none"></svg>';
  const max = Math.max(100, ...real);
  const n = vals.length;
  const step = n > 1 ? 300 / (n - 1) : 0;
  const pts = [];
  let started = false;
  vals.forEach((v, i) => {
    if (v === null) { started = false; return; }
    const y = 78 - (Math.min(max, Math.max(0, v)) / max) * 70;
    pts.push((started ? 'L' : 'M') + (i * step).toFixed(1) + ',' + y.toFixed(1));
    started = true;
  });
  return '<svg viewBox="0 0 300 80" preserveAspectRatio="none"><path d="' + pts.join(' ') + '" fill="none" stroke="' + color + '" stroke-width="2"/></svg>';
}
async function refreshServerData() {
  const tab = state.serverTab || 'monitor';
  const sd = state.serverData || (state.serverData = {});
  try {
    if (tab === 'monitor') {
      sd.monitor = (await api(API + '/server/monitor')).monitor;
    } else if (tab === 'terminal') {
      if (!sd.services) {
        try { sd.services = (await api(API + '/server/services')).services; } catch (e) {}
      }
    } else if (tab === 'cron') {
      sd.tasks = (await api(API + '/server/cron')).tasks || [];
    } else if (tab === 'logs') {
      sd.logs = (await api(API + '/server/logs')).logs || [];
      const pick = state.serverLogName || ((sd.logs.find((x) => x.exists) || {}).name || '');
      state.serverLogName = pick;
      if (pick) sd.log = (await api(API + '/server/log?file=' + encodeURIComponent(pick) + '&tail=300')).log;
      else sd.log = null;
    } else if (tab === 'services') {
      sd.services = (await api(API + '/server/services')).services;
    } else if (tab === 'components') {
      sd.components = (await api(API + '/server/components')).components || [];
    } else if (tab === 'ports') {
      const q = state.serverPortProbe ? ('?port=' + encodeURIComponent(state.serverPortProbe)) : '';
      sd.ports = (await api(API + '/server/ports' + q)).ports || [];
    }
  } catch (e) {
    toast(e.message, 'err');
  }
  return sd;
}
function startServerPoll() {
  if (state.serverTimer) return;
  state.serverTimer = setInterval(async () => {
    if (state.view !== 'server') return;
    if (!$('overlay').hidden) return;
    const ae = document.activeElement;
    if (ae && ['INPUT', 'TEXTAREA', 'SELECT'].includes(ae.tagName)) return;
    const tab = state.serverTab;
    const key = tab === 'monitor' ? 'monitor' : (tab === 'services' ? 'services' : (tab === 'components' ? 'components' : (tab === 'cron' ? 'tasks' : '')));
    if (!key) return;
    if (state.termBusy) return;
    const page = $('serverPage');
    const top = page ? page.scrollTop : 0;
    const before = JSON.stringify((state.serverData || {})[key] || null);
    try { await refreshServerData(); } catch (e) { return; }
    const after = JSON.stringify((state.serverData || {})[key] || null);
    if (before === after) return;
    renderServerView();
    if (page) page.scrollTop = top;
  }, 5000);
}
function stopServerPoll() {
  if (state.serverTimer) { clearInterval(state.serverTimer); state.serverTimer = null; }
}
function waitServerReload(tries) {
  const left = tries === undefined ? 30 : tries;
  setTimeout(async () => {
    try {
      const r = await fetch(API + '/ping');
      if (r.ok) { location.reload(); return; }
    } catch (e) {}
    if (left > 0) waitServerReload(left - 1);
    else toast('服务还没恢复，请稍后手动刷新页面', 'err');
  }, 1500);
}
function renderServerView() {
  const p = $('serverPage');
  if (!p) return;
  const sd = state.serverData || {};
  let tab = state.serverTab || 'monitor';
  const tabs = [['monitor', '监控'], ['terminal', '终端'], ['cron', '计划任务'], ['logs', '日志'], ['services', '服务'], ['components', '组件'], ['ports', '端口']];
  if (!tabs.some((x) => x[0] === tab)) { tab = 'monitor'; state.serverTab = tab; }
  let body = '';
  if (tab === 'monitor') body = renderServerMonitor(sd.monitor);
  else if (tab === 'terminal') body = renderServerTerminal();
  else if (tab === 'cron') body = renderServerCron(sd.tasks || []);
  else if (tab === 'logs') body = renderServerLogs(sd);
  else if (tab === 'services') body = renderServerServices(sd.services);
  else if (tab === 'components') body = renderServerComponents(sd.components);
  else if (tab === 'ports') body = renderServerPorts(sd.ports);
  p.innerHTML = '<section class="sys-card" style="padding:12px 14px"><div class="sv-tabs">' +
    tabs.map(([k, label]) => '<button class="sv-tab' + (k === tab ? ' active' : '') + '" data-svtab="' + k + '">' + label + '</button>').join('') +
    '</div></section>' + body;
  p.querySelectorAll('[data-svtab]').forEach((b) => {
    b.onclick = async () => {
      state.serverTab = b.getAttribute('data-svtab');
      localStorage.setItem('hc_servertab', state.serverTab);
      await refreshServerData();
      renderServerView();
    };
  });
  bindServerActions(p, tab);
}
function renderServerMonitor(mon) {
  if (!mon) return '<div class="sys-card"><div class="sys-loading">正在读取监控数据…</div></div>';
  const mem = mon.mem || {}, disk = mon.disk || {};
  const hist = mon.history || [];
  const cpuText = (mon.cpu === null || mon.cpu === undefined) ? '—' : (mon.cpu + '%');
  const freq = mon.cpu_freq_mhz ? ('频率 ' + mon.cpu_freq_mhz + ' MHz') : '';
  const load = mon.load ? mon.load.map((x) => Number(x).toFixed(2)).join(' / ') : '—';
  const notes = (mon.notes || {});
  return '<section class="sys-card"><div class="sys-card-head">系统监控<span class="pill ok">' + (mon.cpus || '?') + ' 核</span></div>' +
    '<div class="sv-grid">' +
      '<div class="sv-metric"><div class="k">CPU</div><div class="v">' + cpuText + '</div><div class="s">' + escapeHtml(freq || '使用率不可用') + '</div></div>' +
      '<div class="sv-metric"><div class="k">内存</div><div class="v">' + (mem.percent != null ? mem.percent + '%' : '—') + '</div><div class="s">' + fmtSize(mem.used || 0) + ' / ' + fmtSize(mem.total || 0) + '</div></div>' +
      '<div class="sv-metric"><div class="k">磁盘（/）</div><div class="v">' + (disk.percent != null ? disk.percent + '%' : '—') + '</div><div class="s">' + fmtSize(disk.used || 0) + ' / ' + fmtSize(disk.total || 0) + '</div></div>' +
      '<div class="sv-metric"><div class="k">负载</div><div class="v">' + escapeHtml(load) + '</div><div class="s">1 / 5 / 15 分钟</div></div>' +
      '<div class="sv-metric"><div class="k">系统运行</div><div class="v" style="font-size:15px">' + fmtUptime(mon.uptime) + '</div><div class="s">可见进程 ' + (mon.processes || 0) + ' 个</div></div>' +
      '<div class="sv-metric"><div class="k">环境</div><div class="v" style="font-size:15px">Python ' + escapeHtml(mon.python || '—') + '</div><div class="s">Node ' + (mon.node ? '已装' : '未装') + '</div></div>' +
    '</div>' +
    '<div class="sv-chart" style="margin-top:12px"><div class="sys-kv"><span>CPU 历史</span><span>最近 ' + hist.length + ' 个采样（30 秒一个）</span></div>' + svgSpark(hist.map((x) => x.cpu), '#3b82f6') + '</div>' +
    '<div class="sv-chart" style="margin-top:10px"><div class="sys-kv"><span>内存历史</span><span>%</span></div>' + svgSpark(hist.map((x) => x.mem), '#22c55e') + '</div>' +
    '<p class="sys-note">' + escapeHtml([notes.cpu, notes.temp, notes.net].filter(Boolean).join('；')) + '。每 30 秒采样一次，服务重启后历史清空。</p>' +
    '<div class="sys-actions"><button class="btn" id="svRefresh">刷新</button></div></section>';
}
function renderServerTerminal() {
  const svc = (state.serverData || {}).services || {};
  const rootPath = (svc.cloud && svc.cloud.root) || '/sdcard/我的云盘';
  const qroot = "'" + rootPath.replace(/'/g, "'\\''") + "'";
  const quick = ['df -h', 'free -m', 'ls -lh ' + qroot, 'du -sh ' + qroot, 'tail -n 20 ~/.homecloud/daemon.log', 'cat /proc/loadavg', 'ps -ef | head'];
  const out = state.termOut || '就绪。输入命令后回车或点「运行」。\n';
  return '<section class="sys-card" style="display:flex;flex-direction:column;gap:10px">' +
    '<div class="sys-card-head">在线终端<span class="pill err">管理员 · 谨慎</span></div>' +
    '<div class="sv-term" id="svTermOut">' + escapeHtml(out) + '</div>' +
    '<div class="sv-cmdrow">' +
    '<input class="sys-input" id="svTermIn" placeholder="输入命令，回车运行（如 df -h）" autocomplete="off" spellcheck="false">' +
    '<button class="btn primary" id="svTermRun"' + (state.termBusy ? ' disabled' : '') + '>' + (state.termBusy ? '运行中…' : '运行') + '</button>' +
    '</div>' +
    '<div class="sv-cmdrow">' + quick.map((c) => '<span class="sv-chip" data-svcmd="' + escapeHtml(c) + '">' + escapeHtml(c) + '</span>').join('') + '</div>' +
    '<p class="sys-note">命令以云盘服务所在账户执行（当前是 root + proot 环境）；rm -rf /、mkfs、dd、shutdown/reboot 等危险命令会被拦下。每次最多运行 20 秒，输出保留最后 20000 字符。</p>' +
    '</section>';
}
function renderServerCron(tasks) {
  const rows = (tasks || []).map((t) => {
    const sched = t.schedule_type === 'daily' ? ('每天 ' + t.daily_at) : ('每 ' + t.interval_minutes + ' 分钟');
    const last = t.last_run ? (fmtTime(t.last_run) + ' · 退出码 ' + (t.last_code === null ? '—' : t.last_code) + ' · ' + (t.last_ms || 0) + 'ms') : '还没运行过';
    return '<div class="sv-row"><div class="grow">' +
      '<div><b>' + escapeHtml(t.name) + '</b> <span class="pill ' + (t.enabled ? 'ok' : 'off') + '">' + (t.enabled ? '启用' : '停用') + '</span>' +
      (t.running ? ' <span class="pill err">运行中</span>' : '') + '</div>' +
      '<div class="sv-sub">' + escapeHtml(sched) + ' · ' + escapeHtml(last) + '</div>' +
      '<div class="sv-sub"><code>' + escapeHtml(t.command) + '</code></div>' +
      (t.last_output ? '<pre class="sv-pre" style="margin-top:6px;max-height:120px">' + escapeHtml(t.last_output) + '</pre>' : '') +
      '</div><div class="sys-actions" style="margin:0;flex:none">' +
      '<button class="btn ghost sm" data-cron="run" data-id="' + escapeHtml(t.id) + '">运行</button>' +
      '<button class="btn ghost sm" data-cron="toggle" data-id="' + escapeHtml(t.id) + '">' + (t.enabled ? '停用' : '启用') + '</button>' +
      '<button class="btn ghost danger sm" data-cron="delete" data-id="' + escapeHtml(t.id) + '">删除</button>' +
      '</div></div>';
  }).join('') || '<p class="sys-note">还没有计划任务。</p>';
  return '<section class="sys-card"><div class="sys-card-head">计划任务<span class="pill off">' + (tasks || []).length + ' 个</span></div>' +
    '<div class="sv-row"><div class="grow">' +
    '<div class="sys-actions" style="align-items:center;margin:0">' +
    '<input class="sys-input" id="svCronName" placeholder="任务名，如 每天备份" style="max-width:150px">' +
    '<input class="sys-input" id="svCronCmd" placeholder="命令，如 echo hello" style="flex:1;min-width:180px">' +
    '</div>' +
    '<div class="sys-actions" style="align-items:center;margin:8px 0 0">' +
    '<select class="sys-input" id="svCronType" style="max-width:110px"><option value="interval">每隔</option><option value="daily">每天</option></select>' +
    '<input class="sys-input" id="svCronInterval" type="number" min="1" value="60" style="max-width:90px" title="分钟">' +
    '<span class="sv-sub" id="svCronUnit">分钟</span>' +
    '<input class="sys-input" id="svCronDaily" type="time" value="03:00" style="max-width:120px;display:none">' +
    '<button class="btn primary" id="svCronAdd">添加任务</button>' +
    '</div>' +
    '<p class="sys-note">没有 cron 环境，计划任务由云盘服务内置调度：每隔 N 分钟或每天某时刻执行 bash 命令；服务停着的时候不会跑。命令在云盘目录执行，最多 600 秒，输出保留最后 4000 字符。</p>' +
    '</div></div>' + rows + '</section>';
}
function renderServerLogs(sd) {
  const logs = sd.logs || [];
  const opts = logs.map((l) => '<option value="' + escapeHtml(l.name) + '"' + (l.name === state.serverLogName ? ' selected' : '') + (l.exists ? '' : ' disabled') + '>' + escapeHtml(l.label || l.name) + ' (' + escapeHtml(l.name) + ')' + (l.exists ? ' · ' + fmtSize(l.size) : ' · 无') + '</option>').join('');
  const log = sd.log || null;
  const text = log ? ((log.lines || []).join('\n') || '（空）') : '（选择日志文件）';
  return '<section class="sys-card"><div class="sys-card-head">日志中心<span class="pill off">' + logs.filter((l) => l.exists).length + ' 个文件</span></div>' +
    '<div class="sv-cmdrow"><select class="sys-input" id="svLogFile" style="max-width:300px">' + opts + '</select>' +
    '<button class="btn" id="svLogRefresh">刷新</button></div>' +
    '<p class="sys-note">' + (log ? ('最后 ' + (log.lines || []).length + ' 行' + (log.truncated ? '（文件较大，只读了尾部）' : '')) : '') + '</p>' +
    '<pre class="sv-pre" id="svLogOut">' + escapeHtml(text) + '</pre></section>';
}
function renderServerServices(sv) {
  if (!sv) return '<div class="sys-card"><div class="sys-loading">正在读取服务状态…</div></div>';
  const cloud = sv.cloud || {}, daemon = sv.daemon || {}, tun = sv.tunnel || {};
  const tunOn = tun.state === 'running';
  const tunCls = tunOn ? 'on' : (tun.state === 'error' ? 'err' : 'off');
  const dav = 'http://' + location.hostname + ':' + (cloud.port || 8899) + '/webdav';
  return '<section class="sys-card"><div class="sys-card-head">服务管理<span class="pill ok">云盘运行中</span></div>' +
    '<div class="sv-row"><div class="grow"><div><span class="sv-dot on"></span><b>云盘服务</b> · v' + escapeHtml(cloud.version || '') + '</div>' +
      '<div class="sv-sub">端口 ' + (cloud.port || '—') + ' · 已运行 ' + fmtUptime(cloud.uptime) + ' · 目录 ' + escapeHtml(cloud.root || '') + '</div></div>' +
      '<div class="sys-actions" style="margin:0;flex:none"><button class="btn ghost sm" id="svRestart">重启云盘</button><button class="btn ghost danger sm" id="svStop">停止云盘</button></div></div>' +
    '<div class="sv-row"><div class="grow"><div><span class="sv-dot ' + (daemon.running ? 'on' : 'off') + '"></span><b>守护进程</b> · ' + (daemon.running ? ('运行中 PID ' + daemon.pid) : '未运行') + '</div>' +
      '<div class="sv-sub">开机自启：' + (daemon.autostart ? '已开启' : '未开启') + '（守护进程需要它才会常驻）</div></div>' +
      '<div class="sys-actions" style="margin:0;flex:none"><button class="btn ghost sm" id="svDaemonStart"' + (daemon.running || !daemon.autostart ? ' disabled' : '') + '>启动</button><button class="btn ghost sm" id="svDaemonStop"' + (daemon.running ? '' : ' disabled') + '>停止</button>' +
      '<button class="btn ghost sm" id="svAutoToggle">' + (daemon.autostart ? '关自启' : '开自启') + '</button></div></div>' +
    '<div class="sv-row"><div class="grow"><div><span class="sv-dot ' + tunCls + '"></span><b>内网穿透</b> · ' + escapeHtml(tun.state || '—') + (tunOn && tun.url ? ' · ' + escapeHtml(tun.url) : '') + '</div>' +
      '<div class="sv-sub">' + (tunOn ? '公网地址已就绪' : escapeHtml(tun.error || '未开启')) + '</div></div>' +
      '<div class="sys-actions" style="margin:0;flex:none"><button class="btn ghost sm" id="svTunnelStart"' + (tunOn ? ' disabled' : '') + '>启动</button><button class="btn ghost sm" id="svTunnelStop"' + (tunOn ? '' : ' disabled') + '>停止</button></div></div>' +
    '<p class="sys-note">WebDAV 地址：' + escapeHtml(dav) + '；「重启云盘」需要守护进程在跑，否则会用后台小助手帮你重新拉起来（几秒后恢复）。</p></section>';
}
function renderServerComponents(list) {
  const rows = (list || []).map((c) => {
    const pill = c.installed ? '<span class="pill ok">已安装</span>' : (c.installing ? '<span class="pill err">安装中…</span>' : '<span class="pill off">未安装</span>');
    const btn = c.installed ? '' : ('<button class="btn primary sm" data-comp="' + escapeHtml(c.id) + '"' + (c.installing ? ' disabled' : '') + '>' + (c.installing ? '安装中…' : '一键安装') + '</button>');
    return '<div class="sv-row"><div class="grow"><div><b>' + escapeHtml(c.name) + '</b> ' + pill + ' <span class="sv-sub">（' + escapeHtml(c.bin) + ' · apt 包 ' + escapeHtml(c.pkg) + '）</span></div>' +
      '<div class="sv-sub">' + escapeHtml(c.desc) + (c.installed && c.version ? ' · ' + escapeHtml(c.version) : '') + '</div>' +
      (c.install_output ? '<pre class="sv-pre" style="margin-top:6px;max-height:140px">' + escapeHtml(c.install_output) + '</pre>' : '') +
      '</div><div class="sys-actions" style="margin:0;flex:none">' + btn + '</div></div>';
  }).join('') || '<p class="sys-note">没有可安装的组件。</p>';
  return '<section class="sys-card"><div class="sys-card-head">组件商店<span class="pill off">apt 一键装</span></div>' +
    rows + '<p class="sys-note">安装用系统 apt-get（需要网络，可能要等几十秒到几分钟）；装完后离线下载 BT、解压 7z/rar 等马上可用。这是手机上的 proot Ubuntu，装的包只影响这个环境。</p></section>';
}
function renderServerPorts(ports) {
  const rows = (ports || []).map((p) => '<div class="sv-row"><div class="grow"><div><span class="sv-dot ' + (p.open ? 'on' : 'off') + '"></span><b>' + escapeHtml(p.label || p.key) + '</b> · 端口 ' + p.port + '</div>' +
    '<div class="sv-sub">' + (p.open ? '监听中' : '未监听') + '</div></div></div>').join('') || '<p class="sys-note">没有端口数据。</p>';
  return '<section class="sys-card"><div class="sys-card-head">端口 / 连接<span class="pill off">' + (ports || []).length + ' 个</span></div>' +
    rows +
    '<div class="sv-cmdrow" style="margin-top:8px"><input class="sys-input" id="svPortProbe" type="number" min="1" max="65535" placeholder="探测自定义端口，如 8899" value="' + escapeHtml(state.serverPortProbe || '') + '"><button class="btn" id="svPortGo">探测</button></div>' +
    '<p class="sys-note">当前环境（proot）里 ss/netlink 权限受限读不到完整端口表，所以这里显示常见服务端口的探测结果（127.0.0.1 连接测试），也可以手动探测任意端口。</p></section>';
}
function bindServerActions(p, tab) {
  const post = async (path, body, okMsg) => {
    try {
      const j = await api(path, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
      if (okMsg) toast(okMsg, 'ok');
      return j;
    } catch (e) { toast(e.message, 'err'); return null; }
  };
  if (tab === 'monitor') {
    const btn = $('svRefresh');
    if (btn) btn.onclick = async () => { await refreshServerData(); renderServerView(); };
  } else if (tab === 'terminal') {
    const run = async () => {
      const inp = $('svTermIn');
      if (!inp || state.termBusy) return;
      const cmd = inp.value.trim();
      if (!cmd) return;
      state.termBusy = true;
      state.termOut = (state.termOut || '') + '$ ' + cmd + '\n';
      const out = $('svTermOut');
      if (out) { out.textContent = state.termOut + '运行中…'; out.scrollTop = out.scrollHeight; }
      inp.value = '';
      try {
        const j = await api(API + '/server/terminal', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ command: cmd }) });
        const output = j.output || '';
        state.termOut += output;
        if (output && !output.endsWith('\n')) state.termOut += '\n';
        if (j.code !== 0) state.termOut += '[退出码 ' + j.code + ' · ' + (j.ms || 0) + 'ms]\n';
      } catch (e) {
        state.termOut += '[错误] ' + e.message + '\n';
      }
      state.termBusy = false;
      renderServerView();
      const ni = $('svTermIn'); if (ni) ni.focus();
      const o2 = $('svTermOut'); if (o2) o2.scrollTop = o2.scrollHeight;
    };
    const btn = $('svTermRun'); if (btn) btn.onclick = run;
    const inp = $('svTermIn');
    if (inp) inp.addEventListener('keydown', (ev) => { if (ev.key === 'Enter') { ev.preventDefault(); run(); } });
    p.querySelectorAll('[data-svcmd]').forEach((chip) => {
      chip.onclick = async () => { const i = $('svTermIn'); if (i) i.value = chip.getAttribute('data-svcmd'); await run(); };
    });
    const o = $('svTermOut'); if (o) o.scrollTop = o.scrollHeight;
  } else if (tab === 'cron') {
    const typeSel = $('svCronType'), intervalIn = $('svCronInterval'), dailyIn = $('svCronDaily'), unit = $('svCronUnit');
    if (typeSel && intervalIn && dailyIn) {
      const sync = () => {
        const daily = typeSel.value === 'daily';
        dailyIn.style.display = daily ? '' : 'none';
        intervalIn.style.display = daily ? 'none' : '';
        if (unit) unit.style.display = daily ? 'none' : '';
      };
      typeSel.onchange = sync; sync();
    }
    const addBtn = $('svCronAdd');
    if (addBtn) addBtn.onclick = async () => {
      const name = ($('svCronName') || {}).value || '';
      const command = ($('svCronCmd') || {}).value || '';
      const type = ($('svCronType') || {}).value || 'interval';
      const interval = Number(($('svCronInterval') || {}).value || 60);
      const daily = ($('svCronDaily') || {}).value || '03:00';
      if (!command.trim()) { toast('请输入命令', 'err'); return; }
      const j = await post(API + '/server/cron', { action: 'create', name, command, schedule_type: type, interval_minutes: interval, daily_at: daily, enabled: true }, '已添加计划任务');
      if (j) { await refreshServerData(); renderServerView(); }
    };
    p.querySelectorAll('[data-cron]').forEach((btn) => {
      btn.onclick = async () => {
        const action = btn.getAttribute('data-cron');
        const id = btn.getAttribute('data-id');
        if (action === 'delete') {
          const ok = await dialogConfirm({ title: '删除计划任务？', message: '删除后不会再自动运行。', okText: '删除', danger: true });
          if (!ok) return;
          const j = await post(API + '/server/cron', { action: 'delete', id }, '已删除');
          if (j) { await refreshServerData(); renderServerView(); }
        } else if (action === 'run') {
          const j = await post(API + '/server/cron', { action: 'run', id }, '已开始运行');
          if (j) setTimeout(async () => { if (state.view === 'server' && state.serverTab === 'cron') { await refreshServerData(); renderServerView(); } }, 1200);
        } else if (action === 'toggle') {
          const task = ((state.serverData || {}).tasks || []).find((t) => t.id === id) || {};
          const j = await post(API + '/server/cron', { action: 'toggle', id, enabled: !task.enabled }, task.enabled ? '已停用' : '已启用');
          if (j) { await refreshServerData(); renderServerView(); }
        }
      };
    });
  } else if (tab === 'logs') {
    const sel = $('svLogFile');
    if (sel) sel.onchange = async () => { state.serverLogName = sel.value; await refreshServerData(); renderServerView(); };
    const btn = $('svLogRefresh'); if (btn) btn.onclick = async () => { await refreshServerData(); renderServerView(); };
  } else if (tab === 'services') {
    const restart = $('svRestart');
    if (restart) restart.onclick = async () => {
      const ok = await dialogConfirm({ title: '重启云盘服务？', message: '页面会断几秒，服务自动恢复后会自动刷新。', okText: '重启' });
      if (!ok) return;
      const j = await post(API + '/server/service', { action: 'restart_server' });
      if (j) { toast(j.message || '正在重启…', 'ok'); waitServerReload(30); }
    };
    const stop = $('svStop');
    if (stop) stop.onclick = async () => {
      const ok = await dialogConfirm({ title: '停止云盘服务？', message: '停止后网页就打不开了，需要用 App 插件或终端重新启动。', okText: '停止', danger: true });
      if (!ok) return;
      await post(API + '/server/service', { action: 'stop_server' });
      toast('已停止云盘服务', 'ok');
    };
    const bindSvc = (id, action, okMsg) => {
      const b = $(id); if (!b) return;
      b.onclick = async () => { const j = await post(API + '/server/service', { action }, okMsg); if (j) { await refreshServerData(); renderServerView(); } };
    };
    bindSvc('svDaemonStart', 'daemon_start', '守护进程已启动');
    bindSvc('svDaemonStop', 'daemon_stop', '守护进程已停止');
    bindSvc('svTunnelStart', 'tunnel_start', '正在启动内网穿透…');
    bindSvc('svTunnelStop', 'tunnel_stop', '已停止内网穿透');
    const auto = $('svAutoToggle');
    if (auto) auto.onclick = async () => {
      const cur = ((state.serverData || {}).services || {}).daemon || {};
      const action = cur.autostart ? 'autostart_off' : 'autostart_on';
      const j = await post(API + '/server/service', { action }, action === 'autostart_on' ? '已开启开机自启' : '已关闭开机自启');
      if (j) { await refreshServerData(); renderServerView(); }
    };
  } else if (tab === 'components') {
    p.querySelectorAll('[data-comp]').forEach((btn) => {
      btn.onclick = async () => {
        const j = await post(API + '/server/component', { name: btn.getAttribute('data-comp') }, '已开始安装，完成后会自动刷新');
        if (j) { await refreshServerData(); renderServerView(); }
      };
    });
  } else if (tab === 'ports') {
    const go = $('svPortGo');
    if (go) go.onclick = async () => {
      state.serverPortProbe = (($('svPortProbe') || {}).value || '').trim();
      await refreshServerData(); renderServerView();
    };
  }
}

/* ---------------- 手机备份 ---------------- */
const BACKUP_TYPE_NAMES = { image: '图片', video: '视频', file: '文件', apk: 'APK', data: '数据' };
async function refreshBackup() {
  try {
    state.backupData = (await api(API + '/backup')).backup;
  } catch (e) {
    state.backupData = null;
    toast(e.message, 'err');
  }
  try {
    state.guestData = (await api(API + '/backup/guests')).guests || [];
  } catch (e) { state.guestData = state.guestData || []; }
  return state.backupData;
}
function startBackupPoll() {
  if (state.backupTimer) return;
  const snapshot = (b) => JSON.stringify(b ? {
    r: b.running, lr: b.last_run, n: (b.snapshots || []).length,
    res: b.last_result, tot: b.total_bytes,
  } : null);
  state.backupTimer = setInterval(async () => {
    if (state.view !== 'backup') return;
    if (!$('overlay').hidden) return; // 弹窗打开时不重绘，避免打断操作
    const page = $('backupPage');
    const top = page ? page.scrollTop : 0;
    const before = snapshot(state.backupData);
    try { await refreshBackup(); } catch (e) { return; }
    if (snapshot(state.backupData) === before) return;
    renderBackupView();
    if (page) page.scrollTop = top;
  }, 6000);
}
function stopBackupPoll() {
  if (state.backupTimer) { clearInterval(state.backupTimer); state.backupTimer = null; }
}
function openView(view) {
  state.view = view;
  state.path = '';
  state.search = '';
  state.deleteMode = false;
  const si = $('searchInput');
  if (si) si.value = '';
  state.selected.clear();
  try { history.replaceState(null, '', '/#/' + view); } catch (e) {}
  load();
}
function fmtSnapId(id) {
  const m = /^(\d{4})(\d{2})(\d{2})_(\d{2})(\d{2})(\d{2})/.exec(String(id || ''));
  return m ? (m[1] + '-' + m[2] + '-' + m[3] + ' ' + m[4] + ':' + m[5]) : String(id || '');
}
function backupSourceRow(s, i, isData) {
  const types = (s.types || []).map((t) => BACKUP_TYPE_NAMES[t] || t).join(' / ');
  return '<div class="bp-src">' +
    '<label><input type="checkbox" class="bp-src-on"' + (s.enabled ? ' checked' : '') + '> ' + escapeHtml(s.label || s.id) + '</label>' +
    '<input class="sys-input bp-src-path" value="' + escapeHtml(s.paths || '') + '" placeholder="' + (isData ? '导出文件所在目录，多个用 ; 分隔' : '来源目录，多个用 ; 分隔') + '">' +
    '<select class="sys-input bp-src-depth">' + [0, 1, 2, 3, 4].map((d) =>
      '<option value="' + d + '"' + (Number(s.max_depth) === d ? ' selected' : '') + '>' + (d ? ('深度 ' + d) : '不限深度') + '</option>').join('') + '</select>' +
    '<span class="bp-src-types">' + escapeHtml(types) + '</span>' +
    '<button class="btn ghost danger sm" data-del-src="' + (isData ? 'data' : 'file') + '" data-idx="' + i + '">移除</button>' +
    '</div>';
}
function renderBackupView() {
  const p = $('backupPage');
  if (!p) return;
  const b = state.backupData;
  if (!b) { p.innerHTML = '<div class="sys-loading">正在读取备份状态…</div>'; return; }
  const pillCls = b.running ? 'err' : (b.enabled ? 'ok' : 'off');
  const pillTxt = b.running ? '备份中…' : (b.enabled ? '自动备份已开' : '自动备份未开');
  const lastText = b.last_run ? fmtTime(b.last_run) : '还没备份过';
  const srcRows = (b.sources || []).map((s, i) => backupSourceRow(s, i, false)).join('');
  const dataRows = (b.data_sources || []).map((s, i) => backupSourceRow(s, i, true)).join('');
  const snaps = b.snapshots || [];
  const snapRows = snaps.length ? snaps.map((s) => {
    const sub = s.files + ' 个文件 · 内容 ' + fmtSize(s.content_bytes || s.bytes)
      + ' · 本次新增 ' + fmtSize(s.stored_bytes || 0)
      + (s.data ? (' · 数据 ' + s.data + ' 个') : '');
    return '<div class="bp-snap">' +
      '<div class="bp-snap-main"><span class="bp-snap-date">' + escapeHtml(fmtSnapId(s.id)) + '</span>' +
      '<span class="bp-snap-sub">' + escapeHtml(sub) + '</span></div>' +
      '<button class="btn ghost sm" data-bact="browse" data-snap="' + escapeHtml(s.id) + '">浏览</button>' +
      '<button class="btn ghost sm" data-bact="detail" data-snap="' + escapeHtml(s.id) + '">详情</button>' +
      '<button class="btn ghost sm" data-bact="share" data-snap="' + escapeHtml(s.id) + '">分享</button>' +
      '<button class="btn ghost sm" data-bact="restore" data-snap="' + escapeHtml(s.id) + '">恢复</button>' +
      '<button class="btn ghost danger sm" data-bact="delete" data-snap="' + escapeHtml(s.id) + '">删除</button></div>';
  }).join('') : '<p class="sys-note">还没有备份记录，点上面的「立即备份」试一次。</p>';
  const hist = (b.history || []).slice(-5).reverse().map((h) =>
    '<div class="bp-hist">' + escapeHtml(fmtTime(h.at)) + ' · ' + escapeHtml(h.result || '') + '</div>').join('');
  p.innerHTML =
    '<section class="sys-card"><div class="sys-card-head">手机备份<span class="pill ' + pillCls + '">' + pillTxt + '</span></div>' +
      '<div class="sys-actions" style="align-items:center">' +
      '<input class="sys-input" id="bpDevice" placeholder="设备名（备份目录名）" value="' + escapeHtml(b.device || '') + '" style="max-width:200px">' +
      '<button class="btn primary" id="bpRun"' + (b.running ? ' disabled' : '') + '>立即备份</button>' +
      '<button class="btn" id="bpSave">保存设置</button>' +
      '<button class="btn" id="bpOpenDir">打开备份文件夹</button>' +
      '</div>' +
      '<div class="sys-kv"><span>设备名</span><b>' + escapeHtml(b.device || '') + '</b></div>' +
      '<div class="sys-kv"><span>上次备份</span><b>' + escapeHtml(lastText) + '</b></div>' +
      '<div class="sys-kv"><span>上次结果</span><span>' + escapeHtml(b.last_result || '还没跑过') + '</span></div>' +
      '<div class="sys-kv"><span>备份占用</span><b>' + fmtSize(b.total_bytes || 0) + ' · ' + snaps.length + ' 个快照</b></div>' +
      '<p class="sys-note">备份存在云盘「' + escapeHtml(b.backup_dir || '备份') + '」里，重复文件只存一份。照片视频默认来自 /sdcard/DCIM；下载目录很大，默认没开。</p>' +
    '</section>' +
    '<section class="sys-card"><div class="sys-card-head">给别人备份<span class="pill off">邀请链接</span></div>' +
      '<p class="sys-note">生成链接发给别人，他打开后能把手机里的照片/文件备份到你的云盘（存在「访客备份/」，他只能看到自己的上传，动不了你的文件）。</p>' +
      '<div class="sys-actions" style="align-items:center">' +
      '<input class="sys-input" id="guestLabel" placeholder="对方设备名，如 妈妈的手机" style="max-width:170px">' +
      '<select class="sys-input" id="guestHours" style="max-width:110px">' +
      [['1','1 天'],['7','7 天'],['30','30 天'],['0','永久']].map(([v,t]) => '<option value="'+v+'">'+t+'</option>').join('') + '</select>' +
      '<input class="sys-input" id="guestPwd" placeholder="提取码（可不填）" style="max-width:150px">' +
      '<button class="btn primary" id="guestCreate">生成邀请链接</button></div>' +
      '<div id="guestList">' + ((state.guestData || []).map((g) => {
        const exp = g.expires_at ? fmtTime(g.expires_at) : '永久有效';
        return '<div class="bp-snap"><div class="bp-snap-main"><span class="bp-snap-date">' + escapeHtml(g.label || '访客手机') + '</span>' +
          '<span class="bp-snap-sub">已备份 ' + (g.uploads || 0) + ' 个文件 · 共 ' + fmtSize(g.stored_bytes || 0) + ' · ' + escapeHtml(exp) +
          (g.has_password ? ' · 有提取码' : '') + '</span></div>' +
          '<button class="btn ghost sm" data-gcopy="' + escapeHtml(g.token) + '">复制链接</button>' +
          '<button class="btn ghost sm" data-gqr="' + escapeHtml(g.token) + '">二维码</button>' +
          '<button class="btn ghost danger sm" data-gdel="' + escapeHtml(g.token) + '">取消</button></div>';
      }).join('') || '<p class="sys-note">还没有邀请链接。</p>') + '</div>' +
    '</section>' +
    '<section class="sys-card"><div class="sys-card-head">备份内容<span class="pill off">可编辑</span></div>' +
      '<div id="bpSrcRows">' + srcRows + '</div>' +
      '<div class="sys-actions"><button class="btn ghost sm" id="bpAddSrc">+ 添加文件来源</button></div>' +
      '<div class="sys-subtitle">导出数据（联系人 / 短信 .vcf、.xml、.csv 等）</div>' +
      '<div id="bpDataRows">' + dataRows + '</div>' +
      '<div class="sys-actions"><button class="btn ghost sm" id="bpAddData">+ 添加数据来源</button></div>' +
      '<p class="sys-note">手机系统不允许直接读联系人数据库。用「联系人」App 导出 .vcf（短信可导出 .xml/.csv），放到 Download 或 Documents，这里勾选后会自动收进备份的 data/ 里。</p>' +
      '<div class="sys-actions" style="align-items:center;margin-top:8px">' +
      '<input class="sys-input" id="bpExclude" placeholder="排除关键词，如 Screenshots,.tmp" value="' + escapeHtml(b.exclude || '') + '" style="flex:1">' +
      '<select class="sys-input" id="bpKeep" style="max-width:170px">' +
      [0, 3, 5, 10].map((n) => '<option value="' + n + '"' + (Number(b.keep_snapshots) === n ? ' selected' : '') + '>'
        + (n ? ('保留最近 ' + n + ' 份') : '保留全部快照') + '</option>').join('') +
      '</select></div>' +
    '</section>' +
    '<section class="sys-card"><div class="sys-card-head">自动备份<span class="pill ' + (b.enabled ? 'ok' : 'off') + '">'
      + (b.enabled ? '已开启' : '未开启') + '</span></div>' +
      '<div class="sys-actions" style="align-items:center">' +
      '<select class="sys-input" id="bpInterval" style="max-width:140px">' +
      [15, 30, 60, 180, 360, 720, 1440].map((m) => '<option value="' + m + '"'
        + (Number(b.interval_minutes) === m ? ' selected' : '') + '>' + (m >= 1440 ? (m / 1440) + ' 天' : m + ' 分钟') + '</option>').join('') +
      '</select>' +
      '<button class="btn ' + (b.enabled ? '' : 'primary') + '" id="bpToggle">' + (b.enabled ? '关闭自动备份' : '开启自动备份') + '</button>' +
      '</div>' +
      '<p class="sys-note">开启后按间隔自动备份，备份在后台进行，可以关掉网页；手机重启后需要云盘服务在运行。</p></section>' +
    '<section class="sys-card"><div class="sys-card-head">备份记录<span class="pill off">' + snaps.length + ' 份</span></div>' +
      snapRows +
      (hist ? ('<div class="sys-subtitle" style="margin-top:10px">最近记录</div>' + hist) : '') +
    '</section>';

  const runBtn = $('bpRun');
  if (runBtn) runBtn.onclick = () => backupAction('run');
  const saveBtn = $('bpSave');
  if (saveBtn) saveBtn.onclick = backupSaveSettings;
  const openDir = $('bpOpenDir');
  if (openDir) openDir.onclick = () => actionBackupBrowse(null);
  const tog = $('bpToggle');
  if (tog) tog.onclick = () => backupAction(b.enabled ? 'disable' : 'enable');
  const gCreate = $('guestCreate');
  if (gCreate) gCreate.onclick = guestCreate;
  p.querySelectorAll('[data-gcopy]').forEach((btn) => {
    btn.onclick = () => copyGuestLink(btn.getAttribute('data-gcopy'));
  });
  p.querySelectorAll('[data-gqr]').forEach((btn) => {
    btn.onclick = async () => {
      const bases = await backupShareBases();
      showQrDialog('扫码开始备份', (bases.public || bases.lan) + '/u/' + btn.getAttribute('data-gqr'));
    };
  });
  p.querySelectorAll('[data-gdel]').forEach((btn) => {
    btn.onclick = async () => {
      try {
        await api(API + '/backup/guest', { method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ action: 'delete', token: btn.getAttribute('data-gdel') }) });
        toast('已取消这个邀请链接', 'ok');
        await refreshBackup();
        renderBackupView();
      } catch (e) { toast(e.message, 'err'); }
    };
  });
  const addSrc = $('bpAddSrc');
  if (addSrc) addSrc.onclick = () => {
    if (!state.backupData) return;
    (state.backupData.sources = state.backupData.sources || []).push({ id: 'src' + Date.now(), label: '新来源', paths: '/sdcard/', types: ['image', 'video'], max_depth: 0, enabled: true });
    renderBackupView();
  };
  const addData = $('bpAddData');
  if (addData) addData.onclick = () => {
    if (!state.backupData) return;
    (state.backupData.data_sources = state.backupData.data_sources || []).push({ id: 'data' + Date.now(), label: '新数据来源', paths: '/sdcard/', types: ['data'], max_depth: 2, enabled: true });
    renderBackupView();
  };
  p.querySelectorAll('[data-bact]').forEach((btn) => {
    btn.onclick = () => {
      const act = btn.getAttribute('data-bact');
      const sid = btn.getAttribute('data-snap');
      if (act === 'browse') actionBackupBrowse(sid);
      else if (act === 'detail') actionBackupDetail(sid);
      else if (act === 'restore') actionBackupRestore(sid);
      else if (act === 'delete') actionBackupDelete(sid);
      else if (act === 'share') actionBackupShare(sid);
    };
  });
  p.querySelectorAll('[data-del-src]').forEach((btn) => {
    btn.onclick = () => {
      const isData = btn.getAttribute('data-del-src') === 'data';
      const idx = Number(btn.getAttribute('data-idx'));
      const list = isData ? state.backupData.data_sources : state.backupData.sources;
      if (list && idx >= 0 && idx < list.length) { list.splice(idx, 1); renderBackupView(); }
    };
  });
}
async function backupAction(action) {
  try {
    const j = await api(API + '/backup/settings', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ action }),
    });
    state.backupData = j.backup;
    if (action === 'run') {
      toast(state.backupData.started ? '已开始备份，稍等一会…' : (state.backupData.error || '备份正在进行中'), state.backupData.started ? 'ok' : 'err');
    } else {
      toast(action === 'enable' ? '已开启自动备份' : '已关闭自动备份', 'ok');
    }
    renderBackupView();
  } catch (e) { toast(e.message, 'err'); }
}
async function backupSaveSettings() {
  const b = state.backupData;
  const p = $('backupPage');
  if (!b || !p) return;
  const collect = (containerId, arr) => {
    const out = [];
    p.querySelectorAll('#' + containerId + ' .bp-src').forEach((row, i) => {
      const base = arr[i] || {};
      out.push({
        id: base.id || ('src' + i),
        label: base.label || ('来源 ' + (i + 1)),
        types: base.types || ['image', 'video'],
        enabled: row.querySelector('.bp-src-on').checked,
        paths: row.querySelector('.bp-src-path').value.trim(),
        max_depth: Number(row.querySelector('.bp-src-depth').value || 0),
      });
    });
    return out;
  };
  try {
    const fields = {
      action: 'save',
      device: ($('bpDevice') || {}).value ? $('bpDevice').value.trim() : (b.device || ''),
      sources: collect('bpSrcRows', b.sources || []),
      data_sources: collect('bpDataRows', b.data_sources || []),
      exclude: ($('bpExclude') || {}).value ? $('bpExclude').value.trim() : (b.exclude || ''),
      keep_snapshots: Number(($('bpKeep') || {}).value || 0),
      interval_minutes: Number(($('bpInterval') || {}).value || b.interval_minutes || 720),
    };
    state.backupData = (await api(API + '/backup/settings', {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(fields),
    })).backup;
    renderBackupView();
    toast('备份设置已保存', 'ok');
  } catch (e) { toast(e.message, 'err'); }
}
function actionBackupBrowse(sid, prefix) {
  if (!sid) {
    const b = state.backupData || {};
    state.view = 'all';
    state.path = b.backup_dir || ('备份/' + (b.device || '我的手机'));
    state.search = '';
    try { history.replaceState(null, '', '/#/' + encodeURIComponent(state.path)); } catch (e) {}
    load();
    return;
  }
  prefix = prefix || '';
  let q;
  try {
    q = api(API + '/backup/browse?id=' + encodeURIComponent(sid) + '&path=' + encodeURIComponent(prefix));
  } catch (e) { toast(e.message, 'err'); return; }
  q.then((j) => {
    const data = j.browse || {};
    const entries = data.entries || [];
    const crumbs = ['全部'].concat(prefix ? prefix.split('/') : []);
    const crumbHtml = crumbs.map((c, i) => {
      const target = crumbs.slice(1, i + 1).join('/');
      return i === crumbs.length - 1
        ? '<b>' + escapeHtml(c) + '</b>'
        : '<a href="#" class="bp-crumb" data-prefix="' + escapeHtml(target) + '">' + escapeHtml(c) + '</a>';
    }).join(' / ');
    const rows = entries.map((e) => {
      const full = (prefix ? prefix + '/' : '') + e.name;
      if (e.is_dir) {
        return '<div class="bp-brow" data-dir="' + escapeHtml(full) + '">' +
          '<span class="bp-brow-name">📁 ' + escapeHtml(e.name) + '</span>' +
          '<span class="bp-brow-sub">' + (e.count || 0) + ' 项</span></div>';
      }
      return '<div class="bp-brow"><span class="bp-brow-name">📄 ' + escapeHtml(e.name) + '</span>' +
        '<span class="bp-brow-sub">' + fmtSize(e.size || 0) + '</span>' +
        '<a class="bp-brow-dl" href="' + API + '/backup/file?id=' + encodeURIComponent(sid) + '&rel=' + encodeURIComponent(e.rel) + '">下载</a></div>';
    }).join('') || '<p class="sys-note">这个目录是空的</p>';
    const dlg = $('dialog');
    dlg.innerHTML = '<h3>备份内容</h3>' +
      '<p>' + escapeHtml(fmtSnapId(sid)) + ' · ' + (data.total || 0) + ' 个文件 · ' + crumbHtml + '</p>' +
      '<div class="bp-browse">' + rows + '</div>' +
      '<div class="dialog-actions"><button class="btn" id="dlgClose">关闭</button></div>';
    $('overlay').hidden = false;
    $('dlgClose').onclick = closeDialog;
    dlg.querySelectorAll('.bp-crumb').forEach((a) => {
      a.onclick = (ev) => { ev.preventDefault(); actionBackupBrowse(sid, a.getAttribute('data-prefix') || ''); };
    });
    dlg.querySelectorAll('[data-dir]').forEach((row) => {
      row.onclick = () => actionBackupBrowse(sid, row.getAttribute('data-dir'));
    });
  }).catch((e) => toast(e.message, 'err'));
}
async function actionBackupDetail(sid) {
  try {
    const m = (await api(API + '/backup/snapshot?id=' + encodeURIComponent(sid))).manifest;
    const stats = m.stats || {};
    const rows = (m.files || []).slice(0, 12).map((f) =>
      '<div class="share-result"><span>' + escapeHtml(String(f.rel || '').replace(/^files\//, '')) + '</span><b>' + fmtSize(f.size) + '</b></div>').join('');
    const more = (m.files || []).length > 12 ? ('<p class="sys-note">…共 ' + m.files.length + ' 个文件</p>') : '';
    const d = $('dialog');
    d.innerHTML =
      '<h3>备份详情</h3>' +
      '<p>' + escapeHtml(fmtSnapId(m.snapshot)) + ' · 设备「' + escapeHtml(m.device || '') + '」</p>' +
      '<div class="sys-kv"><span>文件</span><b>' + (stats.files || 0) + ' 个 · 新增 ' + (stats.copied || 0) + ' · 共 ' + fmtSize(stats.bytes || 0) + '</b></div>' +
      (stats.data ? ('<div class="sys-kv"><span>数据文件</span><b>' + stats.data + ' 个</b></div>') : '') +
      rows + more +
      '<div class="dialog-actions"><button class="btn primary" id="dlgClose">关闭</button></div>';
    $('overlay').hidden = false;
    $('dlgClose').onclick = closeDialog;
  } catch (e) { toast(e.message, 'err'); }
}
async function actionBackupRestore(sid) {
  const now = new Date();
  const pad2 = (n) => String(n).padStart(2, '0');
  const def = '/sdcard/恢复_' + now.getFullYear() + pad2(now.getMonth() + 1) + pad2(now.getDate())
    + '_' + pad2(now.getHours()) + pad2(now.getMinutes());
  const dest = await dialogInput({
    title: '恢复到手机',
    message: '会把这次备份里的文件复制到手机上的指定目录（不存在会自动创建）。',
    placeholder: '/sdcard/恢复_20261203_2200',
    value: def,
    okText: '开始恢复',
  });
  if (!dest) return;
  try {
    const j = await api(API + '/backup/restore', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ snapshot: sid, dest }),
    });
    const r = j.restore || {};
    toast('已恢复 ' + (r.restored || 0) + ' 个文件到 ' + (r.dest || dest), 'ok');
  } catch (e) { toast(e.message, 'err'); }
}
async function guestCreate() {
  const label = ($('guestLabel') || {}).value || '';
  const hours = Number(($('guestHours') || {}).value || 0);
  const password = ($('guestPwd') || {}).value || '';
  try {
    const j = await api(API + '/backup/guest', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ label, hours, password }),
    });
    toast('邀请链接已生成', 'ok');
    await refreshBackup();
    renderBackupView();
    copyGuestLink(j.guest.token);
  } catch (e) { toast(e.message, 'err'); }
}
async function copyGuestLink(token) {
  const bases = await backupShareBases();
  const base = bases.public || bases.lan;
  const url = base + '/u/' + token;
  const label = bases.public ? '邀请链接已复制（公网）' : '邀请链接已复制（局域网，需同一个 WiFi）';
  try {
    await navigator.clipboard.writeText(url);
    toast(label, 'ok');
  } catch (e) {
    toast('复制失败，链接：' + url, 'err');
  }
}
function showQrDialog(title, text) {
  let img = '';
  try {
    if (typeof qrcode !== 'function') throw new Error('no lib');
    const q = qrcode(0, 'M');
    q.addData(text);
    q.make();
    img = '<img class="qr-img" alt="二维码" src="' + q.createDataURL(6, 2) + '">';
  } catch (e) {
    img = '<p class="sys-note">二维码生成失败</p>';
  }
  const d = $('dialog');
  d.innerHTML = '<h3>' + escapeHtml(title) + '</h3>' + img +
    '<input type="text" readonly value="' + escapeHtml(text) + '">' +
    '<div class="dialog-actions"><button class="btn primary" id="qrClose">关闭</button></div>';
  $('overlay').hidden = false;
  $('qrClose').onclick = closeDialog;
}
async function backupShareBases() {
  const out = { lan: location.origin, public: '' };
  try {
    const j = await api(API + '/system');
    const sys = j.system || {};
    const addrs = Array.isArray(sys.addresses) ? sys.addresses : [];
    const lan = addrs.find((a) => a && a.kind === 'lan' && a.ip);
    if (lan) out.lan = 'http://' + lan.ip + ':' + (sys.port || 8899);
    const tun = sys.tunnel || {};
    if (tun.state === 'running' && tun.url) out.public = String(tun.url).replace(/\/+$/, '');
  } catch (e) { /* 用当前地址 */ }
  return out;
}
async function actionBackupShare(sid) {
  let shares = [];
  try {
    shares = (await api(API + '/backup/shares')).shares || [];
  } catch (e) { shares = []; }
  const rows = shares.length ? shares.map((x) => {
    const exp = x.expires_at ? fmtTime(x.expires_at) : '永久有效';
    return '<div class="share-result"><span>' + escapeHtml(fmtSnapId(x.snapshot)) + ' · ' + escapeHtml(exp)
      + (x.has_password ? ' · 有提取码' : '') + '</span><b>'
      + '<button class="btn ghost danger sm" data-bsdel="' + escapeHtml(x.token) + '">取消</button></b></div>';
  }).join('') : '<p class="sys-note">还没有备份分享链接。</p>';
  const d = $('dialog');
  d.innerHTML =
    '<h3>分享这份备份</h3>' +
    '<p>拿到链接的人不用登录，能看这份备份里的文件并下载，但不能修改你的云盘。</p>' +
    '<div class="sys-actions" style="align-items:center">' +
    '<select class="sys-input" id="bsHours" style="max-width:130px">' +
    [['1', '1 天'], ['7', '7 天'], ['30', '30 天'], ['0', '永久']].map(([v, t]) => '<option value="' + v + '">' + t + '</option>').join('') + '</select>' +
    '<input class="sys-input" id="bsPwd" placeholder="提取码（可不填）" maxlength="20" style="max-width:160px">' +
    '<select class="sys-input" id="bsMax" style="max-width:140px">' +
    [['0', '不限次数'], ['1', '1 次'], ['3', '3 次'], ['5', '5 次']].map(([v, t]) => '<option value="' + v + '">' + t + '</option>').join('') + '</select>' +
    '</div>' +
    '<div class="dialog-actions"><button class="btn" id="dlgCancel">关闭</button>' +
    '<button class="btn primary" id="bsCreate">生成链接</button></div>' +
    '<div class="sys-subtitle" style="margin-top:6px">已有的备份分享</div>' + rows;
  $('overlay').hidden = false;
  $('dlgCancel').onclick = closeDialog;
  $('bsCreate').onclick = () => backupShareCreate(sid);
  d.querySelectorAll('[data-bsdel]').forEach((btn) => {
    btn.onclick = async () => {
      try {
        await api(API + '/backup/share', { method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ action: 'delete', token: btn.getAttribute('data-bsdel') }) });
        toast('已取消这个备份分享', 'ok');
        actionBackupShare(sid);
      } catch (e) { toast(e.message, 'err'); }
    };
  });
}
async function backupShareCreate(sid) {
  const hours = Number(($('bsHours') || {}).value || 0);
  const password = ($('bsPwd') || {}).value || '';
  const maxDownloads = Number(($('bsMax') || {}).value || 0);
  try {
    const j = await api(API + '/backup/share', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ snapshot: sid, hours, password, max_downloads: maxDownloads }),
    });
    const token = j.share.token;
    const bases = await backupShareBases();
    const lanUrl = bases.lan + '/b/' + token;
    const pubUrl = bases.public ? bases.public + '/b/' + token : '';
    const codeText = password ? ('提取码：' + password) : '';
    const payload = (u) => u + (codeText ? (String.fromCharCode(10) + codeText) : '');
    const d = $('dialog');
    d.innerHTML =
      '<h3>备份分享已生成</h3>' +
      '<p>' + (hours ? ('有效期 ' + hours + ' 天') : '永久有效') + ' · ' + (maxDownloads ? (maxDownloads + ' 次下载') : '不限次数') + '</p>' +
      (password ? '<div class="share-result"><span>提取码</span><b>' + escapeHtml(password) + '</b></div>' : '') +
      '<div class="share-label">局域网（同一个 WiFi）</div>' +
      '<input type="text" id="bsUrlLan" readonly value="' + escapeHtml(lanUrl) + '">' +
      (pubUrl ? ('<div class="share-label">公网（发给外面的人）</div>' +
        '<input type="text" id="bsUrlPub" readonly value="' + escapeHtml(pubUrl) + '">') : '') +
      '<div class="dialog-actions">' +
      (pubUrl ? '<button class="btn primary" id="bsCopyPub">复制公网链接</button>' : '') +
      '<button class="btn" id="bsCopyLan">复制局域网链接</button>' +
      '<button class="btn" id="bsQr">二维码</button>' +
      '<button class="btn" id="dlgClose">关闭</button></div>' +
      (pubUrl ? '<p class="sys-note">公网地址重启服务后会变，旧链接会失效。</p>' : '');
    $('overlay').hidden = false;
    const copy = async (text, label) => {
      try { await navigator.clipboard.writeText(text); toast(label + '已复制', 'ok'); }
      catch (e) { toast('复制失败，请手动复制', 'err'); }
    };
    $('dlgClose').onclick = closeDialog;
    $('bsCopyLan').onclick = () => copy(payload(lanUrl), '局域网链接');
    $('bsQr').onclick = () => showQrDialog('扫码浏览备份', pubUrl || lanUrl);
    if (pubUrl) $('bsCopyPub').onclick = () => copy(payload(pubUrl), '公网链接');
  } catch (e) { toast(e.message, 'err'); }
}
async function actionBackupDelete(sid) {
  const ok = await dialogConfirm({
    title: '删除这次备份？',
    message: '备份快照里的文件会被删除；如果内容在其它快照里还有，不会影响那些。',
    okText: '删除',
    danger: true,
  });
  if (!ok) return;
  try {
    const j = await api(API + '/backup/settings', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ action: 'delete', snapshot: sid }),
    });
    state.backupData = j.backup;
    renderBackupView();
    toast('已删除这次备份', 'ok');
  } catch (e) { toast(e.message, 'err'); }
}

/* ---------------- 系统设置 ---------------- */
async function refreshSystem() {
  const j = await api(API + '/system');
  state.system = j.system;
  try { state.usersData = await api(API + '/users'); } catch (e) { state.usersData = null; }
  try { state.photoData = (await api(API + '/photo')).photo; } catch (e) { state.photoData = null; }
  try { state.backupData = (await api(API + '/backup')).backup; } catch (e) { /* 备份接口不可用时不影响系统页 */ }
  try { state.appearance = (await api(API + '/appearance')).appearance; } catch (e) {}
  return state.system;
}
function startSysPoll() {
  if (state.sysTimer) return;
  state.sysTimer = setInterval(async () => {
    if (state.view !== 'system' || state.sysHoldPoll) return;
    try {
      await refreshSystem();
      renderSystemCards();
      renderStatus();
    } catch (e) { /* 轮询失败先忽略，下一轮再试 */ }
  }, 4000);
}
function stopSysPoll() {
  if (state.sysTimer) {
    clearInterval(state.sysTimer);
    state.sysTimer = null;
  }
}
function fmtDuration(s) {
  s = Math.max(0, Math.floor(s || 0));
  const d = Math.floor(s / 86400), h = Math.floor((s % 86400) / 3600);
  const m = Math.floor((s % 3600) / 60), sec = s % 60;
  if (d) return d + ' 天 ' + h + ' 小时';
  if (h) return h + ' 小时 ' + m + ' 分';
  if (m) return m + ' 分 ' + sec + ' 秒';
  return sec + ' 秒';
}
function renderSystemView() {
  if (!state.system) {
    $('sysPage').innerHTML = '<div class="sys-loading">正在读取系统状态…</div>';
    return;
  }
  renderSystemCards();
}
function renderSystemCards() {
  const sys = state.system;
  if (!sys) return;
  const p = $('sysPage');
  const appCur = state.appearance || {};
  const appPick = {
    theme: state.newTheme || appCur.theme || 'default',
    density: state.newDensity || appCur.density || 'normal',
    color: (state.newColor || appCur.color || '#2563eb').toLowerCase(),
    icon: state.newIcon || appCur.icon || 'cloud',
  };
  const auto = sys.autostart || {};
  const tun = sys.tunnel || {};
  const authInfo = sys.auth || {};
  const usersInfo = state.usersData || { users: [], multi_user: false, admin_password: false };
  const photoInfo = state.photoData || {};
  const trashDays = Number(sys.trash_days || 0);
  const trashChoices = [0, 7, 30, 90];
  if (trashDays > 0 && !trashChoices.includes(trashDays)) trashChoices.push(trashDays);
  trashChoices.sort((a, b) => a - b);
  const trashOpts = trashChoices.map((d) => '<option value="' + d + '"' +
    (trashDays === d ? ' selected' : '') + '>' + (d ? ('保留 ' + d + ' 天') : '关闭自动清理') + '</option>').join('');
  const lan = (sys.addresses || []).find((a) => a.kind === 'lan');
  let davShown, davReal;
  if (lan) {
    davShown = 'http://' + lan.ip_display + ':' + sys.port + '/webdav';
    davReal = 'http://' + lan.ip + ':' + sys.port + '/webdav';
  } else if (location.hostname === '127.0.0.1' || location.hostname === 'localhost') {
    davShown = 'http://127.0.0.1:' + sys.port + '/webdav';
    davReal = davShown;
  } else {
    davShown = 'http://' + location.hostname + ':' + sys.port + '/webdav';
    davReal = davShown;
  }
  const tunRunning = tun.state === 'running';
  const tunErr = tun.state === 'error';
  const addrRows = (sys.addresses || []).map((a) => {
    const url = 'http://' + a.ip + ':' + sys.port;
    const shown = 'http://' + (a.ip_display || a.ip) + ':' + sys.port;
    const kind = a.kind === 'lan' ? '局域网' : (a.kind === 'mobile' ? '流量网（外网进不来）' : '网络');
    return '<div class="sys-addr"><span class="addr-if">' + escapeHtml(a.iface) + '</span>' +
      '<span class="addr-kind">' + kind + '</span>' +
      '<code>' + escapeHtml(shown) + '</code>' +
      '<button class="btn small" data-copy="' + escapeHtml(url) + '" title="复制真实地址">复制</button></div>';
  }).join('');
  let tunnelHtml = '';
  if (tunRunning) {
    tunnelHtml =
      '<div class="sys-kv"><span>公网地址</span><code class="tunnel-url">' + escapeHtml(tun.url) + '</code></div>' +
      '<p class="sys-note">把这个 https 链接发给朋友，在外面也能打开你的云盘。重启服务后地址会变。</p>' +
      '<div class="sys-actions"><button class="btn" data-copy="' + escapeHtml(tun.url) + '">复制公网链接</button>' +
      '<button class="btn" id="btnTunnelStop">关闭穿透</button></div>';
  } else if (tun.state === 'starting') {
    tunnelHtml =
      '<p class="sys-note">' + escapeHtml(tun.stage || '正在启动…') +
      '<br>首次使用会先下载 cloudflared（约 40MB），网慢的话要等几分钟，页面会自动刷新。</p>' +
      '<div class="sys-actions"><button class="btn" id="btnTunnelStop">取消</button>' +
      '<button class="btn" id="btnSysRefresh">刷新状态</button></div>';
  } else {
    tunnelHtml =
      '<p class="sys-note">用 Cloudflare 免费快速隧道（trycloudflare.com），<b>不用注册账号</b>，也不需要公网 IP。开启后给你一个 https 公网地址，外面的人也能访问。</p>' +
      '<p class="sys-note warn">⚠️ 穿透后就是公网可访问了，建议先给云盘加访问密码，也别放敏感文件。</p>' +
      (tunErr ? '<div class="sys-error">' + escapeHtml(tun.error || '启动失败') + '</div>' : '') +
      '<div class="sys-actions"><button class="btn primary" id="btnTunnelStart">开启内网穿透</button>' +
      '<button class="btn" id="btnSysRefresh">刷新状态</button></div>';
  }
  const sysTabs = [['overview','概览'],['network','网络'],['account','账号'],['apps','应用']];
  const tabsHtml = '<div class="sys-tabs">' + sysTabs.map(([k, l]) => '<button class="sys-tab' + (state.sysTab === k ? ' active' : '') + '" data-sys-tab="' + k + '">' + l + '</button>').join('') + '</div>';
  p.innerHTML = tabsHtml + '<div class="sys-grid">' +
    '<section class="sys-card" data-group="overview"><div class="sys-card-head">服务概览<span class="pill ok">运行中</span></div>' +
      '<div class="sys-kv"><span>云盘名称</span><b id="sysNameVal">' + escapeHtml(sys.name || '我的云盘') + '</b></div>' +
      '<div class="sys-kv"><span>版本</span><b>v' + escapeHtml(sys.version) + '</b></div>' +
      '<div class="sys-kv"><span>运行时长</span><b>' + escapeHtml(fmtDuration(sys.uptime)) + '</b></div>' +
      '<div class="sys-kv"><span>存储目录</span><code>' + escapeHtml(sys.root) + '</code></div>' +
      '<div class="sys-kv"><span>监听端口</span><b>' + sys.port + '</b></div>' +
      '<div class="sys-subtitle">访问地址</div><div class="sys-addrs">' +
      (addrRows || '<div class="sys-empty">没检测到可用的网络地址</div>') + '</div>' +
      '<div class="sys-actions"><button class="btn" id="btnSysRefresh">刷新状态</button>' +
      '<button class="btn" id="btnRenameCloud">修改名称</button>' +
      '<button class="btn" id="btnChangeRoot">更换存储目录</button></div>' +
    '</section>' +
    '<section class="sys-card" data-group="overview"><div class="sys-card-head">开机自启<span class="pill ' + (auto.enabled ? 'ok' : 'off') + '">' +
      (auto.enabled ? '已开启' : '未开启') + '</span></div>' +
      '<div class="sys-kv"><span>Shell 钩子</span><b>' + (auto.hook_installed ? '已安装' : '未安装') + '</b></div>' +
      '<div class="sys-kv"><span>守护进程</span><b>' + (auto.daemon_running ? '运行中' : '未运行') + '</b></div>' +
      '<p class="sys-note">开启后会在 <code>~/.profile</code>、<code>~/.bashrc</code> 放一个启动钩子：DSH 环境里一开终端 / 登录 shell，就自动把云盘和守护进程拉起来；服务挂了守护进程 10 秒内重启它。Android 真·开机还需要在系统设置里允许 DSH App 自启动。</p>' +
      '<div class="sys-actions"><button class="btn ' + (auto.enabled ? '' : 'primary') + '" id="btnAutoToggle">' +
      (auto.enabled ? '关闭开机自启' : '开启开机自启') + '</button></div>' +
    '</section>' +
    '<section class="sys-card" data-group="network"><div class="sys-card-head">内网穿透<span class="pill ' +
      (tunRunning ? 'ok' : (tunErr ? 'err' : 'off')) + '">' +
      (tunRunning ? '已连接' : (tun.state === 'starting' ? '启动中…' : (tunErr ? '出错' : '未开启'))) +
      '</span></div>' + tunnelHtml + '</section>' +
    '<section class="sys-card" data-group="account"><div class="sys-card-head">访问密码<span class="pill ' +
      (authInfo.enabled ? 'ok' : 'off') + '">' + (authInfo.enabled ? '已开启' : '未开启') + '</span></div>' +
      '<div class="sys-kv"><span>登录保护</span><b>' +
      (authInfo.enabled ? '浏览器 / WebDAV 都需要密码' : '当前免密访问') + '</b></div>' +
      '<p class="sys-note">公网穿透时建议开启。开启后打开云盘、WebDAV 都要先输入密码；修改或关闭也在这里操作。</p>' +
      '<div class="sys-actions"><button class="btn ' + (authInfo.enabled ? '' : 'primary') + '" id="btnSetPwd">' +
      (authInfo.enabled ? '修改密码' : '设置访问密码') + '</button>' +
      (authInfo.enabled ? '<button class="btn" id="btnRemovePwd">关闭密码</button>' : '') +
      '</div></section>' +
    '<section class="sys-card" data-group="network"><div class="sys-card-head">WebDAV<span class="pill off">网络驱动器</span></div>' +
      '<div class="sys-kv"><span>地址</span><code>' + escapeHtml(davShown) + '</code></div>' +
      '<p class="sys-note">电脑 / 手机文件管理器可以把这地址加为 WebDAV 网络驱动器，像本地文件夹一样读写云盘。' +
      'Windows 映射前需要允许 HTTP 基本认证（见 README 说明），macOS / 安卓文件管理器直接加即可。</p>' +
      '<div class="sys-actions"><button class="btn" data-copy="' + escapeHtml(davReal) + '">复制 WebDAV 地址</button></div>' +
      '</section>' +
    '<section class="sys-card" data-group="account"><div class="sys-card-head">多用户<span class="pill ' +
      (usersInfo.multi_user ? 'ok' : 'off') + '">' + (usersInfo.multi_user ? '已开启' : '未开启') + '</span></div>' +
      '<div class="sys-kv"><span>管理员密码</span><b>' +
      (usersInfo.admin_password ? '已设置' : '未设置（请先设置访问密码）') + '</b></div>' +
      renderUserRows(usersInfo) +
      '<p class="sys-note">普通用户登录后只看得到自己的目录，可设只读。管理员用用户名 <code>admin</code> + 访问密码登录，能管理全部文件。</p>' +
      '<div class="sys-actions"><button class="btn primary" id="btnAddUser">添加用户</button></div>' +
      '</section>' +
    '<section class="sys-card" data-group="apps"><div class="sys-card-head">重复文件清理<span class="pill off">按内容扫描</span></div>' +
      '<p class="sys-note">扫描云盘里内容完全相同的文件（按大小 + SHA1）；多余的可以移到回收站，可还原。</p>' +
      '<div class="sys-actions"><button class="btn" id="btnDuplicates">扫描重复文件</button></div></section>' +
    '<section class="sys-card" data-group="apps"><div class="sys-card-head">回收站自动清理<span class="pill ' +
      (trashDays > 0 ? 'ok' : 'off') + '">' + (trashDays > 0 ? ('超过 ' + trashDays + ' 天自动删') : '已关闭') + '</span></div>' +
      '<div class="sys-kv"><span>保留规则</span><select class="sys-input" id="selTrashDays" style="max-width:220px">' + trashOpts + '</select></div>' +
      '<p class="sys-note">开启后，回收站里删除超过保留天数的文件会被自动彻底删除，无法恢复。默认关闭，管理员可随时调整。</p>' +
      '<div class="sys-actions"><button class="btn primary" id="btnSaveTrash">保存清理规则</button></div></section>' +
    '<section class="sys-card" data-group="apps"><div class="sys-card-head">手机备份<span class="pill ' +
      ((state.backupData || {}).running ? 'err' : ((state.backupData || {}).enabled ? 'ok' : 'off')) + '">' +
      ((state.backupData || {}).running ? '备份中' : ((state.backupData || {}).enabled ? '已开启' : '未开启')) + '</span></div>' +
      '<div class="sys-kv"><span>上次结果</span><span>' + escapeHtml(((state.backupData || {}).last_result) || '还没跑过') + '</span></div>' +
      '<div class="sys-kv"><span>备份内容</span><b>照片 / 视频 · 文档 · 安装包 · 联系人导出</b></div>' +
      '<p class="sys-note">按「设备名 + 时间」存快照，重复文件按 SHA1 秒传；可手动或定时备份，也能一键恢复到手机。</p>' +
      '<div class="sys-actions"><button class="btn primary" id="btnOpenBackup">打开手机备份</button></div></section>' +
    '<section class="sys-card" data-group="apps"><div class="sys-card-head">云盘整盘备份<span class="pill off">ZIP · 管理员</span></div>' +
      '<p class="sys-note">导出云盘里的全部文件，以及名称/外观配置（不含回收站、历史版本、分享与收藏记录）。恢复会先校验备份包，再把同名文件覆盖恢复，并保留回滚副本；云盘里多出来的文件不会被删除。</p>' +
      '<div class="sys-actions"><button class="btn primary" id="btnCloudBackupExport">导出备份</button>' +
      '<button class="btn" id="btnCloudBackupImport">导入恢复</button>' +
      '<input type="file" id="cloudBackupFile" accept=".zip,application/zip" hidden></div></section>' +
    '<section class="sys-card" data-group="apps"><div class="sys-card-head">外观 / 美化包<span class="pill off">美化包 / 尺寸 / 颜色 / 图标</span></div>' +
      '<div class="sys-subtitle">美化包</div><div class="theme-row" id="themeRow">' +
      Object.entries(THEME_PACKS).map(([k, v]) =>
        '<button class="theme-chip' + (appPick.theme === k ? ' active' : '') + '" data-theme-pick="' + k + '">' + escapeHtml(v.name) + '</button>').join('') +
      '</div>' +
      '<div class="sys-subtitle">界面尺寸</div><div class="theme-row" id="densityRow">' +
      '<button class="theme-chip' + (appPick.density === 'normal' ? ' active' : '') + '" data-density-pick="normal">标准</button>' +
      '<button class="theme-chip' + (appPick.density === 'compact' ? ' active' : '') + '" data-density-pick="compact">紧凑</button>' +
      '</div>' +
      '<div class="sys-subtitle">主题色</div><div class="color-row" id="colorRow">' +
      ['#2563eb', '#0ea5e9', '#10b981', '#f59e0b', '#ef4444', '#8b5cf6', '#14b8a6', '#f43f5e'].map((c) =>
        '<button class="color-dot' + (appPick.color === c ? ' active' : '') + '" data-color="' + c + '" style="background:' + c + '"></button>').join('') +
      '<input class="sys-input" id="customColor" placeholder="#RRGGBB" maxlength="7" style="max-width:110px;flex:none" value="' + escapeHtml(appPick.color) + '">' +
      '</div>' +
      '<div class="sys-subtitle">图标</div><div class="icon-row" id="iconRow">' +
      ['cloud', 'folder', 'star', 'heart', 'bolt', 'moon'].map((k) =>
        '<button class="icon-choice' + (appPick.icon === k ? ' active' : '') + '" data-icon="' + k + '"><svg><use href="#i-' + k + '"/></svg></button>').join('') +
      '</div>' +
      '<div class="sys-actions"><button class="btn primary" id="btnSaveAppearance">保存外观</button></div></section>' +
    '<section class="sys-card" data-group="apps"><div class="sys-card-head">手机入口<span class="pill off">两种方式</span></div>' +
      '<div class="sys-kv"><span>方式一</span><b>添加到手机桌面（PWA）</b></div>' +
      '<div class="sys-actions"><button class="btn primary" id="btnPwaInstall">安装到桌面</button></div>' +
      '<div class="sys-kv"><span>方式二</span><b>DSH App 内插件入口（已安装）</b></div>' +
      '<p class="sys-note">App 输入框上方会出现「云盘」状态条，点开可看状态、复制地址、公网打开；加号面板里也有「云盘」。没出现的话去 App 的「引擎」页重启一次引擎。</p>' +
      '</section>' +
    '</div>';

  p.querySelectorAll('[data-copy]').forEach((btn) => {
    btn.onclick = () => copyText(btn.getAttribute('data-copy'));
  });
  const refreshBtn = $('btnSysRefresh');
  if (refreshBtn) refreshBtn.onclick = async () => {
    try { await refreshSystem(); renderSystemCards(); } catch (e) { toast(e.message, 'err'); }
  };
  const autoBtn = $('btnAutoToggle');
  if (autoBtn) autoBtn.onclick = async () => {
    autoBtn.disabled = true;
    try {
      await api(API + '/system/autostart', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ enabled: !auto.enabled }),
      });
      await refreshSystem();
      renderSystemCards();
      toast(auto.enabled ? '已关闭开机自启' : '已开启开机自启', 'ok');
    } catch (e) { toast(e.message, 'err'); autoBtn.disabled = false; }
  };
  const startBtn = $('btnTunnelStart');
  if (startBtn) startBtn.onclick = async () => {
    try {
      await api(API + '/tunnel', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ action: 'start' }),
      });
      await refreshSystem();
      renderSystemCards();
      toast('正在启动内网穿透…', 'ok');
    } catch (e) { toast(e.message, 'err'); }
  };
  const stopBtn = $('btnTunnelStop');
  if (stopBtn) stopBtn.onclick = async () => {
    try {
      await api(API + '/tunnel', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ action: 'stop' }),
      });
      await refreshSystem();
      renderSystemCards();
      toast('已关闭内网穿透', 'ok');
    } catch (e) { toast(e.message, 'err'); }
  };
  const setPwdBtn = $('btnSetPwd');
  if (setPwdBtn) setPwdBtn.onclick = () => actionSetPassword(!!authInfo.enabled);
  const rmPwdBtn = $('btnRemovePwd');
  if (rmPwdBtn) rmPwdBtn.onclick = actionRemovePassword;
  const addUserBtn = $('btnAddUser');
  if (addUserBtn) addUserBtn.onclick = actionAddUser;
  p.querySelectorAll('[data-del-user]').forEach((btn) => {
    btn.onclick = () => actionDeleteUser(btn.getAttribute('data-del-user'));
  });
  p.querySelectorAll('[data-edit-user]').forEach((btn) => {
    btn.onclick = () => actionEditUser(btn.getAttribute('data-edit-user'));
  });
  const renameBtn = $('btnRenameCloud');
  if (renameBtn) renameBtn.onclick = actionRenameCloud;
  const rootBtn = $('btnChangeRoot');
  if (rootBtn) rootBtn.onclick = actionChangeRoot;
  const openBackupBtn = $('btnOpenBackup');
  if (openBackupBtn) openBackupBtn.onclick = () => openView('backup');
  const cloudExportBtn = $('btnCloudBackupExport');
  if (cloudExportBtn) cloudExportBtn.onclick = () => { window.location.href = API + '/cloud/backup/export'; };
  const cloudImportBtn = $('btnCloudBackupImport');
  const cloudBackupFile = $('cloudBackupFile');
  if (cloudImportBtn && cloudBackupFile) {
    cloudImportBtn.onclick = () => {
      state.sysHoldPoll = true;
      cloudBackupFile.click();
    };
    cloudBackupFile.addEventListener('cancel', () => { state.sysHoldPoll = false; });
    cloudBackupFile.onchange = async (e) => {
      const f = e.target.files && e.target.files[0];
      e.target.value = '';
      if (!f) { state.sysHoldPoll = false; return; }
      state.sysHoldPoll = true;
      const ok = await dialogConfirm({
        title: '恢复云盘备份？',
        message: '将把备份里的文件恢复到云盘，同名文件会被覆盖（不会删除云盘里多出来的文件）。\n\n备份包：' + f.name + '（' + fmtSize(f.size) + '）',
        okText: '开始恢复', danger: true,
      });
      if (!ok) { state.sysHoldPoll = false; return; }
      toast('正在上传并恢复备份…', 'ok');
      try {
        const r = await fetch(API + '/cloud/backup/import', {
          method: 'POST',
          headers: { 'Content-Type': 'application/zip' },
          body: f,
        });
        let j = null;
        try { j = await r.json(); } catch (err) { j = null; }
        if (r.status === 401) { showLogin(); throw new Error('需要密码登录'); }
        if (!r.ok || !j || !j.ok) throw new Error((j && j.error) || ('恢复失败（' + r.status + '）'));
        toast('恢复完成：' + j.files + ' 个文件', 'ok');
        setTimeout(() => window.location.reload(), 700);
      } catch (err) {
        state.sysHoldPoll = false;
        toast(err.message, 'err');
      }
    };
  }
  const dupBtn = $('btnDuplicates');
  if (dupBtn) dupBtn.onclick = actionDuplicates;
  const saveTrashBtn = $('btnSaveTrash');
  if (saveTrashBtn) saveTrashBtn.onclick = async () => {
    const sel = $('selTrashDays');
    const days = Number(sel ? sel.value : 0) || 0;
    if (days > 0) {
      const ok = await dialogConfirm({
        title: '开启回收站自动清理？',
        message: '删除超过 ' + days + ' 天的回收站文件会被永久删除，无法恢复。',
        okText: '开启', danger: true,
      });
      if (!ok) return;
    }
    try {
      await api(API + '/system/trash', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ days }),
      });
      await refreshSystem();
      renderSystemCards();
      toast(days > 0 ? ('已开启，超过 ' + days + ' 天自动清理') : '已关闭自动清理', 'ok');
    } catch (e) { toast(e.message, 'err'); }
  };
  p.querySelectorAll('[data-sys-tab]').forEach((b) => {
    b.onclick = () => {
      state.sysTab = b.getAttribute('data-sys-tab');
      localStorage.setItem('hc_systab', state.sysTab);
      renderSystemCards();
    };
  });
  applySysTab();
  const pwaBtn = $('btnPwaInstall');
  if (pwaBtn) pwaBtn.onclick = () => installPwa();
  syncAppearanceControls();
}

function trayStage(items) {
  let added = 0;
  (items || []).forEach((it) => {
    if (!it || !it.path) return;
    if (!state.tray.some((x) => x.path === it.path)) {
      state.tray.unshift({
        path: it.path,
        name: it.name || String(it.path).split('/').pop(),
        is_dir: !!it.is_dir,
        from: it.from || '',
      });
      added++;
    }
  });
  if (added) {
    state.trayCollapsed = false;
    toast('已暂存 ' + added + ' 项到拖拽小窗（点右下角小窗打开）', 'ok');
  }
  renderTray();
}
function trayStageFromPaths(paths) {
  const items = (paths || []).map((p) => {
    const e = state.entries.find((x) => x._path === p);
    if (e) return { path: e._path, name: e.name, is_dir: !!e.is_dir, from: e._dir || '' };
    const t = state.tray.find((x) => x.path === p);
    if (t) return t;
    const idx = p.lastIndexOf('/');
    return { path: p, name: idx >= 0 ? p.slice(idx + 1) : p, is_dir: false,
             from: idx >= 0 ? p.slice(0, idx) : '' };
  });
  trayStage(items);
}
function actionStageTray(item) {
  const paths = state.selected.has(item._path) && state.selected.size > 1 ? [...state.selected] : [item._path];
  trayStageFromPaths(paths);
}
async function actionTrayRelease() {
  const paths = state.traySelected.size ? [...state.traySelected] : state.tray.map((x) => x.path);
  if (!paths.length) { toast('小窗里没有文件', 'err'); return; }
  if (state.view !== 'all' || state.search) {
    toast('请先进入要放到的文件夹（全部文件页）再点「放出」', 'err');
    return;
  }
  const dest = state.path || '';
  for (const p of paths) {
    const t = state.tray.find((x) => x.path === p);
    if (t && t.is_dir && (dest === p || dest.startsWith(p + '/'))) {
      toast('不能放到它自己或子文件夹里', 'err');
      return;
    }
  }
  await movePathsToFolder(paths, dest, true);
}
function renderTray() {
  const box = $('dragTray');
  const handle = $('dragTrayHandle');
  if (!box) return;
  const has = state.tray.length > 0;
  const show = state.trayDragOpen || (has && state.trayOpen);
  if (!show) {
    box.hidden = true;
    if (handle) {
      handle.hidden = !has;
      const hc = $('dragTrayHandleCount');
      if (hc) {
        hc.textContent = has ? (' · ' + state.tray.length + ' 项' +
          (state.traySelected.size ? ' / 已选 ' + state.traySelected.size : '')) : '';
      }
    }
    return;
  }
  box.hidden = false;
  if (handle) handle.hidden = true;
  box.classList.toggle('collapsed', !!state.trayCollapsed);
  const countEl = $('dragTrayCount');
  if (countEl) {
    countEl.textContent = state.tray.length ? (state.tray.length + ' 项 · 已选 ' + state.traySelected.size) : '空';
  }
  const body = $('dragTrayBody');
  if (!body) return;
  if (!state.tray.length) {
    body.innerHTML = '<div class="tray-empty">拖到这里暂存，再去找目标文件夹</div>';
    return;
  }
  const groups = new Map();
  state.tray.forEach((it) => {
    const k = it.from || '';
    if (!groups.has(k)) groups.set(k, []);
    groups.get(k).push(it);
  });
  let html = '<div class="tray-tools"><button class="tray-link" id="traySelAll">全选</button>' +
    '<button class="tray-link" id="traySelNone">取消选择</button>' +
    '<button class="tray-link tray-release" id="trayRelease" title="把选中项（未选则全部）移动到当前打开的文件夹">放出</button></div>';
  groups.forEach((items, from) => {
    html += '<div class="tray-group"><div class="tray-group-head">来自：' + escapeHtml(from || '根目录') + '</div>';
    items.forEach((it) => {
      const sel = state.traySelected.has(it.path);
      html += '<div class="tray-item' + (sel ? ' selected' : '') + '" data-tray-path="' + escapeHtml(it.path) + '" draggable="true">' +
        '<input type="checkbox" class="tray-chk" data-tray-chk="' + escapeHtml(it.path) + '"' + (sel ? ' checked' : '') + '>' +
        '<span class="tray-name">' + (it.is_dir ? '📁 ' : '📄 ') + escapeHtml(it.name) + '</span>' +
        '<button class="tray-rm" data-tray-rm="' + escapeHtml(it.path) + '" title="移出小窗">×</button></div>';
    });
    html += '</div>';
  });
  body.innerHTML = html;
  body.querySelectorAll('[data-tray-chk]').forEach((cb) => {
    cb.onchange = () => {
      const p = cb.getAttribute('data-tray-chk');
      if (cb.checked) state.traySelected.add(p); else state.traySelected.delete(p);
      renderTray();
    };
  });
  body.querySelectorAll('[data-tray-rm]').forEach((b) => {
    b.onclick = (ev) => {
      ev.stopPropagation();
      const p = b.getAttribute('data-tray-rm');
      state.tray = state.tray.filter((x) => x.path !== p);
      state.traySelected.delete(p);
      renderTray();
    };
  });
  body.querySelectorAll('.tray-item').forEach((row) => {
    row.addEventListener('click', (ev) => {
      if (ev.target.closest('button,input')) return;
      if (Date.now() < (state.trayGuardUntil || 0)) return;
      const p = row.getAttribute('data-tray-path');
      if (!p) return;
      if (state.traySelected.has(p)) state.traySelected.delete(p); else state.traySelected.add(p);
      renderTray();
    });
  });
  const all = $('traySelAll'), none = $('traySelNone'), release = $('trayRelease');
  if (all) all.onclick = () => { state.traySelected = new Set(state.tray.map((x) => x.path)); renderTray(); };
  if (none) none.onclick = () => { state.traySelected.clear(); renderTray(); };
  if (release) release.onclick = actionTrayRelease;
}

async function actionDuplicates() {
  const d = $('dialog');
  const render = async () => {
    d.innerHTML = '<h3>重复文件扫描</h3><div class="sys-loading" style="padding:16px;text-align:center">正在按内容扫描，文件多的话要等一会儿…</div>';
    $('overlay').hidden = false;
    let res;
    try {
      res = (await api(API + '/duplicates')).result;
    } catch (e) {
      d.innerHTML = '<h3>重复文件扫描</h3><p class="sys-note">' + escapeHtml(e.message) + '</p><div class="dialog-actions"><button class="btn primary" id="dlgClose">关闭</button></div>';
      $('dlgClose').onclick = closeDialog;
      return;
    }
    const groups = res.groups || [];
    const body = groups.length ? groups.map((g) => '<div class="dup-group">' +
      '<div class="dup-head">重复 ' + g.count + ' 份 · 每份 ' + fmtSize(g.size) + ' · 可省 ' + fmtSize(g.wasted) + '</div>' +
      g.files.map((f) => '<div class="dup-row"><span class="dup-path">' + escapeHtml(f.path) + '</span>' +
        '<button class="btn ghost danger sm" data-dupdel="' + escapeHtml(f.path) + '">移到回收站</button></div>').join('') +
      '</div>').join('') : '<p class="sys-note">没有发现内容完全相同的文件。</p>';
    d.innerHTML = '<h3>重复文件扫描</h3>' +
      '<p class="sys-note">共扫描 ' + (res.scanned || 0) + ' 个文件，' + (res.total_groups || 0) + ' 组重复，最多可省 ' + fmtSize(res.total_wasted || 0) + '。删除会进回收站，可还原。</p>' +
      '<div class="dup-list">' + body + '</div>' +
      '<div class="dialog-actions"><button class="btn" id="dlgAgain">重新扫描</button><button class="btn primary" id="dlgClose">关闭</button></div>';
    $('overlay').hidden = false;
    $('dlgClose').onclick = closeDialog;
    $('dlgAgain').onclick = render;
    d.querySelectorAll('[data-dupdel]').forEach((b) => {
      b.onclick = async () => {
        const p = b.getAttribute('data-dupdel');
        const ok = await dialogConfirm({ title: '把这份移到回收站？', message: p + '\n\n同一组里请至少保留一份。', okText: '移走', danger: true });
        if (!ok) { render(); return; }
        try {
          await api(API + '/delete', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ paths: [p] }) });
          toast('已移到回收站', 'ok');
          await render();
          await load();
        } catch (e) { toast(e.message, 'err'); }
      };
    });
  };
  render();
}
function applyAppearancePreview() {
  const cur = state.appearance || {};
  applyAppearance({
    color: state.newColor || cur.color || '#2563eb',
    icon: state.newIcon || cur.icon || 'cloud',
    theme: state.newTheme || cur.theme || 'default',
    density: state.newDensity || cur.density || 'normal',
  });
}
function syncAppearanceControls() {
  const colorRow = $('colorRow');
  if (colorRow) {
    colorRow.querySelectorAll('[data-color]').forEach((b) => {
      b.onclick = () => {
        colorRow.querySelectorAll('[data-color]').forEach((x) => x.classList.remove('active'));
        b.classList.add('active');
        state.newColor = b.getAttribute('data-color');
        const custom = $('customColor');
        if (custom) custom.value = state.newColor;
        applyAppearancePreview();
      };
    });
    const custom = $('customColor');
    if (custom) custom.oninput = () => { state.newColor = custom.value.trim(); };
  }
  const themeRow = $('themeRow');
  if (themeRow) {
    themeRow.querySelectorAll('[data-theme-pick]').forEach((b) => {
      b.onclick = () => {
        const k = b.getAttribute('data-theme-pick');
        themeRow.querySelectorAll('[data-theme-pick]').forEach((x) => x.classList.remove('active'));
        b.classList.add('active');
        state.newTheme = k;
        const pack = THEME_PACKS[k];
        if (pack) {
          state.newColor = pack.color;
          const cr = $('colorRow');
          if (cr) cr.querySelectorAll('[data-color]').forEach((x) => x.classList.toggle('active', x.getAttribute('data-color') === pack.color));
          const custom = $('customColor');
          if (custom) custom.value = pack.color;
        }
        applyAppearancePreview();
      };
    });
  }
  const densityRow = $('densityRow');
  if (densityRow) {
    densityRow.querySelectorAll('[data-density-pick]').forEach((b) => {
      b.onclick = () => {
        densityRow.querySelectorAll('[data-density-pick]').forEach((x) => x.classList.remove('active'));
        b.classList.add('active');
        state.newDensity = b.getAttribute('data-density-pick');
        applyAppearancePreview();
      };
    });
  }
  const iconRow = $('iconRow');
  if (iconRow) {
    iconRow.querySelectorAll('[data-icon]').forEach((b) => {
      b.onclick = () => {
        iconRow.querySelectorAll('[data-icon]').forEach((x) => x.classList.remove('active'));
        b.classList.add('active');
        state.newIcon = b.getAttribute('data-icon');
        applyAppearancePreview();
      };
    });
  }
  const saveBtn = $('btnSaveAppearance');
  if (saveBtn) saveBtn.onclick = async () => {
    const cur = state.appearance || {};
    const color = state.newColor || cur.color || '#2563eb';
    const icon = state.newIcon || cur.icon || 'cloud';
    const theme = state.newTheme || cur.theme || 'default';
    const density = state.newDensity || cur.density || 'normal';
    try {
      const j = await api(API + '/appearance', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ color, icon, theme, density }),
      });
      state.appearance = j.appearance;
      state.newColor = null;
      state.newIcon = null;
      state.newTheme = null;
      state.newDensity = null;
      applyAppearance(j.appearance);
      await refreshSystem();
      renderSystemCards();
      toast('外观已保存', 'ok');
    } catch (e) { toast(e.message, 'err'); }
  };
}

function applySysTab() {
  const p = $('sysPage');
  if (!p) return;
  p.querySelectorAll('[data-sys-tab]').forEach((b) => {
    b.classList.toggle('active', b.getAttribute('data-sys-tab') === state.sysTab);
  });
  p.querySelectorAll('.sys-card[data-group]').forEach((card) => {
    card.hidden = card.getAttribute('data-group') !== state.sysTab;
  });
}
function installPwa() {
  if (state.deferredPrompt) {
    state.deferredPrompt.prompt();
    state.deferredPrompt = null;
    return;
  }
  const d = $('dialog');
  d.innerHTML = '<h3>添加到桌面</h3><p>当前浏览器不支持一键安装，可以手动操作：</p>' +
    '<p>• 手机 Chrome / Edge：菜单 →「添加到主屏幕」<br>• 手机 Safari：分享 →「添加到主屏幕」<br>• 电脑 Chrome：地址栏右侧安装图标</p>' +
    '<div class="dialog-actions"><button class="btn primary" id="dlgOk">知道了</button></div>';
  $('overlay').hidden = false;
  $('dlgOk').onclick = closeDialog;
}

function actionRenameCloud() {
  const current = (state.system && state.system.name) || (state.ping && state.ping.name) || '我的云盘';
  const d = $('dialog');
  d.innerHTML =
    '<h3>修改云盘名称</h3>' +
    '<p>会显示在页面标题、侧栏和登录页上，1-24 个字。</p>' +
    '<input type="text" id="cloudNameInput" maxlength="24" value="' + escapeHtml(current) + '">' +
    '<div class="dialog-actions"><button class="btn" id="dlgCancel">取消</button>' +
    '<button class="btn primary" id="dlgOk">保存</button></div>';
  $('overlay').hidden = false;
  setTimeout(() => { try { $('cloudNameInput').focus(); } catch (e) {} }, 30);
  $('dlgCancel').onclick = closeDialog;
  $('dlgOk').onclick = async () => {
    const name = $('cloudNameInput').value.trim();
    if (!name) return toast('名称不能为空', 'err');
    try {
      const j = await api(API + '/system/name', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ name }),
      });
      closeDialog();
      document.title = j.name;
      const brand = document.querySelector('.brand-name');
      if (brand) brand.textContent = j.name;
      $('loginTitle').textContent = j.name;
      toast('云盘名称已修改', 'ok');
      await refreshSystem();
      renderSystemCards();
    } catch (e) { toast(e.message, 'err'); }
  };
}

function actionChangeRoot() {
  const current = (state.system && state.system.root) || '/sdcard/我的云盘';
  const d = $('dialog');
  d.innerHTML =
    '<h3>更换存储目录</h3>' +
    '<p>填云盘数据要放的绝对路径：手机存储、外接 SD 卡，或电脑共享的挂载点（如 /mnt/pc/云盘）。</p>' +
    '<input type="text" id="rootInput" value="' + escapeHtml(current) + '" placeholder="/sdcard/我的云盘">' +
    '<label class="chk-line"><input type="checkbox" id="rootConfirm"> 我知道了：原目录里的文件不会自动迁移</label>' +
    '<p class="sys-note">切换后新上传/下载的文件会进新目录；重启服务也会用新目录（开机自启读的是设置里的路径）。</p>' +
    '<div class="dialog-actions"><button class="btn" id="dlgCancel">取消</button>' +
    '<button class="btn primary" id="dlgOk">切换目录</button></div>';
  $('overlay').hidden = false;
  $('dlgCancel').onclick = closeDialog;
  $('dlgOk').onclick = async () => {
    if (!$('rootConfirm').checked) return toast('先勾选上面的提示', 'err');
    try {
      const j = await api(API + '/system/root', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ root: $('rootInput').value.trim() }),
      });
      closeDialog();
      toast('存储目录已切换到 ' + j.root, 'ok');
      await refreshSystem();
      renderSystemCards();
    } catch (e) { toast(e.message, 'err'); }
  };
}

async function actionPhotoHistory() {
  try {
    const j = await api(API + '/photo');
    const photo = j.photo || {};
    const history = (photo.history || []).slice().reverse();
    const rows = history.map((h) =>
      '<div class="stat-row"><span>' + fmtTime(h.at) + '</span>' +
      '<span class="stat-ip" style="flex:1">' + escapeHtml(h.result || '') + '</span></div>').join('');
    const d = $('dialog');
    d.innerHTML =
      '<h3>相册备份记录</h3>' +
      '<div class="sys-kv"><span>状态</span><b>' + (photo.enabled ? '已开启' : '未开启') + '</b></div>' +
      '<div class="sys-kv"><span>上次结果</span><span>' + escapeHtml(photo.last_result || '还没跑过') + '</span></div>' +
      (rows ? '<div class="stat-list" style="margin-top:12px">' + rows + '</div>' : '<p>还没有记录</p>') +
      '<p class="sys-note" style="margin-top:10px">只保留最近 30 次备份。</p>' +
      '<div class="dialog-actions"><button class="btn primary" id="dlgClose">关闭</button></div>';
    $('overlay').hidden = false;
    $('dlgClose').onclick = closeDialog;
  } catch (e) { toast(e.message, 'err'); }
}

function actionEditUser(name) {
  const users = (state.usersData && state.usersData.users) || [];
  const user = users.find((u) => u.name === name) || { name, readonly: false };
  const d = $('dialog');
  d.innerHTML =
    '<h3>编辑用户「' + escapeHtml(name) + '」</h3>' +
    '<input type="text" id="editUserName" maxlength="24" value="' + escapeHtml(name) + '" placeholder="用户名">' +
    '<input type="password" id="editUserPwd" placeholder="新密码（留空则不修改）" style="margin-top:10px">' +
    '<label class="chk-line"><input type="checkbox" id="editUserRo"' + (user.readonly ? ' checked' : '') + '> 只读账号</label>' +
    '<p class="sys-note">改名不影响目录和已登录的会话。</p>' +
    '<div class="dialog-actions"><button class="btn" id="dlgCancel">取消</button>' +
    '<button class="btn primary" id="dlgOk">保存</button></div>';
  $('overlay').hidden = false;
  $('dlgCancel').onclick = closeDialog;
  $('dlgOk').onclick = async () => {
    try {
      const j = await api(API + '/users', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          action: 'update', name,
          new_name: $('editUserName').value.trim() || name,
          password: $('editUserPwd').value || '',
          readonly: $('editUserRo').checked,
        }),
      });
      closeDialog();
      toast('用户已更新（新名称：' + j.name + '）', 'ok');
      await refreshSystem();
      renderSystemCards();
    } catch (e) { toast(e.message, 'err'); }
  };
}

function renderUserRows(usersInfo) {
  const list = usersInfo.users || [];
  if (!list.length) return '<div class="sys-note">还没有普通用户</div>';
  return '<div class="user-list">' + list.map((u) =>
    '<div class="user-row"><span class="user-name">' + escapeHtml(u.name) + '</span>' +
    '<span class="user-root">目录：' + escapeHtml(u.root) + (u.readonly ? ' · 只读' : '') + '</span>' +
    '<button class="icon-btn" data-edit-user="' + escapeHtml(u.name) + '" title="编辑用户">' +
    '<svg><use href="#i-gear"/></svg></button>' +
    '<button class="icon-btn" data-del-user="' + escapeHtml(u.name) + '" title="删除用户">' +
    '<svg><use href="#i-trash"/></svg></button></div>').join('') + '</div>';
}

function actionAddUser() {
  const d = $('dialog');
  d.innerHTML =
    '<h3>添加用户</h3>' +
    '<p>普通用户登录后只能看到自己的目录。需要先设置管理员密码（访问密码）。</p>' +
    '<input type="text" id="newUserName" placeholder="用户名">' +
    '<input type="password" id="newUserPwd" placeholder="密码（至少 4 位）" style="margin-top:10px">' +
    '<input type="text" id="newUserRoot" placeholder="目录名（留空默认用用户名）" style="margin-top:10px">' +
    '<label class="chk-line"><input type="checkbox" id="newUserRo"> 只读账号（只能看和下载）</label>' +
    '<div class="dialog-actions"><button class="btn" id="dlgCancel">取消</button>' +
    '<button class="btn primary" id="dlgOk">添加</button></div>';
  $('overlay').hidden = false;
  $('dlgCancel').onclick = closeDialog;
  $('dlgOk').onclick = async () => {
    try {
      await api(API + '/users', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          action: 'add',
          name: $('newUserName').value.trim(),
          password: $('newUserPwd').value,
          root: $('newUserRoot').value.trim(),
          readonly: $('newUserRo').checked,
        }),
      });
      closeDialog();
      toast('用户已添加', 'ok');
      await refreshSystem();
      renderSystemCards();
    } catch (e) { toast(e.message, 'err'); }
  };
}

async function actionDeleteUser(name) {
  const ok = await dialogConfirm({
    title: '删除用户「' + name + '」？',
    message: '该用户的登录会立即失效，文件会保留在对应目录里。',
    okText: '删除', danger: true,
  });
  if (!ok) return;
  try {
    await api(API + '/users', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ action: 'delete', name }),
    });
    toast('已删除用户', 'ok');
    await refreshSystem();
    renderSystemCards();
  } catch (e) { toast(e.message, 'err'); }
}

async function photoAction(action) {
  const body = { action };
  const srcEl = $('photoSrc');
  const destEl = $('photoDest');
  const intervalEl = $('photoInterval');
  if (srcEl) body.src = srcEl.value.trim();
  if (destEl) body.dest = destEl.value.trim();
  const excludeEl = $('photoExclude');
  if (excludeEl) body.exclude = excludeEl.value.trim();
  const typeMap = [['photoTypeImage', 'image'], ['photoTypeVideo', 'video'], ['photoTypeFile', 'file']];
  const types = [];
  for (const [id, key] of typeMap) {
    const el = $(id);
    if (el && el.checked) types.push(key);
  }
  if (!types.length) return toast('至少勾选一种备份类型（图片 / 视频 / 文件）', 'err');
  body.types = types;
  const delAfterEl = $('photoDeleteAfter');
  if (delAfterEl) body.delete_after = delAfterEl.checked;
  if (intervalEl) body.interval_minutes = Number(intervalEl.value);
  try {
    const j = await api(API + '/photo', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    });
    state.photoData = j.photo;
    toast(action === 'run' ? '已开始备份，稍后看结果' : '已保存', 'ok');
    await refreshSystem();
    renderSystemCards();
    if (action === 'run') {
      setTimeout(async () => {
        try { await refreshSystem(); renderSystemCards(); } catch (e) {}
      }, 5000);
    }
  } catch (e) { toast(e.message, 'err'); }
}

function actionSetPassword(hasPassword) {
  const d = $('dialog');
  d.innerHTML =
    '<h3>' + (hasPassword ? '修改访问密码' : '设置访问密码') + '</h3>' +
    '<p>至少 4 位。设置后打开云盘和 WebDAV 都要输入密码，公网访问时强烈建议开启。</p>' +
    '<input type="password" id="pwd1" placeholder="新密码">' +
    '<input type="password" id="pwd2" placeholder="再输一次" style="margin-top:10px">' +
    '<div class="dialog-actions"><button class="btn" id="dlgCancel">取消</button>' +
    '<button class="btn primary" id="dlgOk">保存</button></div>';
  $('overlay').hidden = false;
  setTimeout(() => { try { $('pwd1').focus(); } catch (e) {} }, 30);
  $('dlgCancel').onclick = closeDialog;
  $('dlgOk').onclick = async () => {
    const p1 = ($('pwd1').value || '');
    const p2 = ($('pwd2').value || '');
    if (p1.length < 4) return toast('密码至少 4 位', 'err');
    if (p1 !== p2) return toast('两次输入的密码不一致', 'err');
    try {
      await api(API + '/auth/password', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ action: 'set', password: p1 }),
      });
      closeDialog();
      toast('访问密码已设置', 'ok');
      await refreshSystem();
      renderSystemCards();
    } catch (e) { toast(e.message, 'err'); }
  };
}

async function actionRemovePassword() {
  const ok = await dialogConfirm({
    title: '关闭访问密码？',
    message: '关闭后，局域网内任何人打开地址都能直接访问云盘。',
    okText: '关闭密码', danger: true,
  });
  if (!ok) return;
  try {
    await api(API + '/auth/password', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ action: 'remove' }),
    });
    toast('已关闭访问密码', 'ok');
    await refreshSystem();
    renderSystemCards();
  } catch (e) { toast(e.message, 'err'); }
}

function renderStorage() {
  const u = state.usage || {};
  const total = u.total || 0, free = u.free || 0, used = u.used || 0;
  const barPct = total ? Math.min(100, Math.round(((total - free) / total) * 100)) : 0;
  $('storageBar').style.width = barPct + '%';
  $('storageText').textContent = '已用 ' + fmtSize(used) + ' · 剩 ' + fmtSize(free);
  const sub = $('storageSub');
  if (u.trash) sub.textContent = '云盘 ' + fmtSize(used) + ' · 回收站 ' + fmtSize(u.trash);
  else sub.textContent = '局域网内共享中';
}

function renderStatus() {
  const items = sortedEntries();
  const dirs = items.filter((e) => e.is_dir).length;
  const files = items.filter((e) => !e.is_dir);
  const bytes = files.reduce((s, e) => s + (e.size || 0), 0);
  let left = '';
  if (state.view === 'offline') {
    const t = state.tasksData || { offline: [], extract: [] };
    left = '下载任务 ' + (t.offline || []).length + ' 个 · 解压任务 ' + (t.extract || []).length + ' 个';
  } else if (state.view === 'system') {
    const sys = state.system;
    left = sys ? ('我的云盘 v' + sys.version + ' · 端口 ' + sys.port) : '系统设置';
  } else if (state.view === 'server') {
    left = '服务器面板 · 本地管理';
  } else if (state.view === 'favorites') {
    left = '收藏夹 · ' + items.length + ' 项';
  } else if (state.view === 'recent') {
    left = '最近访问 · ' + items.length + ' 项';
  } else if (state.view === 'shares') {
    left = '共 ' + items.length + ' 个分享链接';
  } else if (state.view === 'trash') {
    left = '回收站 ' + items.length + ' 项 · 占用 ' + fmtSize(bytes);
  } else {
    left = '共 ' + items.length + ' 项 · 文件夹 ' + dirs + ' · 文件 ' + files.length + ' · 共 ' + fmtSize(bytes);
    if (state.selected.size) left += ' · 已选 ' + state.selected.size + ' 项';
  }
  $('statusLeft').textContent = left;
  const hostname = location.hostname || '';
  const isTunnel = /trycloudflare\.com$/i.test(hostname);
  let hostText;
  if (isTunnel) hostText = '公网 · ' + location.host;
  else if (hostname === '127.0.0.1' || hostname === 'localhost') hostText = location.host;
  else hostText = '局域网访问（地址已打码）';
  $('statusRight').textContent = '访问地址 ' + hostText;
}

function renderToolbar() {
  const n = sortedEntries().length;
  const isShares = state.view === 'shares';
  const isSys = state.view === 'system';
  const isTasks = state.view === 'offline';
  $('countText').textContent = isSys ? '系统设置' : (isTasks ? '离线下载'
    : (state.search ? ('搜索结果 · ' + n + ' 项')
      : (isShares ? ('共 ' + n + ' 个分享链接')
        : (state.view === 'trash' ? ('回收站 · ' + n + ' 项') : ('共 ' + n + ' 项')))));
  if (state.view === 'backup') $('countText').textContent = '手机备份';
  if (state.view === 'server') $('countText').textContent = '服务器';
  if (state.view === 'favorites') $('countText').textContent = '收藏 · ' + n + ' 项';
  if (state.view === 'recent') $('countText').textContent = '最近访问 · ' + n + ' 项';
  $('btnUploadFolder').hidden = state.view !== 'all' || !!state.search || state.deleteMode || !!(state.me && state.me.readonly);
  const dragBtn = $('btnDragMode');
  if (dragBtn) {
    dragBtn.hidden = state.view !== 'all' || !!state.search || !!(state.me && state.me.readonly);
    dragBtn.classList.toggle('active-mode', !!state.dragMode);
    const dl = dragBtn.querySelector('span');
    if (dl) dl.textContent = state.dragMode ? '退出拖拽整理' : '拖拽整理';
  }
  $('btnClearTrash').hidden = state.view !== 'trash';
  const fileView = ['all', 'image', 'video', 'doc'].includes(state.view);
  const canBatch = fileView && state.entries.length > 0 && !(state.me && state.me.readonly);
  $('btnDeleteMode').hidden = !(canBatch && !state.deleteMode);
  $('btnDeleteSel').hidden = !(fileView && state.deleteMode);
  $('btnMoveSel').hidden = !(fileView && state.deleteMode);
  $('btnCopySel').hidden = !(fileView && state.deleteMode);
  $('btnCancelDelete').hidden = !(fileView && state.deleteMode);
  $('btnDeleteAll').hidden = !(fileView && state.deleteMode && state.entries.length > 0);
  const hasSel = state.selected.size > 0 && state.view === 'trash';
  $('btnRestoreSel').hidden = !hasSel;
  $('btnPurgeSel').hidden = !hasSel;
  $('btnNewFolder').hidden = state.view !== 'all' || !!state.search || !!(state.me && state.me.readonly);
  $('btnUpload').hidden = isShares || isSys || isTasks || state.view === 'backup' || state.view === 'server' || state.view === 'favorites' || state.view === 'recent' || !!(state.me && state.me.readonly);
  const chkWrap = $('checkAll').closest('.chk');
  if (chkWrap) chkWrap.hidden = isShares || isSys || isTasks || state.view === 'backup' || state.view === 'server';
  $('viewToggle').hidden = isShares || isSys || isTasks || state.view === 'backup' || state.view === 'server';
  const th = $('tableHead');
  if (th) {
    const cs = th.querySelector('.col-size');
    const ct = th.querySelector('.col-time');
    if (cs && cs.firstChild) cs.firstChild.nodeValue = isShares ? '下载次数' : '大小';
    if (ct) {
      if (ct.firstChild) ct.firstChild.nodeValue = isShares ? '有效期' : (state.view === 'image' ? '拍摄时间' : '修改时间');
      if (!isShares) ct.setAttribute('data-sort', state.view === 'image' ? 'shot' : 'mtime');
    }
  }
  document.querySelectorAll('#viewToggle .seg-item').forEach((b) => {
    b.classList.toggle('active', b.getAttribute('data-mode') === state.viewMode);
  });
  const activeSort = state.view === 'image' ? state.imageSort : state.sort;
  document.querySelectorAll('.sortable').forEach((el) => {
    el.classList.toggle('asc', el.getAttribute('data-sort') === activeSort.key && activeSort.dir === 1);
    el.classList.toggle('desc', el.getAttribute('data-sort') === activeSort.key && activeSort.dir === -1);
  });
}

/* ---------------- 导航 ---------------- */
async function navigate(path) {
  state.view = 'all';
  state.search = '';
  $('searchInput').value = '';
  state.path = path || '';
  try { history.replaceState(null, '', '/#/' + encodeURIComponent(state.path)); } catch (e) {}
  await load();
}
function goBack() {
  if (state.view !== 'all') { navigate(''); return; }
  if (!state.path) return;
  const parts = state.path.split('/');
  parts.pop();
  navigate(parts.join('/'));
}

/* ---------------- 选择 ---------------- */
function setSelection(paths) {
  state.selected = new Set(paths);
  renderList();
  renderStatus();
  renderToolbar();
}
function toggleSelect(path, on) {
  if (on) state.selected.add(path); else state.selected.delete(path);
}
function syncRowSelection() {
  const rows = $('fileList').querySelectorAll('.row');
  rows.forEach((r) => {
    const p = r.getAttribute('data-path');
    r.classList.toggle('selected', state.selected.has(p));
    const cb = r.querySelector('.chk input');
    if (cb) cb.checked = state.selected.has(p);
  });
  const all = $('fileList').querySelectorAll('.row').length;
  const cbAll = $('checkAll');
  cbAll.checked = all > 0 && state.selected.size === all;
  cbAll.indeterminate = state.selected.size > 0 && state.selected.size < all;
}

/* ---------------- 文件操作 ---------------- */
function openItem(item) {
  if (state.view === 'trash') return;
  if (item.is_dir) { navigate(item._path); return; }
  preview(item);
}
function downloadItem(item) {
  if (item.is_dir) {
    location.href = '/zip?path=' + encodeURIComponent(item._path);
  } else {
    touchRecent(item);
    location.href = downloadUrl(item._path);
  }
}
async function copyLink(item) {
  const url = location.origin + (item.is_dir ? '/zip?path=' + encodeURIComponent(item._path) : downloadUrl(item._path));
  try {
    await navigator.clipboard.writeText(url);
    toast('下载链接已复制', 'ok');
  } catch (e) {
    const ta = document.createElement('textarea');
    ta.value = url; document.body.appendChild(ta); ta.select();
    try { document.execCommand('copy'); toast('下载链接已复制', 'ok'); } catch (err) { toast('复制失败：' + url, 'err'); }
    ta.remove();
  }
}

/* ---------------- 分享 ---------------- */
async function actionShare(item) {
  const d = $('dialog');
  const options = [['24', '1 天'], ['168', '7 天'], ['720', '30 天'], ['0', '永久']];
  const autoCode = String(Math.floor(1000 + Math.random() * 9000));
  d.innerHTML =
    '<h3>分享「' + escapeHtml(item.name) + '」</h3>' +
    '<p>生成下载链接，对方不用登录就能打开；可选提取码和下载次数限制。</p>' +
    '<div class="share-label">有效期</div>' +
    '<div class="share-opts" id="shareOpts">' +
    options.map(([v, l], i) => '<button class="share-opt' + (i === 1 ? ' active' : '') + '" data-hours="' + v + '">' + l + '</button>').join('') +
    '</div>' +
    '<div class="share-label">提取码</div>' +
    '<div class="share-line"><label class="chk-line"><input type="checkbox" id="sharePwdCheck"> 需要提取码</label>' +
    '<input class="sys-input" id="sharePwdInput" maxlength="8" value="' + autoCode + '" disabled></div>' +
    '<div class="share-label">下载次数</div>' +
    '<select class="sys-input" id="shareMax" style="width:100%">' +
    '<option value="0">不限次数</option><option value="1">1 次（一次性链接）</option>' +
    '<option value="10">10 次</option><option value="100">100 次</option></select>' +
    '<div class="dialog-actions"><button class="btn" id="dlgCancel">取消</button>' +
    '<button class="btn primary" id="dlgOk">创建分享链接</button></div>';
  $('overlay').hidden = false;
  let hours = '168';
  d.querySelectorAll('.share-opt').forEach((b) => {
    b.onclick = () => {
      d.querySelectorAll('.share-opt').forEach((x) => x.classList.remove('active'));
      b.classList.add('active');
      hours = b.getAttribute('data-hours');
    };
  });
  const pwdCheck = $('sharePwdCheck');
  const pwdInput = $('sharePwdInput');
  pwdCheck.onchange = () => { pwdInput.disabled = !pwdCheck.checked; };
  $('dlgCancel').onclick = closeDialog;
  $('dlgOk').onclick = async () => {
    try {
      const password = pwdCheck.checked ? (pwdInput.value.trim() || autoCode) : '';
      const maxDownloads = Number(($('shareMax') || {}).value || 0);
      const j = await api(API + '/share', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ path: item._path, hours: Number(hours), password, max_downloads: maxDownloads }),
      });
      await showShareLink(j.share, password, maxDownloads);
    } catch (e) { toast(e.message, 'err'); }
  };
}

async function showShareLink(share, password, maxDownloads) {
  let publicBase = '';
  let lanBase = location.origin;
  try {
    const sys = await api(API + '/system');
    const system = sys.system || {};
    const tun = system.tunnel || {};
    if (tun.state === 'running' && tun.url) publicBase = String(tun.url).replace(/\/+$/, '');
    const addrs = Array.isArray(system.addresses) ? system.addresses : [];
    const lan = addrs.find((a) => a && a.kind === 'lan' && a.ip);
    if (lan) lanBase = 'http://' + lan.ip + ':' + (system.port || 8899);
  } catch (e) { /* 拿不到系统信息就用当前地址 */ }
  const localUrl = lanBase + share.url;
  const publicUrl = publicBase ? publicBase + share.url : '';
  const code = password ? ('提取码：' + password) : '';
  const copyText = async (text, label) => {
    try { await navigator.clipboard.writeText(text); toast(label + '已复制', 'ok'); }
    catch (e) { toast('复制失败，请手动复制', 'err'); }
  };
  const d = $('dialog');
  d.innerHTML =
    '<h3>分享链接已生成</h3>' +
    '<p>' + (share.expires_at ? ('有效期到 ' + fmtTime(share.expires_at)) : '永久有效') +
    (publicUrl ? ' · 发给外面的人用「公网」那条' : ' · 只有同一个 WiFi 下能打开') + '</p>' +
    (password ? '<div class="share-result"><span>提取码</span><b>' + escapeHtml(password) + '</b></div>' : '') +
    (maxDownloads ? '<div class="share-result"><span>下载次数上限</span><b>' + maxDownloads + ' 次</b></div>' : '') +
    '<div class="share-label">局域网（同一个 WiFi 的其它设备）</div>' +
    '<input type="text" id="shareUrlLocal" readonly value="' + escapeHtml(localUrl) + '">' +
    (publicUrl
      ? '<div class="share-label">公网（发给外面的人）</div>' +
        '<input type="text" id="shareUrlPublic" readonly value="' + escapeHtml(publicUrl) + '">'
      : '<p class="sys-note">要发给不在同一个 WiFi 的人：去系统设置 → 网络开启内网穿透后，再生成一次分享。</p>') +
    '<div class="dialog-actions">' +
    (publicUrl
      ? '<button class="btn primary" id="dlgCopyPublic">复制公网链接</button>'
      : '') +
    '<button class="btn" id="dlgCopyLocal">复制局域网链接</button>' +
    '<button class="btn" id="dlgQr">二维码</button>' +
    '<button class="btn" id="dlgClose">关闭</button></div>' +
    (publicUrl ? '<p class="sys-note">公网地址重启服务后会变，旧链接会失效。</p>' : '');
  $('overlay').hidden = false;
  const payload = (u) => u + (code ? (String.fromCharCode(10) + code) : '');
  const pubBtn = $('dlgCopyPublic');
  if (pubBtn) pubBtn.onclick = () => copyText(payload(publicUrl), '公网链接');
  const qrBtn = $('dlgQr');
  if (qrBtn) qrBtn.onclick = () => showQrDialog('扫码打开分享', publicUrl || localUrl);
  $('dlgCopyLocal').onclick = () => copyText(payload(localUrl), '局域网链接');
  $('dlgClose').onclick = () => { closeDialog(); load(); };
}
async function actionShareStats(share) {
  try {
    const j = await api(API + '/share/stats?token=' + encodeURIComponent(share.token));
    const st = j.stats || {};
    const daily = st.daily || [];
    const maxDay = Math.max(1, ...daily.map((d) => Math.max(d.views || 0, d.downloads || 0)));
    const trendHtml = daily.length
      ? '<div class="day-trend">' + daily.map((d) =>
        '<div class="day-col" title="' + d.date + '：访问 ' + (d.views || 0) + ' · 下载 ' + (d.downloads || 0) + '">' +
        '<div class="day-bars"><i style="height:' + Math.max(2, Math.round((d.views || 0) / maxDay * 100)) + '%"></i>' +
        '<i class="dl" style="height:' + Math.max(2, Math.round((d.downloads || 0) / maxDay * 100)) + '%"></i></div>' +
        '<span>' + String(d.date || '').slice(5) + '</span></div>').join('') + '</div>'
      : '';
    const kindText = { view: '访问', download: '下载' };
    const rows = (st.accesses || []).slice().reverse().map((a) =>
      '<div class="stat-row"><span>' + fmtTime(a.at) + '</span>' +
      '<span>' + (kindText[a.kind] || a.kind) + '</span>' +
      '<span class="stat-ip">' + escapeHtml(a.ip || '-') + '</span></div>').join('');
    const d = $('dialog');
    d.innerHTML =
      '<h3>「' + escapeHtml(share.name || '未命名') + '」访问统计</h3>' +
      '<div class="stat-sum"><div><b>' + (st.views || 0) + '</b><span>访问</span></div>' +
      '<div><b>' + (st.downloads || 0) + '</b><span>下载</span></div>' +
      '<div><b>' + (st.last_access ? fmtTime(st.last_access) : '—') + '</b><span>最近访问</span></div></div>' +
      trendHtml +
      (trendHtml ? '<p class="sys-note" style="margin:-6px 0 10px">近 14 天：<b style="color:#4f8df9">访问</b> / <b style="color:#2563eb">下载</b></p>' : '') +
      (rows ? '<div class="stat-list">' + rows + '</div>' : '<p>还没有访问记录</p>') +
      '<p class="sys-note" style="margin-top:10px">IP 只显示到网段；记录保留最近 50 条。</p>' +
      '<div class="dialog-actions"><button class="btn" id="btnExportCsv">导出 CSV</button>' +
      '<button class="btn primary" id="dlgClose">关闭</button></div>';
    $('overlay').hidden = false;
    $('dlgClose').onclick = closeDialog;
    const exportBtn = $('btnExportCsv');
    if (exportBtn) exportBtn.onclick = () => {
      window.open(API + '/share/stats/export?token=' + encodeURIComponent(share.token), '_blank');
    };
  } catch (e) { toast(e.message, 'err'); }
}

async function copyShareLink(share) {
  let base = location.origin;
  let label = '分享链接';
  try {
    const sys = await api(API + '/system');
    const system = sys.system || {};
    const tun = system.tunnel || {};
    if (tun.state === 'running' && tun.url) {
      base = String(tun.url).replace(/\/+$/, '');
      label = '公网分享链接';
    } else {
      const addrs = Array.isArray(system.addresses) ? system.addresses : [];
      const lan = addrs.find((a) => a && a.kind === 'lan' && a.ip);
      if (lan) base = 'http://' + lan.ip + ':' + (system.port || 8899);
      label = '局域网分享链接';
    }
  } catch (e) { /* 拿不到就用当前地址 */ }
  const url = base + share.url;
  try { await navigator.clipboard.writeText(url); toast(label + '已复制', 'ok'); }
  catch (e) { toast('复制失败：' + url, 'err'); }
}

async function revokeShare(share) {
  const ok = await dialogConfirm({
    title: '取消分享？',
    message: '「' + (share.name || '') + '」的分享链接会立即失效。',
    okText: '取消分享', danger: true,
  });
  if (!ok) return;
  try {
    await api(API + '/share/delete', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ token: share.token }),
    });
    toast('已取消分享', 'ok');
    await load();
  } catch (e) { toast(e.message, 'err'); }
}

/* ---------------- 对话框 ---------------- */
function closeDialog() { $('overlay').hidden = true; $('dialog').innerHTML = ''; }
function dialogInput(opts) {
  return new Promise((resolve) => {
    const d = $('dialog');
    d.innerHTML =
      '<h3>' + escapeHtml(opts.title) + '</h3>' +
      (opts.message ? '<p>' + escapeHtml(opts.message) + '</p>' : '') +
      '<input type="text" id="dlgInput" placeholder="' + escapeHtml(opts.placeholder || '') + '" value="' + escapeHtml(opts.value || '') + '">' +
      '<div class="dialog-actions"><button class="btn" id="dlgCancel">取消</button>' +
      '<button class="btn primary" id="dlgOk">' + escapeHtml(opts.okText || '确定') + '</button></div>';
    $('overlay').hidden = false;
    const input = $('dlgInput');
    input.focus();
    input.select();
    const done = (val) => { closeDialog(); resolve(val); };
    $('dlgOk').onclick = () => done(input.value.trim());
    $('dlgCancel').onclick = () => done(null);
    input.onkeydown = (e) => {
      if (e.key === 'Enter') done(input.value.trim());
      if (e.key === 'Escape') done(null);
    };
  });
}
function dialogConfirm(opts) {
  return new Promise((resolve) => {
    const d = $('dialog');
    d.innerHTML =
      '<h3>' + escapeHtml(opts.title) + '</h3>' +
      '<p>' + escapeHtml(opts.message || '') + '</p>' +
      '<div class="dialog-actions"><button class="btn" id="dlgCancel">取消</button>' +
      '<button class="btn ' + (opts.danger ? 'danger' : 'primary') + '" id="dlgOk">' + escapeHtml(opts.okText || '确定') + '</button></div>';
    $('overlay').hidden = false;
    $('dlgOk').onclick = () => { closeDialog(); resolve(true); };
    $('dlgCancel').onclick = () => { closeDialog(); resolve(false); };
    $('dlgOk').focus();
  });
}

/* ---------------- 操作动作 ---------------- */
async function actionNewFolder() {
  const name = await dialogInput({ title: '新建文件夹', placeholder: '文件夹名称', okText: '创建' });
  if (!name) return;
  try {
    await api(API + '/mkdir', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ path: state.path, name }),
    });
    toast('已创建「' + name + '」', 'ok');
    await load();
  } catch (e) { toast(e.message, 'err'); }
}
async function actionRename(item) {
  const name = await dialogInput({ title: '重命名', value: item.name, okText: '保存' });
  if (!name || name === item.name) return;
  try {
    await api(API + '/rename', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ path: item._path, name }),
    });
    toast('已重命名', 'ok');
    await load();
  } catch (e) { toast(e.message, 'err'); }
}
async function actionDeleteSelected() {
  const paths = [...state.selected];
  if (!paths.length) return toast('先勾选要删除的文件', 'err');
  const ok = await dialogConfirm({
    title: '删除选中的 ' + paths.length + ' 项？',
    message: '会移到回收站，可以在回收站还原。',
    okText: '删除', danger: true,
  });
  if (!ok) return;
  try {
    await api(API + '/delete', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ paths }),
    });
    state.selected.clear();
    state.deleteMode = false;
    toast('已移到回收站 ' + paths.length + ' 项', 'ok');
    await load();
  } catch (e) { toast(e.message, 'err'); }
}

async function movePathsToFolder(paths, dest, fromTray) {
  if (!paths || !paths.length || dest === undefined || dest === null) return;
  try {
    const j = await api(API + '/transfer', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ paths, dest, mode: 'move' }),
    });
    toast(j.count ? ('已移动 ' + j.count + ' 项到「' + (dest || '根目录') + '」') : '文件已经在目标文件夹里', 'ok');
    state.selected.clear();
    state.deleteMode = false;
    state.dirSizes = {};
    const hadTray = state.tray.some((x) => paths.includes(x.path));
    if (hadTray || fromTray) {
      state.tray = state.tray.filter((x) => !paths.includes(x.path));
      paths.forEach((p) => state.traySelected.delete(p));
      renderTray();
    }
    await load();
  } catch (e) { toast(e.message, 'err'); }
}
async function actionTransferSelected(mode) {
  const paths = [...state.selected];
  if (!paths.length) return toast('先勾选要' + (mode === 'move' ? '移动' : '复制') + '的文件或文件夹', 'err');
  await actionTransfer(paths, mode);
}
async function actionTransfer(paths, mode) {
  const verb = mode === 'move' ? '移动' : '复制';
  const dest = await dialogPickFolder({
    title: verb + '到…',
    exclude: paths,
    okText: verb + '到这里',
  });
  if (dest === null) return;
  try {
    const j = await api(API + '/transfer', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ paths, dest, mode }),
    });
    state.selected.clear();
    state.deleteMode = false;
    state.dirSizes = {};
    toast('已' + verb + ' ' + (j.count || 0) + ' 项', 'ok');
    await load();
  } catch (e) { toast(e.message, 'err'); }
}
async function dialogPickFolder(opts) {
  return new Promise((resolve) => {
    const d = $('dialog');
    let cur = '';
    const exclude = (opts.exclude || []).filter(Boolean);
    const blocked = (p) => exclude.some((x) => p === x || p.startsWith(x + '/'));
    const render = async () => {
      let j;
      try {
        j = await api(API + '/list?path=' + encodeURIComponent(cur));
      } catch (e) {
        toast(e.message, 'err');
        closeDialog();
        resolve(null);
        return;
      }
      cur = j.path || '';
      const folders = (j.entries || []).filter((e) => e.is_dir && !blocked(joinPath(cur, e.name)));
      const hereBlocked = blocked(cur);
      d.innerHTML = '<h3>' + escapeHtml(opts.title || '选择文件夹') + '</h3>' +
        '<div class="sys-kv"><span>当前位置</span><code>' + escapeHtml(cur || '/') + '</code></div>' +
        '<div class="dirpick-list">' +
          (cur ? '<button class="dirpick-row" data-goup="1">⬆ 上一级</button>' : '') +
          (folders.length ? folders.map((e) => '<button class="dirpick-row" data-dirname="' + escapeHtml(e.name) + '">📁 ' + escapeHtml(e.name) + '</button>').join('') : '<div class="dirpick-empty">没有可选子文件夹</div>') +
        '</div>' +
        (hereBlocked ? '<p class="dirpick-note">不能选被移动/复制文件夹本身，也不能选它里面的文件夹。</p>' : '') +
        '<div class="dialog-actions"><button class="btn" id="dlgCancel">取消</button>' +
        '<button class="btn primary" id="dlgOk"' + (hereBlocked ? ' disabled' : '') + '>' + escapeHtml(opts.okText || '选这里') + '</button></div>';
      d.querySelectorAll('[data-goup]').forEach((b) => {
        b.onclick = () => { cur = cur.split('/').slice(0, -1).join('/'); render(); };
      });
      d.querySelectorAll('[data-dirname]').forEach((b) => {
        b.onclick = () => { cur = joinPath(cur, b.getAttribute('data-dirname')); render(); };
      });
      $('dlgCancel').onclick = () => { closeDialog(); resolve(null); };
      const okBtn = $('dlgOk');
      okBtn.onclick = hereBlocked ? null : () => { const v = cur; closeDialog(); resolve(v); };
    };
    $('overlay').hidden = false;
    render();
  });
}

async function actionDeleteAllShown() {
  const items = sortedEntries();
  const paths = items.map((e) => e._path);
  if (!paths.length) return toast('当前列表是空的', 'err');
  const ok = await dialogConfirm({
    title: '全部删除？',
    message: '当前列表共 ' + paths.length + ' 项，会全部移到回收站（可在回收站还原）。',
    okText: '全部删除', danger: true,
  });
  if (!ok) return;
  try {
    await api(API + '/delete', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ paths }),
    });
    state.selected.clear();
    state.deleteMode = false;
    toast('已移到回收站 ' + paths.length + ' 项', 'ok');
    await load();
  } catch (e) { toast(e.message, 'err'); }
}

async function actionDelete() {
  const paths = [...state.selected];
  if (!paths.length) return;
  const names = paths.map((p) => p.split('/').pop());
  const ok = await dialogConfirm({
    title: '删除 ' + paths.length + ' 项',
    message: names.slice(0, 5).join('、') + (names.length > 5 ? ' 等' : '') + ' 会移到回收站，30 天内可还原。',
    okText: '移到回收站', danger: true,
  });
  if (!ok) return;
  try {
    await api(API + '/delete', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ paths }),
    });
    toast('已移到回收站', 'ok');
    state.selected.clear();
    await load();
  } catch (e) { toast(e.message, 'err'); }
}
async function actionRestore(item) {
  const ids = item ? [item.id] : state.entries.filter((e) => state.selected.has(e._path)).map((e) => e.id).filter(Boolean);
  if (!ids.length) return;
  try {
    await api(API + '/trash/restore', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ ids }),
    });
    toast('已还原', 'ok');
    state.selected.clear();
    await load();
  } catch (e) { toast(e.message, 'err'); }
}
async function actionEmptyTrash() {
  const ok = await dialogConfirm({
    title: '清空回收站？',
    message: '回收站里的所有文件将被彻底删除，无法恢复。',
    okText: '彻底删除', danger: true,
  });
  if (!ok) return;
  try {
    await api(API + '/trash/empty', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' });
    toast('回收站已清空', 'ok');
    await load();
  } catch (e) { toast(e.message, 'err'); }
}

/* ---------------- 右键菜单 ---------------- */
function closeCtx() { $('ctx').hidden = true; $('ctx').innerHTML = ''; }
async function openCtx(item, x, y) {
  if (!state.favLoaded) {
    try {
      const fj = await api(API + '/favorites');
      state.favPaths = new Set((fj.items || []).map((e) => e.path));
      state.favLoaded = true;
    } catch (e) { state.favPaths = state.favPaths || new Set(); }
  }
  const ctx = $('ctx');
  const isTrash = state.view === 'trash';
  let html = '';
  const itemBtn = (act, icon, label, cls) =>
    '<button data-act="' + act + '"' + (cls ? ' class="' + cls + '"' : '') + '><svg><use href="#' + icon + '"/></svg>' + label + '</button>';
  if (isTrash) {
    html += itemBtn('restore', 'i-restore', '还原');
    html += itemBtn('purge', 'i-trash', '彻底删除', 'danger');
  } else {
    html += itemBtn('open', item.is_dir ? 'i-folder' : 'i-file', item.is_dir ? '打开' : '预览');
    html += itemBtn('download', item.is_dir ? 'i-archive' : 'i-download', item.is_dir ? '下载压缩包' : '下载');
    html += itemBtn('link', 'i-link', '复制下载链接');
    html += itemBtn('share', 'i-share', '分享链接…');
    if (!item.is_dir && (item.kind === 'archive' || item.ext === 'mrpack' || item.ext === 'jar' || item.ext === 'zip' || item.ext === '7z' || item.ext === 'rar' || item.ext === 'tar' || item.ext === 'gz')) {
      html += itemBtn('extract', 'i-archive', '解压到…');
    }
    if (!item.is_dir && textExt.has(String(item.ext || '').toLowerCase())) {
      html += itemBtn('edit', 'i-code', '编辑文本');
    }
    if (!item.is_dir) html += itemBtn('versions', 'i-clock', '历史版本…');
    const fav = (state.favPaths && state.favPaths.has(item._path)) || item.favorited;
    html += itemBtn('favorite', 'i-star', fav ? '取消收藏' : '收藏');
    html += itemBtn('tray', 'i-folder', '暂存到拖拽小窗');
    html += itemBtn('move', 'i-folder', '移动到…');
    html += itemBtn('copy', 'i-file', '复制到…');
    html += '<div class="sep"></div>';
    html += itemBtn('rename', 'i-file', '重命名');
    html += itemBtn('delete', 'i-trash', '删除', 'danger');
  }
  ctx.innerHTML = html;
  ctx.style.left = Math.min(x, window.innerWidth - 190) + 'px';
  ctx.style.top = Math.max(8, Math.min(y, window.innerHeight - (isTrash ? 110 : 420))) + 'px';
  ctx.hidden = false;
  ctx.querySelectorAll('button').forEach((b) => {
    b.onclick = async () => {
      closeCtx();
      const act = b.getAttribute('data-act');
      if (act === 'open') openItem(item);
      else if (act === 'download') downloadItem(item);
      else if (act === 'link') copyLink(item);
      else if (act === 'share') actionShare(item);
      else if (act === 'extract') extractItem(item);
      else if (act === 'edit') actionEditText(item);
      else if (act === 'versions') actionVersions(item);
      else if (act === 'favorite') await actionFavorite(item);
      else if (act === 'tray') actionStageTray(item);
      else if (act === 'move' || act === 'copy') await actionTransfer([item._path], act);
      else if (act === 'rename') actionRename(item);
      else if (act === 'delete') {
        state.selected = new Set([item._path]);
        await actionDelete();
      } else if (act === 'restore') await actionRestore(item);
      else if (act === 'purge') {
        const ok = await dialogConfirm({ title: '彻底删除？', message: '「' + item.name + '」将被永久删除，无法恢复。', okText: '永久删除', danger: true });
        if (!ok) return;
        try {
          await api(API + '/trash/purge', {
            method: 'POST', headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ ids: [item.id] }),
          });
          toast('已彻底删除', 'ok');
          await load();
        } catch (e) { toast(e.message, 'err'); }
      }
    };
  });
  const close = (ev) => {
    if (!ctx.contains(ev.target)) { closeCtx(); document.removeEventListener('mousedown', close); }
  };
  setTimeout(() => document.addEventListener('mousedown', close), 0);
}

async function actionFavorite(item) {
  const fav = (state.favPaths && state.favPaths.has(item._path)) || item.favorited;
  try {
    const j = await api(API + '/favorites', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ path: item._path, action: fav ? 'remove' : 'add' }),
    });
    state.favPaths = new Set((j.favorites || []).map((e) => e.path));
    state.favLoaded = true;
    toast(j.favorited ? '已收藏' : '已取消收藏', 'ok');
    if (state.view === 'favorites') await load();
  } catch (e) { toast(e.message, 'err'); }
}
async function actionEditText(item) {
  let j;
  try {
    j = await api(API + '/text?path=' + encodeURIComponent(item._path));
  } catch (e) { toast(e.message, 'err'); return; }
  const d = $('dialog');
  d.innerHTML = '<h3>编辑文本 · ' + escapeHtml(item.name) + '</h3>' +
    '<p>UTF-8 文本，最多 2MB；保存前会自动把旧版本放进「历史版本」。</p>' +
    '<textarea class="edit-text" id="editTextArea" spellcheck="false"></textarea>' +
    '<div class="dialog-actions"><button class="btn" id="dlgCancel">取消</button><button class="btn primary" id="dlgOk">保存</button></div>';
  $('overlay').hidden = false;
  const ta = $('editTextArea');
  ta.value = (j.text && j.text.content) || '';
  $('dlgCancel').onclick = closeDialog;
  $('dlgOk').onclick = async () => {
    try {
      await api(API + '/text', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ path: item._path, content: ta.value }),
      });
      closeDialog();
      toast('已保存（旧版本可在「历史版本」里找回）', 'ok');
      await load();
    } catch (e) { toast(e.message, 'err'); }
  };
}
async function actionVersions(item) {
  let j;
  try {
    j = await api(API + '/versions?path=' + encodeURIComponent(item._path));
  } catch (e) { toast(e.message, 'err'); return; }
  const vers = j.versions || [];
  const rows = vers.map((v) => '<div class="ver-row"><div class="grow"><b>' + escapeHtml(fmtTime(v.saved_at)) + '</b>' +
    ' <span class="sv-sub">' + escapeHtml(v.reason || '保存前') + ' · ' + fmtSize(v.size || 0) + '</span>' +
    '<div class="sv-sub"><a href="/api/version/download?path=' + encodeURIComponent(item._path) +
    '&id=' + encodeURIComponent(v.id) + '">下载这个版本</a></div></div>' +
    '<button class="btn ghost sm" data-vrestore="' + escapeHtml(v.id) + '">恢复</button></div>').join('');
  const d = $('dialog');
  d.innerHTML = '<h3>历史版本 · ' + escapeHtml(item.name) + '</h3>' +
    (vers.length ? '<div class="ver-list">' + rows + '</div>'
      : '<p class="sys-note">还没有历史版本。在线编辑文本保存、或 WebDAV 覆盖文件时会自动留下旧版本（最多 20 份）。</p>') +
    '<div class="dialog-actions"><button class="btn primary" id="dlgClose">关闭</button></div>';
  $('overlay').hidden = false;
  $('dlgClose').onclick = closeDialog;
  d.querySelectorAll('[data-vrestore]').forEach((b) => {
    b.onclick = async () => {
      const ok = await dialogConfirm({ title: '恢复这个版本？', message: '当前内容会先存为一个历史版本，再恢复成选中的版本。', okText: '恢复' });
      if (!ok) { actionVersions(item); return; }
      try {
        await api(API + '/version/restore', {
          method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ path: item._path, id: b.getAttribute('data-vrestore') }),
        });
        toast('已恢复历史版本', 'ok');
        await load();
      } catch (e) { toast(e.message, 'err'); }
    };
  });
}
function touchRecent(item) {
  if (!item || item.is_dir || state.view === 'trash') return;
  api(API + '/recent', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ path: item._path }),
  }).catch(() => {});
}

/* ---------------- 预览 ---------------- */
const textExt = new Set(['txt', 'md', 'json', 'js', 'ts', 'css', 'html', 'xml', 'yml', 'yaml', 'log', 'csv', 'ini', 'cfg', 'conf', 'py', 'sh', 'bat', 'c', 'cpp', 'h', 'java', 'go', 'rs', 'sql', 'toml']);
let previewList = [];
let previewIndex = -1;
let previewAnim = 0;
let pvZoom = 1, pvPanX = 0, pvPanY = 0;
let pvStripTimer = null;
let pvStripObserver = null;
let pvRefreshZoom = null;
let pvPreloadQueue = [];
let pvPreloadSet = new Set();
let pvPreloadActive = 0;

function pumpPreviewPreload() {
  while (pvPreloadActive < 2 && pvPreloadQueue.length) {
    const src = pvPreloadQueue.shift();
    pvPreloadActive += 1;
    const im = new Image();
    const done = () => {
      pvPreloadActive = Math.max(0, pvPreloadActive - 1);
      pumpPreviewPreload();
    };
    im.onload = done;
    im.onerror = done;
    im.src = src;
  }
}
function queuePreviewPreload(it) {
  if (!it) return;
  const src = inlineUrl(it._path);
  if (pvPreloadSet.has(src)) return;
  pvPreloadSet.add(src);
  pvPreloadQueue.push(src);
  pumpPreviewPreload();
}
function clearPreviewPreload() {
  pvPreloadQueue.length = 0;
  pvPreloadSet.clear();
}

function schedulePreviewStripHide() {
  clearTimeout(pvStripTimer);
  pvStripTimer = setTimeout(() => {
    const strip = $('previewStrip');
    if (strip) strip.hidden = true;
  }, 2800);
}
function showPreviewStrip() {
  const strip = $('previewStrip');
  if (!strip) return;
  strip.hidden = false;
  schedulePreviewStripHide();
}
function hidePreviewStrip() {
  clearTimeout(pvStripTimer);
  pvStripTimer = null;
  const strip = $('previewStrip');
  if (strip) strip.hidden = true;
}
function renderPreviewStrip(imgIdxs, curIdx, list) {
  const strip = $('previewStrip');
  if (!strip) return;
  if (pvStripObserver) {
    pvStripObserver.disconnect();
    pvStripObserver = null;
  }
  if (imgIdxs.length < 2) {
    strip.hidden = true;
    strip.innerHTML = '';
    return;
  }
  strip.innerHTML = imgIdxs.map((idx) => {
    const it = list[idx];
    const active = idx === curIdx;
    return '<button class="pv-thumb' + (active ? ' active' : '') + '" data-pv-idx="' + idx + '" title="' + escapeHtml(it.name) + '">' +
      '<img data-src="' + escapeHtml(thumbUrl(it._path, 128)) + '" alt="" decoding="async"></button>';
  }).join('');
  strip.querySelectorAll('.pv-thumb').forEach((b) => {
    b.onclick = (ev) => {
      ev.stopPropagation();
      const idx = Number(b.getAttribute('data-pv-idx'));
      if (idx === previewIndex) return;
      previewAnim = idx > previewIndex ? 1 : -1;
      previewIndex = idx;
      pvZoom = 1; pvPanX = 0; pvPanY = 0;
      renderPreview();
    };
  });
  showPreviewStrip();
  const loadThumb = (img) => {
    const src = img.getAttribute('data-src');
    if (!src) return;
    img.removeAttribute('data-src');
    img.src = src;
  };
  const pendingImgs = [...strip.querySelectorAll('img[data-src]')];
  if ('IntersectionObserver' in window) {
    pvStripObserver = new IntersectionObserver((entries, obs) => {
      entries.forEach((en) => {
        if (en.isIntersecting) {
          loadThumb(en.target);
          obs.unobserve(en.target);
        }
      });
    }, { root: strip, rootMargin: '160px' });
    pendingImgs.forEach((img) => pvStripObserver.observe(img));
  } else {
    pendingImgs.forEach(loadThumb);
  }
  requestAnimationFrame(() => {
    const active = strip.querySelector('.pv-thumb.active');
    if (!active) return;
    const left = active.offsetLeft - strip.clientWidth / 2 + active.offsetWidth / 2;
    strip.scrollTo({ left: Math.max(0, left), behavior: 'smooth' });
  });
}
function showPreviewInfo(item, img) {
  const panel = $('previewInfoPanel');
  if (!panel) return;
  if (!panel.hidden && panel.dataset.path === item._path) {
    panel.hidden = true;
    return;
  }
  panel.dataset.path = item._path;
  const ready = img && img.complete && img.naturalWidth;
  const dims = ready ? (img.naturalWidth + ' × ' + img.naturalHeight) : '读取中…';
  panel.innerHTML = '<div class="pv-info-title">' + escapeHtml(item.name) + '</div>' +
    '<div class="pv-info-row"><span>尺寸</span><b data-pv-dims>' + dims + '</b></div>' +
    '<div class="pv-info-row"><span>大小</span><b>' + fmtSize(item.size) + '</b></div>' +
    '<div class="pv-info-row"><span>拍摄时间</span><b>' +
      (shotAtOf(item) ? (fmtTime(shotAtOf(item)) + (shotSourceOf(item) === 'exif' ? '（EXIF）' : (shotSourceOf(item) === 'name' ? '（文件名）' : ''))) : '未知（无 EXIF / 文件名时间）') +
    '</b></div>' +
    '<div class="pv-info-row"><span>修改时间</span><b>' + fmtTime(item.mtime) + '</b></div>' +
    '<div class="pv-info-row"><span>路径</span><b class="pv-info-path">' + escapeHtml(item._path || '') + '</b></div>' +
    '<button class="pv-info-copy" id="pvCopyPath">复制路径</button>';
  panel.hidden = false;
  const copyPathBtn = panel.querySelector('#pvCopyPath');
  if (copyPathBtn) copyPathBtn.onclick = (ev) => { ev.stopPropagation(); copyText(item._path || ''); };
  if (img && !ready) {
    img.addEventListener('load', () => {
      if (panel.hidden || panel.dataset.path !== item._path) return;
      const d = panel.querySelector('[data-pv-dims]');
      if (d) d.textContent = img.naturalWidth + ' × ' + img.naturalHeight;
    }, { once: true });
  }
}
function preview(item) {
  previewList = sortedEntries().filter((e) => !e.is_dir);
  previewIndex = previewList.findIndex((e) => e._path === item._path);
  previewAnim = 0;
  pvZoom = 1; pvPanX = 0; pvPanY = 0;
  renderPreview();
  $('preview').hidden = false;
  touchRecent(item);
}
function renderPreview() {
  const item = previewList[previewIndex];
  if (!item) return;
  const anim = previewAnim;
  previewAnim = 0;
  $('previewName').textContent = item.name;
  $('previewDownload').href = downloadUrl(item._path);
  const body = $('previewBody');
  body.innerHTML = '';
  const kind = item.kind;
  const ext = (item.ext || '').toLowerCase();
  const infoBtn = $('previewInfo');
  const infoPanel = $('previewInfoPanel');
  if (infoPanel) infoPanel.hidden = true;
  if (kind !== 'image') {
    $('previewPrev').hidden = previewList.length < 2;
    $('previewNext').hidden = previewList.length < 2;
    if (infoBtn) infoBtn.hidden = true;
    pvRefreshZoom = null;
    hidePreviewStrip();
  }
  if (kind === 'image') {
    const imgIdxs = [];
    previewList.forEach((e, i) => { if (e.kind === 'image') imgIdxs.push(i); });
    const pos = imgIdxs.indexOf(previewIndex);
    const hasMoreImgs = imgIdxs.length > 1 && pos >= 0;
    $('previewPrev').hidden = !hasMoreImgs;
    $('previewNext').hidden = !hasMoreImgs;
    const prevItem = hasMoreImgs ? previewList[imgIdxs[(pos - 1 + imgIdxs.length) % imgIdxs.length]] : null;
    const nextItem = hasMoreImgs ? previewList[imgIdxs[(pos + 1) % imgIdxs.length]] : null;
    const stage = document.createElement('div');
    stage.className = 'pv-gallery' + (anim > 0 ? ' pv-next' : (anim < 0 ? ' pv-prev' : ''));
    const makeSlide = (it, cls) => {
      if (!it) return null;
      const el = document.createElement('div');
      el.className = 'pv-slide ' + cls;
      const im = document.createElement('img');
      im.src = inlineUrl(it._path);
      im.alt = it.name || '';
      im.draggable = false;
      el.appendChild(im);
      return el;
    };
    const prevEl = makeSlide(prevItem, 'pv-back pv-prev-slide');
    const nextEl = makeSlide(nextItem, 'pv-back pv-next-slide');
    const mainEl = makeSlide(item, 'pv-main');
    let tapSuppressUntil = 0, swipe = null, pinch = null, panStart = null, wheelLock = 0, lastTap = 0;
    const clampPan = () => {
      if (pvZoom <= 1.001) { pvPanX = 0; pvPanY = 0; return; }
      const maxX = stage.clientWidth * 0.45 * (pvZoom - 1);
      const maxY = stage.clientHeight * 0.45 * (pvZoom - 1);
      pvPanX = Math.max(-maxX, Math.min(maxX, pvPanX));
      pvPanY = Math.max(-maxY, Math.min(maxY, pvPanY));
    };
    const applyZoom = () => {
      clampPan();
      if (pvZoom <= 1.001) {
        pvZoom = 1; pvPanX = 0; pvPanY = 0;
        mainEl.style.transition = '';
        mainEl.style.transform = '';
      } else {
        mainEl.style.transition = 'none';
        mainEl.style.transform = 'translate(-50%,-50%) translate(' + pvPanX + 'px,' + pvPanY + 'px) scale(' + pvZoom + ')';
      }
    };
    pvRefreshZoom = applyZoom;
    const endSwipeVisuals = () => {
      stage.classList.remove('dragging');
      if (prevEl) { prevEl.style.transition = ''; prevEl.style.transform = ''; }
      if (nextEl) { nextEl.style.transition = ''; nextEl.style.transform = ''; }
      mainEl.style.transition = '';
      mainEl.style.transform = '';
      if (pvZoom > 1.001) applyZoom();
    };
    if (prevEl) {
      prevEl.title = '上一张：' + prevItem.name;
      prevEl.onclick = (ev) => {
        ev.stopPropagation();
        if (Date.now() < tapSuppressUntil) return;
        previewStep(-1);
      };
      stage.appendChild(prevEl);
    }
    stage.appendChild(mainEl);
    if (nextEl) {
      nextEl.title = '下一张：' + nextItem.name;
      nextEl.onclick = (ev) => {
        ev.stopPropagation();
        if (Date.now() < tapSuppressUntil) return;
        previewStep(1);
      };
      stage.appendChild(nextEl);
    }
    body.appendChild(stage);
    if (infoBtn) {
      infoBtn.hidden = false;
      infoBtn.onclick = (ev) => {
        ev.stopPropagation();
        showPreviewInfo(item, mainEl.querySelector('img'));
      };
    }
    renderPreviewStrip(imgIdxs, previewIndex, previewList);
    [2, 3].forEach((off) => {
      if (imgIdxs.length > off) {
        queuePreviewPreload(previewList[imgIdxs[(pos + off) % imgIdxs.length]]);
        queuePreviewPreload(previewList[imgIdxs[(pos - off + imgIdxs.length) % imgIdxs.length]]);
      }
    });
    mainEl.addEventListener('click', (ev) => {
      ev.stopPropagation();
      if (Date.now() < tapSuppressUntil) return;
      const strip = $('previewStrip');
      if (!strip || !strip.querySelector('.pv-thumb')) return;
      if (strip.hidden) showPreviewStrip(); else hidePreviewStrip();
    });
    stage.addEventListener('dblclick', (e) => {
      if (e.target.closest && e.target.closest('.pv-back')) return;
      e.preventDefault();
      if (pvZoom > 1.01) { pvZoom = 1; pvPanX = 0; pvPanY = 0; }
      else { pvZoom = 2; pvPanX = 0; pvPanY = 0; }
      endSwipeVisuals();
      applyZoom();
    });
    stage.addEventListener('mousedown', (e) => {
      if (pvZoom <= 1.01 || e.button !== 0) return;
      e.preventDefault();
      const mp = { x: e.clientX, y: e.clientY, panX: pvPanX, panY: pvPanY };
      const move = (ev) => {
        if (pvZoom <= 1.01) return;
        pvPanX = mp.panX + ev.clientX - mp.x;
        pvPanY = mp.panY + ev.clientY - mp.y;
        applyZoom();
      };
      const up = () => {
        window.removeEventListener('mousemove', move);
        window.removeEventListener('mouseup', up);
      };
      window.addEventListener('mousemove', move);
      window.addEventListener('mouseup', up);
    });
    stage.addEventListener('touchstart', (e) => {
      if (e.touches.length === 2) {
        swipe = null; panStart = null; lastTap = 0;
        const a = e.touches[0], b = e.touches[1];
        pinch = { dist: Math.hypot(a.clientX - b.clientX, a.clientY - b.clientY) || 1, zoom: pvZoom };
        stage.classList.add('dragging');
        if (e.cancelable) e.preventDefault();
        return;
      }
      if (pinch) return;
      if (e.touches.length !== 1) { swipe = null; panStart = null; return; }
      const t = e.touches[0];
      if (pvZoom > 1.01) {
        swipe = null;
        panStart = { x: t.clientX, y: t.clientY, panX: pvPanX, panY: pvPanY };
        if (e.cancelable) e.preventDefault();
      } else {
        panStart = null;
        swipe = { x: t.clientX, y: t.clientY, dx: 0, dy: 0 };
      }
    }, { passive: false });
    stage.addEventListener('touchmove', (e) => {
      if (pinch) {
        if (e.touches.length === 2) {
          const a = e.touches[0], b = e.touches[1];
          const dist = Math.hypot(a.clientX - b.clientX, a.clientY - b.clientY) || 1;
          pvZoom = Math.max(1, Math.min(4, pinch.zoom * dist / pinch.dist));
          if (pvZoom <= 1.02) { pvZoom = 1; pvPanX = 0; pvPanY = 0; }
          applyZoom();
        }
        if (e.cancelable) e.preventDefault();
        return;
      }
      if (panStart) {
        if (e.touches.length !== 1) return;
        const t = e.touches[0];
        pvPanX = panStart.panX + (t.clientX - panStart.x);
        pvPanY = panStart.panY + (t.clientY - panStart.y);
        applyZoom();
        if (e.cancelable) e.preventDefault();
        return;
      }
      if (!swipe || e.touches.length !== 1) return;
      const t = e.touches[0];
      const dx = t.clientX - swipe.x, dy = t.clientY - swipe.y;
      if (Math.abs(dx) < 6 && Math.abs(dy) < 6) return;
      if (Math.abs(dy) > Math.abs(dx) * 1.25) return;
      if (e.cancelable) e.preventDefault();
      stage.classList.add('dragging');
      swipe.dx = dx; swipe.dy = dy;
      const w = stage.clientWidth || 1;
      const tprog = Math.min(1, Math.abs(dx) / (w * 0.5));
      mainEl.style.transition = 'none';
      mainEl.style.transform = 'translate(-50%,-50%) translateX(' + dx + 'px) scale(' + (1 - 0.04 * tprog) + ')';
      if (dx < 0 && nextEl) {
        nextEl.style.transform = 'translate(-50%,-48%) translateX(' + (17 * (1 - tprog)) + '%) scale(' + (0.82 + 0.18 * tprog) + ')';
        if (prevEl) prevEl.style.transform = 'translate(-52%,-50%) translateX(-17%) scale(' + (0.82 - 0.07 * tprog) + ')';
      } else if (dx > 0 && prevEl) {
        prevEl.style.transform = 'translate(-48%,-50%) translateX(' + (-17 * (1 - tprog)) + '%) scale(' + (0.82 + 0.18 * tprog) + ')';
        if (nextEl) nextEl.style.transform = 'translate(-50%,-52%) translateX(17%) scale(' + (0.82 - 0.07 * tprog) + ')';
      }
    }, { passive: false });
    stage.addEventListener('touchend', (e) => {
      if (pinch) {
        if (e.touches.length === 0) {
          pinch = null;
          stage.classList.remove('dragging');
          if (pvZoom <= 1.02) { pvZoom = 1; pvPanX = 0; pvPanY = 0; }
          applyZoom();
        }
        swipe = null; panStart = null; lastTap = 0;
        return;
      }
      if (panStart) {
        if (e.touches.length === 0) panStart = null;
        return;
      }
      if (!swipe || e.touches.length > 0) return;
      const t = e.changedTouches && e.changedTouches[0];
      const dx = t ? t.clientX - swipe.x : swipe.dx;
      const dy = t ? t.clientY - swipe.y : swipe.dy;
      const moved = Math.abs(dx) > 8 || Math.abs(dy) > 8;
      const w = stage.clientWidth || 1;
      swipe = null;
      if (moved) {
        tapSuppressUntil = Date.now() + 350;
        if (Math.abs(dx) > Math.max(44, w * 0.16) && Math.abs(dx) > Math.abs(dy)) {
          previewStep(dx < 0 ? 1 : -1);
          return;
        }
        endSwipeVisuals();
        return;
      }
      endSwipeVisuals();
      const now = Date.now();
      if (now - lastTap < 320) {
        tapSuppressUntil = Date.now() + 350;
        if (pvZoom > 1.01) { pvZoom = 1; pvPanX = 0; pvPanY = 0; }
        else { pvZoom = 2; pvPanX = 0; pvPanY = 0; }
        applyZoom();
        lastTap = 0;
      } else {
        lastTap = now;
      }
    });
    stage.addEventListener('touchcancel', () => {
      pinch = null; panStart = null; swipe = null;
      endSwipeVisuals();
    });
    stage.addEventListener('wheel', (e) => {
      if (pvZoom > 1.01) { e.preventDefault(); return; }
      const d = Math.abs(e.deltaX) > Math.abs(e.deltaY) ? e.deltaX : e.deltaY;
      if (Math.abs(d) < 8) return;
      e.preventDefault();
      const now = Date.now();
      if (now < wheelLock) return;
      wheelLock = now + 320;
      previewStep(d > 0 ? 1 : -1);
    }, { passive: false });
  } else if (kind === 'video') {
    const v = document.createElement('video');
    v.src = inlineUrl(item._path);
    v.controls = true; v.autoplay = true;
    body.appendChild(v);
  } else if (kind === 'audio') {
    const a = document.createElement('audio');
    a.src = inlineUrl(item._path);
    a.controls = true; a.autoplay = true;
    body.appendChild(a);
  } else if ((kind === 'doc' || kind === 'code' || ext === 'txt') && textExt.has(ext) && (item.size || 0) < 2 * 1024 * 1024) {
    const bar = document.createElement('div');
    bar.className = 'sys-note';
    bar.style.marginBottom = '8px';
    const editBtn = document.createElement('button');
    editBtn.className = 'btn sm';
    editBtn.textContent = '编辑文本';
    editBtn.onclick = () => { closePreview(); actionEditText(item); };
    bar.appendChild(editBtn);
    body.appendChild(bar);
    const pre = document.createElement('pre');
    pre.textContent = '加载中…';
    body.appendChild(pre);
    fetch(inlineUrl(item._path)).then((r) => r.text()).then((t) => {
      if (pre.isConnected) pre.textContent = t.slice(0, 300000) || '（空文件）';
    }).catch(() => { pre.textContent = '读取失败'; });
  } else if (ext === 'pdf') {
    const frame = document.createElement('iframe');
    frame.className = 'pdf-frame';
    frame.src = inlineUrl(item._path);
    body.appendChild(frame);
    const tip = document.createElement('div');
    tip.className = 'sys-note';
    tip.innerHTML = '浏览器里直接预览；如果显示空白，请 <a href="' + downloadUrl(item._path) + '">下载 PDF</a> 查看。';
    body.appendChild(tip);
  } else {
    const div = document.createElement('div');
    div.className = 'nosupport';
    div.innerHTML = typeIconHtml(item) + '<span>' + escapeHtml(item.name) + ' · ' + fmtSize(item.size) + '</span>' +
      '<a class="btn primary" href="' + downloadUrl(item._path) + '">下载文件</a>';
    body.appendChild(div);
  }
}
function previewStep(d) {
  pvZoom = 1; pvPanX = 0; pvPanY = 0;
  const cur = previewList[previewIndex];
  if (cur && cur.kind === 'image') {
    const imgIdxs = [];
    previewList.forEach((e, i) => { if (e.kind === 'image') imgIdxs.push(i); });
    if (imgIdxs.length < 2) return;
    const pos = imgIdxs.indexOf(previewIndex);
    if (pos < 0) return;
    previewIndex = imgIdxs[(pos + d + imgIdxs.length) % imgIdxs.length];
    previewAnim = d;
    renderPreview();
    return;
  }
  if (previewList.length < 2) return;
  previewIndex = (previewIndex + d + previewList.length) % previewList.length;
  previewAnim = d;
  renderPreview();
}
function closePreview() {
  $('preview').hidden = true;
  $('previewBody').innerHTML = '';
  hidePreviewStrip();
  const infoPanel = $('previewInfoPanel');
  if (infoPanel) infoPanel.hidden = true;
  const infoBtn = $('previewInfo');
  if (infoBtn) infoBtn.hidden = true;
  pvZoom = 1; pvPanX = 0; pvPanY = 0;
  pvRefreshZoom = null;
  if (pvStripObserver) {
    pvStripObserver.disconnect();
    pvStripObserver = null;
  }
  clearPreviewPreload();
}

/* ---------------- 上传 ---------------- */
const uploadQueue = [];
let uploadRunning = 0;
const MAX_UPLOAD = 2;
function ensureUploadCard() {
  let card = $('uploads').querySelector('.upload-card');
  if (!card) {
    card = document.createElement('div');
    card.className = 'upload-card';
    card.innerHTML = '<div class="upload-head"><span>上传列表</span><span id="uploadSummary">准备中…</span></div><div class="upload-list" id="uploadList"></div>';
    $('uploads').appendChild(card);
  }
  return card;
}
function enqueueUploadFile(file, dir, label) {
  const card = ensureUploadCard();
  const list = card.querySelector('.upload-list');
  const item = {
    file,
    dir,
    label: label || file.name,
    el: document.createElement('div'),
    done: false,
  };
  item.el.className = 'upload-item';
  item.el.innerHTML =
    '<div class="u-top"><span class="u-name">' + escapeHtml(item.label) + '</span><span class="u-pct">等待中</span></div>' +
    '<div class="u-bar"><i></i></div>';
  list.appendChild(item.el);
  uploadQueue.push(item);
}
function uploadFiles(fileList) {
  const files = [...fileList];
  if (!files.length) return;
  if (state.view !== 'all') {
    toast('请先回到「全部文件」再上传', 'err');
    return;
  }
  files.forEach((file) => enqueueUploadFile(file, state.path, file.name));
  pumpUploads();
}
async function uploadFolderFiles(fileList) {
  const files = [...fileList];
  if (!files.length) return;
  if (state.view !== 'all') {
    toast('请先回到「全部文件」再上传', 'err');
    return;
  }
  const prepared = files.map((file) => {
    const relRaw = String(file.webkitRelativePath || file.name).replace(/\\/g, '/');
    const parts = relRaw.split('/').filter(Boolean);
    parts.pop();
    const dir = [state.path, parts.join('/')].filter(Boolean).join('/');
    return { file, dir, label: relRaw };
  });
  const dirs = [...new Set(prepared.map((x) => x.dir))];
  try {
    for (const dir of dirs) {
      await api(API + '/mkdirs', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ path: dir }),
      });
    }
  } catch (e) { toast(e.message, 'err'); return; }
  prepared.forEach((x) => enqueueUploadFile(x.file, x.dir, x.label));
  pumpUploads();
}
function pumpUploads() {
  while (uploadRunning < MAX_UPLOAD && uploadQueue.length) {
    const item = uploadQueue.shift();
    uploadRunning++;
    runUpload(item).finally(() => {
      uploadRunning--;
      updateUploadSummary();
      if (!uploadRunning && !uploadQueue.length) {
        setTimeout(() => load(), 400);
      }
      pumpUploads();
    });
  }
  updateUploadSummary();
}
function updateUploadSummary() {
  const items = $('uploads').querySelectorAll('.upload-item');
  if (!items.length) return;
  const done = [...items].filter((el) => el.classList.contains('done')).length;
  const err = [...items].filter((el) => el.classList.contains('err')).length;
  const sum = $('uploadSummary');
  if (!sum) return;
  if (uploadRunning || uploadQueue.length) sum.textContent = '上传中 ' + (done + err) + '/' + items.length;
  else sum.textContent = '完成 ' + done + '/' + items.length + (err ? ' · 失败 ' + err : '');
  if (!uploadRunning && !uploadQueue.length && done + err === items.length) {
    setTimeout(() => {
      const card = $('uploads').querySelector('.upload-card');
      if (card) card.remove();
    }, 3200);
  }
}
const CHUNK_SIZE = 4 * 1024 * 1024;
function wait(ms) { return new Promise((r) => setTimeout(r, ms)); }
function newUploadId() {
  if (window.crypto && crypto.randomUUID) return crypto.randomUUID().replace(/-/g, '');
  return (Date.now().toString(16) + Math.random().toString(16).slice(2)).padEnd(32, '0').slice(0, 32);
}
function runUpload(item) {
  return new Promise((resolve) => {
    const file = item.file;
    if (!item.uploadId) item.uploadId = newUploadId();
    if (!item.offset) item.offset = 0;
    const pctEl = item.el.querySelector('.u-pct');
    const bar = item.el.querySelector('.u-bar i');
    item.el.classList.remove('err');
    const setPct = () => {
      const p = file.size ? Math.floor((Math.min(item.offset, file.size) / file.size) * 100) : 100;
      pctEl.textContent = p + '%';
      bar.style.width = p + '%';
    };
    const fail = (msg) => {
      item.el.classList.add('err');
      pctEl.textContent = msg;
      bar.style.width = '100%';
      if (!item.el.querySelector('.u-retry')) {
        const btn = document.createElement('button');
        btn.className = 'u-retry';
        btn.textContent = '重试（从断点继续）';
        btn.onclick = () => {
          btn.remove();
          runUpload(item).then(() => { updateUploadSummary(); setTimeout(() => load(), 400); });
        };
        item.el.appendChild(btn);
      }
      toast(file.name + '：' + msg, 'err');
      resolve();
    };
    const sendChunk = (blob, offset) => new Promise((res) => {
      const xhr = new XMLHttpRequest();
      xhr.open('POST', API + '/upload/chunk?path=' + encodeURIComponent(item.dir) +
        '&upload=' + item.uploadId + '&offset=' + offset);
      xhr.setRequestHeader('X-File-Name', encodeURIComponent(file.name));
      xhr.setRequestHeader('X-Upload-Total', String(file.size));
      xhr.onload = () => {
        let j = null;
        try { j = JSON.parse(xhr.responseText); } catch (e) { j = null; }
        if (xhr.status === 401) { showLogin(); return res(null); }
        if (xhr.status === 200 && j && j.ok) return res(j);
        res(null);
      };
      xhr.onerror = () => res(null);
      xhr.send(blob);
    });
    const run = async () => {
      if (file.size === 0) {
        let j = null;
        for (let a = 0; a < 5 && !j; a++) {
          j = await sendChunk(new Blob([]), 0);
          if (!j) await wait(700 * (a + 1));
        }
        if (!j) return fail('网络不稳定');
        item.el.classList.add('done');
        pctEl.textContent = '完成';
        bar.style.width = '100%';
        return resolve();
      }
      setPct();
      while (item.offset < file.size) {
        const end = Math.min(item.offset + CHUNK_SIZE, file.size);
        const blob = file.slice(item.offset, end);
        let j = null;
        for (let attempt = 0; attempt < 6 && !j; attempt++) {
          j = await sendChunk(blob, item.offset);
          if (!j) await wait(800 * (attempt + 1));
        }
        if (!j) return fail('断线了');
        item.offset = j.done ? file.size : Math.max(item.offset, j.received || (item.offset + blob.size));
        setPct();
      }
      item.el.classList.add('done');
      pctEl.textContent = '完成';
      bar.style.width = '100%';
      updateUploadSummary();
      resolve();
    };
    run();
  });
}

/* ---------------- 其他交互 ---------------- */
function applyViewMode() {
  if (state.viewMode !== 'grid') state.viewMode = 'list';
  renderList();
  renderToolbar();
}

function bindEvents() {
  // 导航
  document.querySelectorAll('.nav-item').forEach((b) => {
    b.onclick = () => {
      state.view = b.getAttribute('data-view');
      state.path = '';
      state.search = '';
      state.deleteMode = false;
      $('searchInput').value = '';
      state.selected.clear();
      try { history.replaceState(null, '', '/#/' + state.view); } catch (e) {}
      load();
    };
  });
  $('btnBack').onclick = goBack;
  $('btnRefresh').onclick = () => load();
  $('btnNewFolder').onclick = actionNewFolder;
  $('btnUpload').onclick = () => $('filePicker').click();
  $('btnUploadFolder').onclick = () => $('folderPicker').click();
  $('folderPicker').onchange = (e) => { uploadFolderFiles(e.target.files); e.target.value = ''; };
  const pvBtn = $('previewVersions');
  if (pvBtn) pvBtn.onclick = () => { const it = previewList[previewIndex]; if (it) { closePreview(); actionVersions(it); } };
  $('btnClearTrash').onclick = actionEmptyTrash;
  $('btnDeleteMode').onclick = () => {
    state.deleteMode = true;
    state.selected.clear();
    render();
  };
  $('btnCancelDelete').onclick = () => {
    state.deleteMode = false;
    state.selected.clear();
    render();
  };
  $('btnDeleteSel').onclick = actionDeleteSelected;
  $('btnDragMode').onclick = () => {
    state.dragMode = !state.dragMode;
    if (!state.dragMode) state.selected.clear();
    render();
    toast(state.dragMode ? '拖拽整理已开启：点选文件再点文件夹，或直接按住文件拖到文件夹' : '已退出拖拽整理', 'ok');
  };
  $('btnMoveSel').onclick = () => actionTransferSelected('move');
  $('btnCopySel').onclick = () => actionTransferSelected('copy');
  $('btnDeleteAll').onclick = actionDeleteAllShown;
  $('btnRestoreSel').onclick = () => actionRestore(null);
  $('btnPurgeSel').onclick = async () => {
    const items = state.entries.filter((e) => state.selected.has(e._path));
    const ids = items.map((e) => e.id).filter(Boolean);
    if (!ids.length) return toast('先勾选要彻底删除的文件', 'err');
    const ok = await dialogConfirm({
      title: '彻底删除选中项？',
      message: '共 ' + ids.length + ' 项，删除后无法恢复。',
      okText: '彻底删除', danger: true,
    });
    if (!ok) return;
    try {
      await api(API + '/trash/purge', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ ids }),
      });
      state.selected.clear();
      toast('已彻底删除 ' + ids.length + ' 项', 'ok');
      await load();
    } catch (e) { toast(e.message, 'err'); }
  };
  $('btnLogout').onclick = async () => {
    try { await fetch(API + '/logout', { method: 'POST' }); } catch (e) {}
    location.reload();
  };

  // 视图切换
  document.querySelectorAll('#viewToggle .seg-item').forEach((b) => {
    b.onclick = () => {
      state.viewMode = b.getAttribute('data-mode');
      localStorage.setItem('hc_viewmode', state.viewMode);
      renderList();
      renderToolbar();
    };
  });

  // 排序
  document.querySelectorAll('.sortable').forEach((el) => {
    el.onclick = () => {
      const key = el.getAttribute('data-sort');
      const target = state.view === 'image' ? state.imageSort : state.sort;
      if (target.key === key) target.dir = -target.dir;
      else { target.key = key; target.dir = (key === 'shot' ? -1 : 1); }
      try {
        localStorage.setItem(state.view === 'image' ? 'hc_sort_image' : 'hc_sort_general', JSON.stringify(target));
      } catch (e) {}
      renderList();
      renderToolbar();
      renderStatus();
    };
  });

  // 搜索
  const doSearch = debounce(async (q) => {
    state.search = q;
    if (!q) { await load(); return; }
    try {
      const j = await api(API + '/search?q=' + encodeURIComponent(q));
      state.entries = (j.entries || []).map((e) => ({ ...e, _path: e.path, _dir: e.dir || '' }));
      state.selected.clear();
      render();
    } catch (e) { toast(e.message, 'err'); }
  }, 350);
  $('searchInput').oninput = (e) => {
    const q = e.target.value.trim();
    if (q === state.search) return;
    doSearch(q);
  };
  $('searchInput').onkeydown = (e) => { if (e.key === 'Escape') { e.target.value = ''; doSearch(''); } };

  // 文件列表交互
  const listEl = $('fileList');
  // ---------- 长按 / 拖拽整理 & 拖拽小窗 ----------
  const canDragToFolder = () => state.dragMode && ['all', 'image', 'video', 'doc', 'favorites', 'recent'].includes(state.view) && !(state.me && state.me.readonly);
  const crumbsEl = $('crumbs');
  const trayEl = $('dragTray');
  const dc = {
    timer: null, active: false, item: null, row: null, paths: [],
    startX: 0, startY: 0, x: 0, y: 0, target: '', targetKind: '', targetEl: null, ghost: null,
    auto: null, suppressClickUntil: 0, lastTouch: 0,
    pendingItem: null, pendingRow: null, fromTray: false, trayEl: null,
  };
  const stopAutoScroll = () => {
    if (dc.auto) { clearInterval(dc.auto); dc.auto = null; }
  };
  const validDropTarget = (path) => {
    for (const p of dc.paths) {
      if (path === p) return false;
      const src = state.entries.find((e) => e._path === p);
      const tr = state.tray.find((x) => x.path === p);
      const isDir = src ? !!src.is_dir : !!(tr && tr.is_dir);
      if (isDir && (path === p || path.startsWith(p + '/'))) return false;
    }
    return true;
  };
  const dropTargetAt = (x, y) => {
    const el = document.elementFromPoint(x, y);
    if (!el || !el.closest) return null;
    const tr = el.closest('#dragTray');
    if (tr) return { kind: 'tray', path: '__tray__', el: tr };
    const crumb = el.closest('#crumbs .crumb[data-path]');
    if (crumb) {
      const path = crumb.getAttribute('data-path') || '';
      if (!validDropTarget(path)) return null;
      return { kind: 'crumb', path, el: crumb };
    }
    const row = el.closest('.row[data-dir="1"]');
    if (row && listEl.contains(row)) {
      const path = row.getAttribute('data-path') || '';
      if (!path || !validDropTarget(path)) return null;
      return { kind: 'folder', path, el: row };
    }
    return null;
  };
  const applyDragHit = (hit) => {
    if (dc.targetEl && (!hit || hit.el !== dc.targetEl)) {
      dc.targetEl.classList.remove('dragover-folder', 'drag-crumb-over', 'tray-drop');
    }
    dc.targetEl = hit ? hit.el : null;
    dc.targetKind = hit ? hit.kind : '';
    dc.target = hit ? hit.path : '';
    if (hit) {
      hit.el.classList.add(hit.kind === 'folder' ? 'dragover-folder' : (hit.kind === 'crumb' ? 'drag-crumb-over' : 'tray-drop'));
    }
  };
  const updateDragPosition = (x, y) => {
    dc.x = x; dc.y = y;
    if (dc.ghost) {
      dc.ghost.style.left = x + 'px';
      dc.ghost.style.top = y + 'px';
    }
    applyDragHit(dropTargetAt(x, y));
    const rect = listEl.getBoundingClientRect();
    if (!dc.auto) {
      dc.auto = setInterval(() => {
        if (!dc.active) { stopAutoScroll(); return; }
        if (dc.targetKind === 'tray') return;
        if (dc.y < rect.top + 64) listEl.scrollTop -= 14;
        else if (dc.y > rect.bottom - 64) listEl.scrollTop += 14;
      }, 60);
    }
  };
  const finishDrag = (drop) => {
    if (!dc.active) return;
    const target = dc.target, targetKind = dc.targetKind;
    const paths = dc.paths.slice(), fromTray = dc.fromTray;
    dc.active = false;
    dc.suppressClickUntil = Date.now() + 700;
    state.trayGuardUntil = Date.now() + 700;
    if (dc.timer) { clearTimeout(dc.timer); dc.timer = null; }
    stopAutoScroll();
    if (dc.targetEl) dc.targetEl.classList.remove('dragover-folder', 'drag-crumb-over', 'tray-drop');
    if (dc.row) dc.row.classList.remove('drag-source');
    if (dc.trayEl) dc.trayEl.classList.remove('drag-source');
    if (dc.ghost) { dc.ghost.remove(); dc.ghost = null; }
    dc.paths = []; dc.item = null; dc.row = null; dc.trayEl = null;
    dc.target = ''; dc.targetKind = ''; dc.targetEl = null; dc.fromTray = false;
    state.trayDragOpen = false;
    state.trayOpen = false;
    if (drop && paths.length) {
      if (targetKind === 'tray') {
        dc.suppressClickUntil = Date.now() + 900;
        if (fromTray) toast('已经在拖拽小窗里啦', 'ok');
        else trayStageFromPaths(paths);
      } else if (targetKind === 'folder' || targetKind === 'crumb') {
        dc.suppressClickUntil = Date.now() + 900;
        movePathsToFolder(paths, target, fromTray);
      }
    }
    renderTray();
  };
  const startDrag = (item, row, x, y, source, trayItemEl) => {
    const fromTray = source === 'tray';
    if (fromTray) {
      const useSel = state.traySelected.has(item.path) && state.traySelected.size > 1;
      dc.paths = useSel ? [...state.traySelected] : [item.path];
      dc.trayEl = trayItemEl || null;
      if (dc.trayEl) dc.trayEl.classList.add('drag-source');
    } else {
      const useSel = state.selected.has(item._path) && state.selected.size > 1;
      dc.paths = useSel ? [...state.selected] : [item._path];
      dc.row = row;
      if (dc.row) dc.row.classList.add('drag-source');
    }
    dc.item = item; dc.active = true; dc.target = ''; dc.targetKind = ''; dc.targetEl = null;
    dc.fromTray = fromTray; dc.x = x; dc.y = y;
    state.trayDragOpen = true;
    if (!fromTray) renderTray();
    else if (trayEl) trayEl.hidden = false;
    try { if (!fromTray && navigator.vibrate) navigator.vibrate(20); } catch (e) {}
    const ghost = document.createElement('div');
    ghost.className = 'drag-ghost';
    ghost.textContent = dc.paths.length > 1 ? ('移动 ' + dc.paths.length + ' 项') : ('移动：' + (item.name || '文件'));
    document.body.appendChild(ghost);
    dc.ghost = ghost;
    updateDragPosition(x, y);
    toast(fromTray ? '拖到文件夹或顶部路径上松手即可移动' : '拖到文件夹、顶部路径或拖拽小窗上松手', 'ok');
  };
  const cancelPendingLongPress = () => {
    if (dc.timer) { clearTimeout(dc.timer); dc.timer = null; }
  };
  listEl.addEventListener('touchstart', (e) => {
    dc.lastTouch = Date.now();
    if (!canDragToFolder() || dc.active || e.touches.length !== 1) return;
    const t = e.touches[0];
    const el = t.target;
    const row = el && el.closest ? el.closest('.row') : null;
    if (!row || !listEl.contains(row)) return;
    if (el.closest('.chk,button,a,input,select,.ops-cell')) return;
    const item = state.entries.find((x) => x._path === row.getAttribute('data-path'));
    if (!item) return;
    dc.startX = t.clientX; dc.startY = t.clientY;
    dc.pendingItem = item; dc.pendingRow = row;
  }, { passive: true });
  listEl.addEventListener('touchmove', (e) => {
    dc.lastTouch = Date.now();
    if (dc.active) {
      if (e.cancelable) e.preventDefault();
      const t = e.touches[0];
      if (t) updateDragPosition(t.clientX, t.clientY);
      return;
    }
    if (e.touches.length !== 1) return;
    const t = e.touches[0];
    if (dc.pendingItem) {
      if (Math.hypot(t.clientX - dc.startX, t.clientY - dc.startY) > 8) {
        const it = dc.pendingItem, rw = dc.pendingRow;
        dc.pendingItem = null; dc.pendingRow = null;
        if (e.cancelable) e.preventDefault();
        startDrag(it, rw, t.clientX, t.clientY);
        updateDragPosition(t.clientX, t.clientY);
      }
    }
  }, { passive: false });
  const endTouchDrag = (e) => {
    dc.lastTouch = Date.now();
    dc.pendingItem = null; dc.pendingRow = null;
    if (!dc.active) return;
    if (e.cancelable) e.preventDefault();
    finishDrag(e.type === 'touchend');
  };
  listEl.addEventListener('touchend', endTouchDrag, { passive: false });
  listEl.addEventListener('touchcancel', endTouchDrag, { passive: false });

  // 电脑端：原生文件拖拽（列表 -> 文件夹 / 小窗 / 顶部路径）
  listEl.addEventListener('dragstart', (e) => {
    if (!canDragToFolder() || dc.active) return;
    const row = e.target && e.target.closest ? e.target.closest('.row') : null;
    if (!row || (e.target.closest && e.target.closest('.chk,button,a,input,select,.ops-cell'))) { e.preventDefault(); return; }
    const item = state.entries.find((x) => x._path === row.getAttribute('data-path'));
    if (!item) { e.preventDefault(); return; }
    const useSel = state.selected.has(item._path) && state.selected.size > 1;
    dc.paths = useSel ? [...state.selected] : [item._path];
    dc.active = true; dc.row = row; dc.item = item;
    dc.fromTray = false; dc.trayEl = null; dc.target = ''; dc.targetKind = ''; dc.targetEl = null;
    row.classList.add('drag-source');
    state.trayDragOpen = true; renderTray();
    if (e.dataTransfer) {
      e.dataTransfer.effectAllowed = 'move';
      try { e.dataTransfer.setData('text/plain', dc.paths.join('\n')); } catch (err) {}
    }
  });
  const onDragOver = (e) => {
    if (!dc.active) return;
    const hit = dropTargetAt(e.clientX, e.clientY);
    if (!hit) return;
    e.preventDefault();
    if (e.dataTransfer) e.dataTransfer.dropEffect = 'move';
    applyDragHit(hit);
  };
  const onDrop = (e) => {
    if (!dc.active) return;
    e.preventDefault();
    e.stopPropagation();
    applyDragHit(dropTargetAt(e.clientX, e.clientY));
    finishDrag(true);
  };
  listEl.addEventListener('dragover', onDragOver);
  listEl.addEventListener('drop', onDrop);
  if (crumbsEl) { crumbsEl.addEventListener('dragover', onDragOver); crumbsEl.addEventListener('drop', onDrop); }
  if (trayEl) { trayEl.addEventListener('dragover', onDragOver); trayEl.addEventListener('drop', onDrop); }
  listEl.addEventListener('dragend', () => { if (dc.active) finishDrag(false); });

  // ---------- 拖拽小窗的窗口拖动 / 折叠 / 清空 ----------
  const trayHead = $('dragTrayHead');
  let trayMove = null;
  if (trayHead && trayEl) {
    trayHead.addEventListener('pointerdown', (e) => {
      if (e.target.closest('button')) return;
      const rect = trayEl.getBoundingClientRect();
      trayMove = { dx: e.clientX - rect.left, dy: e.clientY - rect.top, pid: e.pointerId };
      trayEl.style.left = rect.left + 'px';
      trayEl.style.top = rect.top + 'px';
      trayEl.style.right = 'auto';
      trayEl.style.bottom = 'auto';
      try { trayHead.setPointerCapture(e.pointerId); } catch (err) {}
      e.preventDefault();
    });
    trayHead.addEventListener('pointermove', (e) => {
      if (!trayMove || e.pointerId !== trayMove.pid) return;
      const w = trayEl.offsetWidth, h = trayEl.offsetHeight;
      const x = Math.max(4, Math.min(window.innerWidth - w - 4, e.clientX - trayMove.dx));
      const y = Math.max(4, Math.min(window.innerHeight - h - 4, e.clientY - trayMove.dy));
      trayEl.style.left = x + 'px';
      trayEl.style.top = y + 'px';
    });
    const endTrayMove = (e) => { if (trayMove && e.pointerId === trayMove.pid) trayMove = null; };
    trayHead.addEventListener('pointerup', endTrayMove);
    trayHead.addEventListener('pointercancel', endTrayMove);
    const foldBtn = $('dragTrayFold');
    if (foldBtn) {
      foldBtn.title = '收起为小徽标';
      foldBtn.onclick = () => { state.trayOpen = false; state.trayCollapsed = false; renderTray(); };
    }
    const closeBtn = $('dragTrayClose');
    if (closeBtn) closeBtn.onclick = () => {
      state.tray = []; state.traySelected.clear(); state.trayDragOpen = false; state.trayOpen = false; renderTray();
    };
    const handleBtn = $('dragTrayHandle');
    if (handleBtn) handleBtn.onclick = () => { state.trayOpen = true; state.trayCollapsed = false; renderTray(); };
  }

  // ---------- 从拖拽小窗里拖出文件 ----------
  const trayBody = $('dragTrayBody');
  let trayPending = null, trayStartX = 0, trayStartY = 0;
  if (trayBody) {
    trayBody.addEventListener('touchstart', (e) => {
      dc.lastTouch = Date.now();
      if (dc.active || e.touches.length !== 1) return;
      const t = e.touches[0];
      const el = t.target;
      if (!el || !el.closest || el.closest('button,input,.tray-chk')) return;
      const itemEl = el.closest('.tray-item');
      if (!itemEl) return;
      const item = state.tray.find((x) => x.path === itemEl.getAttribute('data-tray-path'));
      if (!item) return;
      trayPending = { item, el: itemEl };
      trayStartX = t.clientX; trayStartY = t.clientY;
    }, { passive: true });
    trayBody.addEventListener('touchmove', (e) => {
      dc.lastTouch = Date.now();
      if (dc.active) {
        if (e.cancelable) e.preventDefault();
        const t = e.touches[0];
        if (t) updateDragPosition(t.clientX, t.clientY);
        return;
      }
      if (!trayPending || e.touches.length !== 1) return;
      const t = e.touches[0];
      if (Math.hypot(t.clientX - trayStartX, t.clientY - trayStartY) > 8) {
        const p = trayPending; trayPending = null;
        if (e.cancelable) e.preventDefault();
        startDrag(p.item, null, t.clientX, t.clientY, 'tray', p.el);
        updateDragPosition(t.clientX, t.clientY);
      }
    }, { passive: false });
    const trayTouchEnd = (e) => {
      trayPending = null;
      if (dc.active && dc.fromTray) {
        if (e.cancelable) e.preventDefault();
        finishDrag(e.type === 'touchend');
      }
    };
    trayBody.addEventListener('touchend', trayTouchEnd, { passive: false });
    trayBody.addEventListener('touchcancel', trayTouchEnd, { passive: false });
    trayBody.addEventListener('dragstart', (e) => {
      if (dc.active) { e.preventDefault(); return; }
      const itemEl = e.target && e.target.closest ? e.target.closest('.tray-item') : null;
      if (!itemEl || (e.target.closest && e.target.closest('button,input'))) { e.preventDefault(); return; }
      const item = state.tray.find((x) => x.path === itemEl.getAttribute('data-tray-path'));
      if (!item) { e.preventDefault(); return; }
      const useSel = state.traySelected.has(item.path) && state.traySelected.size > 1;
      dc.paths = useSel ? [...state.traySelected] : [item.path];
      dc.active = true; dc.fromTray = true; dc.item = item; dc.row = null; dc.trayEl = itemEl;
      dc.target = ''; dc.targetKind = ''; dc.targetEl = null;
      itemEl.classList.add('drag-source');
      if (e.dataTransfer) {
        e.dataTransfer.effectAllowed = 'move';
        try { e.dataTransfer.setData('text/plain', dc.paths.join('\n')); } catch (err) {}
      }
    });
    trayBody.addEventListener('dragend', () => { if (dc.active) finishDrag(false); });
  }

  listEl.addEventListener('click', (e) => {
    const row = e.target.closest('.row');
    if (!row) return;
    if (Date.now() < dc.suppressClickUntil) {
      e.preventDefault();
      e.stopPropagation();
      return;
    }
    if (state.view === 'shares') {
      const share = state.entries.find((x) => x.token === row.getAttribute('data-token'));
      if (!share) return;
      const btn = e.target.closest('[data-act]');
      if (btn) {
        e.stopPropagation();
        if (btn.getAttribute('data-act') === 'copy') copyShareLink(share);
        else if (btn.getAttribute('data-act') === 'stats') actionShareStats(share);
        else if (btn.getAttribute('data-act') === 'revoke') revokeShare(share);
      } else {
        copyShareLink(share);
      }
      return;
    }
    const item = state.entries.find((x) => x._path === row.getAttribute('data-path'));
    if (!item) return;
    if (e.target.closest('.chk')) {
      toggleSelect(item._path, !state.selected.has(item._path));
      e.preventDefault();
      syncRowSelection(); renderStatus(); renderToolbar();
      return;
    }
    if (e.target.closest('[data-act="more"]')) {
      const r = e.target.closest('[data-act="more"]').getBoundingClientRect();
      openCtx(item, r.left - 150, r.bottom + 6);
      e.stopPropagation();
      return;
    }
    if (e.target.closest('[data-act="restore"]')) {
      actionRestore(item);
      return;
    }
    if (state.dragMode && state.view === 'all' && item.is_dir && state.selected.size > 0) {
      const paths = [...state.selected];
      if (paths.includes(item._path)) { toast('不能移动到它自己里面', 'err'); return; }
      if (paths.some((p) => item._path.startsWith(p + '/'))) { toast('不能移动到它自己的子文件夹', 'err'); return; }
      movePathsToFolder(paths, item._path);
      return;
    }
    if (item.is_dir && state.traySelected.size > 0) {
      const paths = [...state.traySelected];
      if (paths.includes(item._path)) { toast('不能移动到它自己里面', 'err'); return; }
      if (paths.some((p) => item._path.startsWith(p + '/'))) { toast('不能移动到它自己的子文件夹', 'err'); return; }
      movePathsToFolder(paths, item._path, true);
      return;
    }
    toggleSelect(item._path, !state.selected.has(item._path));
    syncRowSelection(); renderStatus(); renderToolbar();
  });
  listEl.addEventListener('dblclick', (e) => {
    const row = e.target.closest('.row');
    if (!row || e.target.closest('.chk') || e.target.closest('.ops-cell')) return;
    if (state.view === 'shares') {
      const share = state.entries.find((x) => x.token === row.getAttribute('data-token'));
      if (share) copyShareLink(share);
      return;
    }
    const item = state.entries.find((x) => x._path === row.getAttribute('data-path'));
    if (item) openItem(item);
  });
  listEl.addEventListener('contextmenu', (e) => {
    const row = e.target.closest('.row');
    if (!row) return;
    e.preventDefault();
    if (dc.active) return;
    const item = state.entries.find((x) => x._path === row.getAttribute('data-path'));
    if (item) openCtx(item, e.clientX, e.clientY);
  });

  // 全选
  $('checkAll').onchange = (e) => {
    if (e.target.checked) state.selected = new Set(sortedEntries().map((x) => x._path));
    else state.selected.clear();
    syncRowSelection(); renderStatus(); renderToolbar();
  };

  // 上传
  $('filePicker').onchange = (e) => {
    uploadFiles(e.target.files);
    e.target.value = '';
  };

  // 拖拽上传
  let dragDepth = 0;
  document.addEventListener('dragenter', (e) => {
    if (![...(e.dataTransfer?.types || [])].includes('Files')) return;
    dragDepth++;
    if (state.view === 'all' && !state.search) $('drop').hidden = false;
  });
  document.addEventListener('dragover', (e) => { if (e.dataTransfer) e.preventDefault(); });
  document.addEventListener('dragleave', () => {
    dragDepth = Math.max(0, dragDepth - 1);
    if (!dragDepth) $('drop').hidden = true;
  });
  document.addEventListener('drop', (e) => {
    e.preventDefault();
    dragDepth = 0;
    $('drop').hidden = true;
    if (e.dataTransfer && e.dataTransfer.files && e.dataTransfer.files.length) {
      if (state.view !== 'all') { toast('请先回到「全部文件」再上传', 'err'); return; }
      uploadFiles(e.dataTransfer.files);
    }
  });

  // 预览
  $('previewClose').onclick = closePreview;
  $('previewPrev').onclick = () => previewStep(-1);
  $('previewNext').onclick = () => previewStep(1);
  $('preview').addEventListener('click', (e) => { if (e.target === $('preview')) closePreview(); });
  const pvStripEl = $('previewStrip');
  if (pvStripEl) {
    ['pointerdown', 'touchstart', 'mousedown', 'wheel'].forEach((ev) => {
      pvStripEl.addEventListener(ev, () => { if (!pvStripEl.hidden) schedulePreviewStripHide(); }, { passive: true });
    });
  }
  const pvOnResize = () => {
    if (pvRefreshZoom && !$('preview').hidden) pvRefreshZoom();
  };
  window.addEventListener('resize', pvOnResize);
  window.addEventListener('orientationchange', () => setTimeout(pvOnResize, 120));

  // 弹窗
  $('overlay').addEventListener('mousedown', (e) => { if (e.target === $('overlay')) closeDialog(); });

  // 键盘
  document.addEventListener('keydown', (e) => {
    const tag = (e.target.tagName || '').toLowerCase();
    const typing = tag === 'input' || tag === 'textarea';
    if (e.key === 'Escape') {
      if (!$('preview').hidden) { closePreview(); return; }
      if (!$('overlay').hidden) { closeDialog(); return; }
      closeCtx();
      return;
    }
    if (typing) return;
    if (!$('preview').hidden) {
      if (e.key === 'ArrowLeft') previewStep(-1);
      if (e.key === 'ArrowRight') previewStep(1);
      return;
    }
    if (e.key === 'Delete' || e.key === 'Backspace') {
      if (state.view === 'trash') return;
      if (state.selected.size) { e.preventDefault(); actionDelete(); }
    }
    if (e.key === 'F2' && state.selected.size === 1) {
      const p = [...state.selected][0];
      const item = state.entries.find((x) => x._path === p);
      if (item) actionRename(item);
    }
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'a') {
      e.preventDefault();
      state.selected = new Set(sortedEntries().map((x) => x._path));
      syncRowSelection(); renderStatus(); renderToolbar();
    }
  });
  document.addEventListener('scroll', closeCtx, true);

  // 回到页面时刷新
  document.addEventListener('visibilitychange', () => {
    if (!document.hidden && state.usage) load();
  });
}

/* ---------------- 登录 ---------------- */
$('loginForm').addEventListener('submit', async (e) => {
  e.preventDefault();
  const userEl = $('loginUser');
  const uname = (userEl && userEl.style.display !== 'none') ? userEl.value.trim() : '';
  const pwd = $('loginPwd').value;
  $('loginErr').textContent = '';
  try {
    const r = await fetch(API + '/login', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ username: uname, password: pwd }),
    });
    const j = await r.json();
    if (r.ok && j.ok) { await enterApp(); }
    else { $('loginErr').textContent = (j && j.error) || '用户名或密码不对'; }
  } catch (err) {
    $('loginErr').textContent = '连不上服务';
  }
});

/* ---------------- 启动 ---------------- */
if ('serviceWorker' in navigator) {
  navigator.serviceWorker.register('/sw.js').catch(() => {});
}
window.addEventListener('beforeinstallprompt', (e) => {
  e.preventDefault();
  state.deferredPrompt = e;
});

bindEvents();
boot();
