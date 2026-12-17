/* 字幕工坊 — 前端应用（无框架，纯 JS） */
'use strict';

const state = {
  view: 'home',
  health: null,
  settings: null,
  projects: [],
  data: null,          // {project, segments, stats, glossary, live}
  filter: 'all',
  query: '',           // 搜索原文/译文
  active: -1,
  pollTimer: null,
  overlay: true,
  follow: true,        // 播放时表格自动跟随当前字幕
  editing: false,
  jobStart: 0,
  jobId: null,
  queueTimer: null,
  undoStack: [],
  redoStack: [],
  diff: false,
  reviewPid: '',
  aiMessages: [],
  aiBusy: false,
  pollGen: 0,
  openSeq: 0,
  keepPlay: null,
  searchTimer: null,
  lamaTimer: null,
  ttsTimer: null,
  updateTimer: null,
  aiField: null,
  aiProjectId: null,
  overlayKey: '',
  queueGen: 0,
  collGen: 0,
  tlZoom: 24,
  timelineOpen: false,
  asrWhisperOpen: false,
  teamStatus: null,
};

/* 新建 / 批量新建共用的语言选项 */
const SRC_LANGS = [['auto', '自动识别'], ['en', '英语'], ['zh', '中文'], ['ja', '日语'],
  ['ko', '韩语'], ['fr', '法语'], ['de', '德语'], ['es', '西班牙语'], ['ru', '俄语'],
  ['pt', '葡萄牙语'], ['it', '意大利语'], ['ar', '阿拉伯语'], ['th', '泰语'],
  ['vi', '越南语'], ['tr', '土耳其语'], ['id', '印尼语'], ['hi', '印地语']];
const DST_LANGS = [['zh', '简体中文'], ['zh-TW', '繁体中文'], ['en', '英语'], ['ja', '日语'],
  ['ko', '韩语'], ['fr', '法语'], ['de', '德语'], ['es', '西班牙语'], ['ru', '俄语'],
  ['pt', '葡萄牙语'], ['it', '意大利语'], ['ar', '阿拉伯语'], ['th', '泰语'],
  ['vi', '越南语'], ['tr', '土耳其语'], ['id', '印尼语'], ['hi', '印地语']];

const langOptions = (list, selected) => list.map(([v, label]) =>
  `<option value="${v}" ${v === selected ? 'selected' : ''}>${label}</option>`).join('');

const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));
const main = () => $('#main');

const esc = (s) => String(s ?? '').replace(/[&<>"']/g, c => (
  { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]
));
const isLocalHost = ['127.0.0.1', 'localhost', '::1'].includes(location.hostname);
let loginShown = false;

function authToken() {
  return localStorage.getItem('substudio_token')
    || sessionStorage.getItem('substudio_token') || '';
}

function saveAuthToken(token, remember) {
  localStorage.removeItem('substudio_token');
  sessionStorage.removeItem('substudio_token');
  (remember ? localStorage : sessionStorage).setItem('substudio_token', token);
  localStorage.setItem('substudio_remember', remember ? '1' : '0');
}

function clearAuthToken() {
  localStorage.removeItem('substudio_token');
  sessionStorage.removeItem('substudio_token');
}

function pictureHtml(name, avatar) {
  if (avatar && /^data:image\//.test(avatar)) {
    return `<span class="side-avatar"><img src="${esc(avatar)}" alt=""></span>`;
  }
  const ch = String(name || '?').trim().slice(0, 1) || '?';
  return `<span class="side-avatar">${esc(ch)}</span>`;
}

function renderSideUser() {
  const u = (state.teamStatus || {}).user;
  const box = $('#sideAvatar'), nm = $('#sideName');
  if (!u) {
    if (nm) nm.textContent = '未登录';
    return;
  }
  if (box) box.outerHTML = pictureHtml(u.name || u.username, u.avatar)
    .replace('class="side-avatar"', 'class="side-avatar" id="sideAvatar"');
  if (nm) nm.textContent = u.name || u.username || '';
}

function avatarFromFile(file) {
  return new Promise((resolve, reject) => {
    if (!file || !/^image\/(png|jpeg|webp)$/.test(file.type)) {
      return reject(new Error('只支持 PNG / JPEG / WebP'));
    }
    if (file.size > 8 * 1024 * 1024) return reject(new Error('图片太大，请小于 8MB'));
    const fr = new FileReader();
    fr.onload = () => {
      const img = new Image();
      img.onload = () => {
        const size = 160;
        const c = document.createElement('canvas');
        c.width = size; c.height = size;
        const ctx = c.getContext('2d');
        const scale = Math.max(size / img.width, size / img.height);
        const w = img.width * scale, h = img.height * scale;
        ctx.drawImage(img, (size - w) / 2, (size - h) / 2, w, h);
        resolve(c.toDataURL('image/jpeg', 0.86));
      };
      img.onerror = () => reject(new Error('图片读取失败'));
      img.src = fr.result;
    };
    fr.onerror = () => reject(new Error('图片读取失败'));
    fr.readAsDataURL(file);
  });
}

async function openProfile() {
  const u = (state.teamStatus || {}).user;
  if (!u) return;
  const root = $('#modalRoot');
  root.innerHTML = `
    <div class="modal-mask">
      <div class="modal" style="width:min(460px,94vw)">
        <div class="modal-head"><h3>个人资料</h3><p>ID 和用户名固定；可以改昵称和头像</p></div>
        <div class="modal-body">
          <div class="flex" style="align-items:center;gap:14px">
            <span id="profileAvatar">${pictureHtml(u.name || u.username, u.avatar)}</span>
            <div>
              <div style="font-weight:700">${esc(u.name || u.username)}</div>
              <div class="muted" style="font-size:12px">@${esc(u.username)} · ${esc(u.role_label)}</div>
              <div class="muted" style="font-size:10.5px">ID: ${esc(u.id)}</div>
            </div>
          </div>
          <div class="field"><label>昵称</label>
            <input class="input" id="profileName" maxlength="40" value="${esc(u.name || '')}">
          </div>
          <div class="field"><label>登录邮箱</label>
            <input class="input" id="profileEmail" type="email" maxlength="120" value="${esc(u.email || '')}">
            <div class="hint">邮箱只作为登录标识，不会发验证邮件；可用用户名或邮箱登录。</div>
          </div>
          <div class="field"><label>头像</label>
            <input class="input" id="profileFile" type="file" accept="image/png,image/jpeg,image/webp">
            <div class="hint">会裁剪成 160×160 的小图；支持 PNG/JPEG/WebP。</div>
          </div>
          <button class="btn sm" id="profileClear">清除头像</button>
          ${(state.teamStatus || {}).team_mode ? '<button class="btn sm" id="profilePw">修改密码…</button>' : ''}
        </div>
        <div class="modal-foot">
          <button class="btn" id="profileCancel">取消</button>
          <button class="btn primary" id="profileSave">保存</button>
        </div>
      </div>
    </div>`;
  let avatar = u.avatar || '';
  $('#profileFile').onchange = async (e) => {
    try {
      avatar = await avatarFromFile(e.target.files[0]);
      $('#profileAvatar').innerHTML = pictureHtml($('#profileName').value, avatar);
    } catch (err) { toast(err.message, 4000); }
  };
  $('#profileName').oninput = () => {
    $('#profileAvatar').innerHTML = pictureHtml($('#profileName').value, avatar);
  };
  $('#profileClear').onclick = () => {
    avatar = '';
    $('#profileAvatar').innerHTML = pictureHtml($('#profileName').value, '');
  };
  if ($('#profilePw')) $('#profilePw').onclick = () => openChangePassword();
  $('#profileCancel').onclick = () => { root.innerHTML = ''; };
  $('#profileSave').onclick = async () => {
    try {
      const r = await api('/api/team/profile', {
        method: 'POST', body: JSON.stringify({
          name: $('#profileName').value.trim(),
          email: $('#profileEmail').value.trim(),
          avatar,
        }),
      });
      state.teamStatus = { ...(state.teamStatus || {}), user: r.user };
      renderSideUser();
      root.innerHTML = '';
      toast('个人资料已保存');
    } catch (e) { toast(e.message, 4000); }
  };
}

async function ensureTeamServer() {
  if (navigator.onLine === false) {
    throw new Error('当前离线：密码必须连接团队服务器才能修改，避免多端不同步');
  }
  const token = authToken();
  if (!token) throw new Error('登录已失效，请重新登录后再修改密码');
  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), 4000);
  try {
    const r = await fetch('/api/team/status', {
      cache: 'no-store',
      headers: { 'X-Auth-Token': token },
      signal: ctrl.signal,
    });
    if (!r.ok) throw new Error('无法连接团队服务器，密码未修改');
    const d = await r.json();
    if (!d.team_mode) throw new Error('团队服务未启用，密码未修改');
    if (!d.user) throw new Error('登录已失效，请重新登录后再修改密码');
    return d;
  } catch (e) {
    if (e && e.name === 'AbortError') {
      throw new Error('连接团队服务器超时，密码未修改');
    }
    throw e;
  } finally {
    clearTimeout(timer);
  }
}

function openChangePassword() {
  ensureTeamServer().then(() => {
    _openChangePasswordForm();
  }).catch((e) => toast(e.message || '无法连接团队服务器', 4000));
}

function _openChangePasswordForm() {
  const root = $('#modalRoot');
  root.innerHTML = `
    <div class="modal-mask">
      <div class="modal" style="width:min(420px,94vw)">
        <div class="modal-head"><h3>修改密码</h3><p>必须连接团队服务器；修改后其他设备上的登录会失效</p></div>
        <div class="modal-body">
          <div class="field"><label>当前密码</label>
            <input class="input" id="pwCurrent" type="password" autocomplete="current-password"></div>
          <div class="field"><label>新密码（至少 8 位）</label>
            <input class="input" id="pwNew" type="password" autocomplete="new-password"></div>
          <div class="field"><label>确认新密码</label>
            <input class="input" id="pwConfirm" type="password" autocomplete="new-password"></div>
          <div class="hint">离线时不会提交；改完密码后所有设备需要用新密码重新登录。</div>
        </div>
        <div class="modal-foot">
          <button class="btn" id="pwCancel">取消</button>
          <button class="btn primary" id="pwSave">保存</button>
        </div>
      </div>
    </div>`;
  $('#pwCancel').onclick = () => { root.innerHTML = ''; };
  $('#pwSave').onclick = async () => {
    const current = $('#pwCurrent').value;
    const next = $('#pwNew').value;
    if (next !== $('#pwConfirm').value) return toast('两次新密码不一致');
    if (next.length < 8) return toast('新密码至少 8 位');
    try {
      await ensureTeamServer();
      await api('/api/team/password', {
        method: 'POST', body: JSON.stringify({ current, new: next }),
      });
      root.innerHTML = '';
      toast('密码已修改，其他设备需要重新登录');
    } catch (e) { toast(e.message, 4000); }
  };
}

function showTempPassword(username, password) {
  const root = $('#modalRoot');
  root.innerHTML = `
    <div class="modal-mask"><div class="modal" style="width:min(420px,94vw)">
      <div class="modal-head"><h3>临时密码</h3><p>${esc(username)} 的旧密码已失效</p></div>
      <div class="modal-body">
        <input class="input" id="tempPw" readonly value="${esc(password)}" style="font-family:var(--mono)">
        <div class="hint">请把这个临时密码安全地发给成员；登录后可在个人资料里修改。</div>
      </div>
      <div class="modal-foot"><button class="btn primary" id="tempPwClose">知道了</button></div>
    </div></div>`;
  const input = $('#tempPw');
  input.onclick = () => { input.select(); document.execCommand('copy'); toast('已复制临时密码'); };
  $('#tempPwClose').onclick = () => { root.innerHTML = ''; };
}

function toast(msg, ms = 2600) {
  const el = $('#toast');
  // 删除字幕后的「撤销」按钮不能被后续小提示顶掉
  if (el.querySelector('#toastUndo')) {
    let extra = el.querySelector('.toast-extra');
    if (!extra) {
      extra = document.createElement('div');
      extra.className = 'toast-extra';
      extra.style.cssText = 'font-size:12px;opacity:.75;margin-top:2px';
      el.appendChild(extra);
    }
    extra.textContent = msg;
    clearTimeout(extra._t);
    extra._t = setTimeout(() => { try { extra.remove(); } catch (e) {} }, ms);
    el.classList.add('show');
    return;
  }
  el.textContent = msg;
  el.classList.add('show');
  clearTimeout(el._t);
  el._t = setTimeout(() => el.classList.remove('show'), ms);
}

/* 带「撤销」按钮的提示：误删一条字幕可以马上恢复 */
function toastUndo(msg, onUndo, ms = 7000) {
  const el = $('#toast');
  el.innerHTML = `<span>${esc(msg)}</span><button class="toast-act" id="toastUndo">撤销</button>`;
  el.classList.add('show');
  clearTimeout(el._t);
  const restore = () => { el.classList.remove('show'); el.innerHTML = ''; };
  const btn = $('#toastUndo');
  if (btn) btn.onclick = () => { restore(); if (onUndo) onUndo(); };
  el._t = setTimeout(restore, ms);
}

const basename = (p) => String(p || '').split(/[\\/]/).pop();

/* 把 "1:23" / "23:45" / "1:23:45" / "5025"（秒）解析成秒，解析不了返回 null */
function parseTimeInput(raw) {
  const s = String(raw || '').trim();
  if (!s) return null;
  const parts = s.split(':').map(x => Number(x.trim()));
  if (!parts.length || parts.length > 3) return null;      // 最多 时:分:秒
  if (parts.some(p => !Number.isFinite(p) || p < 0)) return null;
  let sec = 0;
  for (const p of parts) sec = sec * 60 + p;
  return sec;
}

function fmtDur(sec) {
  sec = Math.max(0, Math.round(sec || 0));
  const h = Math.floor(sec / 3600), m = Math.floor((sec % 3600) / 60), s = sec % 60;
  return h ? `${h}:${String(m).padStart(2, '0')}:${String(s).padStart(2, '0')}`
           : `${m}:${String(s).padStart(2, '0')}`;
}

function fmtMs(ms) {
  // 先四舍五入到 0.1 秒再拆分，避免 59.96s 显示成 0:60.0
  const tenths = Math.max(0, Math.round((Number(ms) || 0) / 100));
  const h = Math.floor(tenths / 36000);
  const m = Math.floor((tenths % 36000) / 600);
  const s = (tenths % 600) / 10;
  const ss = s.toFixed(1).padStart(4, '0');
  return h > 0 ? `${h}:${String(m).padStart(2, '0')}:${ss}` : `${m}:${ss}`;
}

function splitTime(ms) {
  const tenths = Math.max(0, Math.round((Number(ms) || 0) / 100));
  return {
    h: Math.floor(tenths / 36000),
    m: Math.floor((tenths % 36000) / 600),
    s: (tenths % 600) / 10,
  };
}

/* 把常见的底层报错翻成人话，别把 Python 异常原文丢给用户 */
function friendlyError(msg) {
  const m = String(msg || '');
  if (/getaddrinfo|11001|Name or service not known/i.test(m)) {
    return '地址解析失败：请检查「接口地址 / 监听地址」有没有填错（不要带空格）';
  }
  if (/rejected|10061|Connection refused|拒绝/i.test(m)) {
    return '连不上服务：请确认软件还在运行（被关掉的话重新打开）';
  }
  if (/timed out|timeout|超时/i.test(m)) {
    return '请求超时：网络太慢或服务没响应，稍后重试';
  }
  if (/ENOSPC|No space left|磁盘空间/i.test(m)) {
    return '磁盘空间不足：清理一下再试（设置 → 清理垃圾文件）';
  }
  if (/ffmpeg/i.test(m) && /找不|not found|No such file/i.test(m)) {
    return '找不到 ffmpeg：程序文件可能被杀毒软件清理了，请重装软件';
  }
  return m;
}

async function api(path, opts = {}) {
  const headers = { 'Content-Type': 'application/json', ...(opts.headers || {}) };
  const token = authToken();
  if (token) headers['X-Auth-Token'] = token;
  const res = await fetch(path, { ...opts, headers });
  let data = null;
  try { data = await res.json(); } catch (e) { data = {}; }
  if (res.status === 401) {
    showLogin();
    throw new Error('需要登录');
  }
  if (!res.ok || data.error) {
    throw new Error(friendlyError(data.error || `请求失败 (${res.status})`));
  }
  return data;
}

async function _teamStatus() {
  try {
    const token = authToken();
    const r = await fetch('/api/team/status', {
      cache: 'no-store',
      headers: token ? { 'X-Auth-Token': token } : {},
    });
    const d = await r.json();
    state.teamStatus = d;
    return d;
  } catch (e) {
    return null;
  }
}

function _loginShell(title, sub, fields, button) {
  const root = $('#modalRoot');
  root.innerHTML = `
    <div class="auth-screen" data-login="1">
      <div class="auth-card">
        <div class="auth-brand">字幕工坊 <span>TEAM</span></div>
        <h3>${esc(title)}</h3>
        <p>${esc(sub)}</p>
        <div class="auth-fields">${fields}</div>
        <button class="btn primary auth-submit" id="loginOk">${esc(button)}</button>
        <div class="auth-foot">素材只在本机/工作室服务器处理</div>
      </div>
    </div>`;
}

async function showLogin() {
  if (loginShown) return;
  loginShown = true;
  const st = await _teamStatus();
  const invite = (location.pathname.match(/^\/invite\/([^/]+)$/) || [])[1] || '';
  if (invite) return showInviteAccept(decodeURIComponent(invite));
  if (st && st.needs_setup) return showTeamSetup();
  if (st && !st.team_mode) return showLegacyLogin();
  return showAccountLogin();
}

function showLegacyLogin() {
  _loginShell('需要登录', '输入访问密码',
    '<input class="input" id="loginPw" type="password" placeholder="访问密码" autocomplete="current-password">',
    '登录');
  const submit = async () => {
    try {
      const res = await fetch('/api/login', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ password: $('#loginPw').value }),
      });
      const d = await res.json().catch(() => ({}));
      if (res.ok && d.token) {
        saveAuthToken(d.token, true);
        loginShown = false;
        location.reload();
      } else toast(d.error || '密码错误', 3000);
    } catch (e) { toast('登录失败', 3000); }
  };
  $('#loginOk').onclick = submit;
  $('#loginPw').onkeydown = (e) => { if (e.key === 'Enter') submit(); };
  setTimeout(() => $('#loginPw') && $('#loginPw').focus(), 50);
}

function showAccountLogin() {
  const remember = localStorage.getItem('substudio_remember') !== '0';
  _loginShell('登录团队工作区', '使用用户名或邮箱登录',
    '<input class="input" id="loginEmail" type="text" placeholder="用户名 / 邮箱" autocomplete="username">'
    + '<input class="input" id="loginPw" type="password" placeholder="密码" autocomplete="current-password" style="margin-top:10px">'
    + `<label class="auth-remember"><input type="checkbox" id="loginRemember" ${remember ? 'checked' : ''}> 自动登录（30 天）</label>`
    + '<div class="hint" style="font-size:11.5px">忘记密码请联系 Owner/管理员在「团队成员」里重置。</div>',
    '登录');
  const submit = async () => {
    try {
      const remember = !!($('#loginRemember') && $('#loginRemember').checked);
      const res = await fetch('/api/login', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ username: $('#loginEmail').value.trim(),
          password: $('#loginPw').value, remember }),
      });
      const d = await res.json().catch(() => ({}));
      if (res.ok && d.token) {
        saveAuthToken(d.token, remember);
        loginShown = false;
        location.reload();
      } else toast(d.error || '登录失败', 3000);
    } catch (e) { toast('登录失败', 3000); }
  };
  $('#loginOk').onclick = submit;
  $('#loginPw').onkeydown = (e) => { if (e.key === 'Enter') submit(); };
  setTimeout(() => $('#loginEmail') && $('#loginEmail').focus(), 50);
}

function showTeamSetup() {
  _loginShell('启用团队协作', '创建 Owner 账号；现有项目会自动归入这个工作区',
    '<input class="input" id="setupName" placeholder="你的名字 / 工作室名">'
    + '<input class="input" id="setupUser" placeholder="登录用户名（英文/数字）" style="margin-top:10px">'
    + '<input class="input" id="setupEmail" type="email" placeholder="邮箱（可选，用于登录）" style="margin-top:10px">'
    + '<input class="input" id="setupPw" type="password" placeholder="密码（至少 6 位）" style="margin-top:10px">',
    '创建 Owner 并启用');
  const submit = async () => {
    try {
      const res = await fetch('/api/team/enable', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ name: $('#setupName').value.trim(),
          username: $('#setupUser').value.trim(),
          email: $('#setupEmail').value.trim(), password: $('#setupPw').value }),
      });
      const d = await res.json().catch(() => ({}));
      if (res.ok && d.token) {
        saveAuthToken(d.token, true);
        loginShown = false;
        location.href = '/';
      } else toast(d.error || '启用失败', 4000);
    } catch (e) { toast('启用失败', 4000); }
  };
  $('#loginOk').onclick = submit;
  $('#setupPw').onkeydown = (e) => { if (e.key === 'Enter') submit(); };
  setTimeout(() => $('#setupName') && $('#setupName').focus(), 50);
}

function showInviteAccept(token) {
  _loginShell('加入团队工作区', '设置你的账号；角色由邀请人指定',
    '<input class="input" id="inviteName" placeholder="你的名字">'
    + '<input class="input" id="inviteEmail" type="email" placeholder="登录邮箱" style="margin-top:10px">'
    + '<input class="input" id="invitePw" type="password" placeholder="密码（至少 6 位）" style="margin-top:10px">',
    '接受邀请');
  const submit = async () => {
    try {
      const res = await fetch('/api/team/accept', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ invite: token, name: $('#inviteName').value.trim(),
          email: $('#inviteEmail').value.trim(), password: $('#invitePw').value }),
      });
      const d = await res.json().catch(() => ({}));
      if (res.ok && d.token) {
        saveAuthToken(d.token, true);
        loginShown = false;
        location.href = '/';
      } else toast(d.error || '邀请无效', 4000);
    } catch (e) { toast('邀请无效', 4000); }
  };
  $('#loginOk').onclick = submit;
  $('#invitePw').onkeydown = (e) => { if (e.key === 'Enter') submit(); };
  setTimeout(() => $('#inviteName') && $('#inviteName').focus(), 50);
}

async function quitFlow() {
  try {
    await api('/api/quit', { method: 'POST', body: JSON.stringify({}) });
    document.body.innerHTML = '<div style="padding:60px;text-align:center;font-family:sans-serif;color:#444">'
      + '<h2>字幕工坊已退出</h2><p>可以直接关闭这个窗口了。任务已停止。</p></div>';
    setTimeout(() => { try { window.close(); } catch (e) {} }, 400);
    return;
  } catch (e) {
    const msg = String(e.message || '');
    if (!/任务在运行/.test(msg)) { toast(msg || '退出失败', 4000); return; }
    quitDialog(msg);
  }
}

function quitDialog(msg) {
  const root = $('#modalRoot');
  const trayOn = !(state.settings && state.settings.app && state.settings.app.tray === false);
  root.innerHTML = `
    <div class="modal-mask">
      <div class="modal" style="width:min(520px,92vw)">
        <div class="modal-head"><h3>还有任务在运行</h3>
          <p>${esc(msg)}</p></div>
        <div class="modal-body">
          <div class="hint" style="margin:0">退出会停止这些任务；也可以收进托盘，让它们在后台继续跑。</div>
        </div>
        <div class="modal-foot">
          <button class="btn" id="qCancel">取消</button>
          <div class="grow"></div>
          ${trayOn ? '<button class="btn" id="qTray">收进托盘继续跑</button>' : ''}
          <button class="btn danger" id="qQuit">停止并退出</button>
        </div>
      </div>
    </div>`;
  $('#qCancel').onclick = () => { root.innerHTML = ''; };
  if ($('#qTray')) $('#qTray').onclick = () => {
    root.innerHTML = '';
    toast('已收进托盘，可在系统托盘图标（右下角）恢复', 6000);
    setTimeout(() => { try { window.close(); } catch (e) {} }, 500);
  };
  $('#qQuit').onclick = async () => {
    try {
      await api('/api/quit', { method: 'POST', body: JSON.stringify({ force: true }) });
      document.body.innerHTML = '<div style="padding:60px;text-align:center;font-family:sans-serif;color:#444">'
        + '<h2>字幕工坊已退出</h2><p>任务已停止，可以关闭这个窗口了。</p></div>';
      setTimeout(() => { try { window.close(); } catch (e) {} }, 400);
    } catch (e) { toast(e.message || '退出失败', 4000); }
  };
}

function setView(v) {
  state.view = v;
  if (v !== 'job') stopJobPoll();
  syncAssistantVisibility();
}

function stopJobPoll() {
  state.pollGen = (state.pollGen || 0) + 1;
  clearTimeout(state.pollTimer);
  state.pollTimer = null;
}

function syncAssistantVisibility() {
  const show = state.view === 'review';
  const b = $('#btnAssistant');
  if (b) b.style.display = show ? '' : 'none';
  if (!show) {
    const p = $('#aiPanel');
    if (p) p.classList.add('hidden');
  }
}

/* 媒体元素（<video>/<audio>）带不上自定义请求头，统一用 ?token= 传鉴权 */
function mediaUrl(path) {
  const token = authToken();
  if (!token) return path;
  return path + (path.includes('?') ? '&' : '?') + 'token=' + encodeURIComponent(token);
}

function videoSrc(p) {
  const base = `/api/projects/${p.id}/video${(p.layout && p.layout.preview_ready) ? '?preview=1' : ''}`;
  return mediaUrl(base);
}

/* ---------------------------------------------------------------- 侧栏 */
function renderSide() {
  syncAssistantVisibility();
  renderSideUser();
  const list = $('#sideList');
  if (!list) return;
  const cols0 = state.collections || [];
  const sig = state.cid + '|' + cols0.map(c => `${c.id}:${c.name}:${c.count}:${c.duration}:${c.running || 0}:${c.queued || 0}:${c.failed || 0}:${c.finished || 0}`).join('|');
  if (sig === state.sideSig) return;      // 内容没变就别重建 DOM（否则点击会被吞）
  state.sideSig = sig;
  list.innerHTML = '';
  const cols = state.collections || [];
  if (!cols.length) {
    list.innerHTML = '<div class="muted" style="padding:10px;font-size:12px">还没有项目</div>';
    return;
  }
  for (const c of cols) {
    const el = document.createElement('div');
    const activeColl = state.cid === c.id;
    el.className = 'proj-item' + (activeColl ? ' active' : '');
    const status = collStatusText(c);
    el.innerHTML = `<div class="proj-name">${esc(c.name)}</div>
      <div class="proj-meta">${status} · ${c.count || 0} 个视频 · ${fmtDur(c.duration)}</div>`;
    el.onclick = () => openCollection(c.id);
    list.appendChild(el);
  }
}

async function loadProjects() {
  const [r, c] = await Promise.all([api('/api/projects'), api('/api/collections')]);
  state.projects = r.projects || [];
  state.collections = c.collections || [];
  renderSide();
}

/* ---------------------------------------------------------------- 首页 */
/* 首页顶部的一条环境自检：ffmpeg / 模型 / 显卡是否就绪，一句话能看懂 */
function envStrip() {
  const h = state.health || {};
  const ready = (h.models || []).filter(m => m.ready).length;
  const items = [
    [!!h.ffmpeg, h.ffmpeg ? 'ffmpeg 就绪' : 'ffmpeg 缺失，无法处理视频'],
    [ready > 0, ready ? `语音模型 ${ready} 个已就绪` : '语音模型首次使用时自动下载'],
    [!!h.cuda, h.cuda ? '显卡加速可用' : 'CPU 处理（较慢）'],
  ];
  return `<div class="env-strip">`
    + items.map(([ok, text]) =>
      `<span class="env-item ${ok ? 'ok' : 'warn'}">${ok ? '✓' : '!'} ${esc(text)}</span>`).join('')
    + `<span class="grow"></span><button class="btn sm ghost" id="envFix">环境检查 / 设置</button></div>`;
}

async function openSettingsView(scope, focus) {
  try {
    state.settings = await api('/api/settings');
    state.settingsScope = scope || 'project';
    state.settingsFocus = focus || '';
    state.view = 'settings';
    stopJobPoll();
    settingsView();
  } catch (e) { toast(e.message || '打不开设置', 4000); }
}

function scrollSettingsFocus() {
  const id = state.settingsFocus;
  if (!id) return;
  state.settingsFocus = '';
  setTimeout(() => {
    const el = document.getElementById(id);
    if (el && el.scrollIntoView) el.scrollIntoView({ behavior: 'smooth', block: 'start' });
  }, 120);
}

async function openOnboardingWizard() {
  let s = state.settings;
  if (!s) {
    try { s = await api('/api/settings'); state.settings = s; }
    catch (e) { return toast('无法读取设置', 5000); }
  }
  const h = state.health || {};
  const cuda = !!h.cuda;
  const ready = (h.models || []).filter(m => m.ready).length;
  const root = $('#modalRoot');
  root.innerHTML = `
    <div class="modal-mask">
      <div class="modal" style="width:min(760px,94vw)">
        <div class="modal-head">
          <h3>第一次使用：先选运行路线</h3>
          <p>按这台电脑和你的用途选一个，之后还能在设置里改。</p>
        </div>
        <div class="modal-body">
          <div class="hint" style="margin-bottom:12px">
            当前环境：${cuda ? 'NVIDIA 显卡加速可用' : '未检测到 NVIDIA 显卡，CPU 会慢一些'} ·
            已安装模型 ${ready} 个
          </div>
          <div class="onboard-routes">
            <button class="onboard-route" data-route="high">
              <b>① 质量优先（本机）</b>
              <span>有显卡优先；自动选择更适合的模型。</span>
              <small>识别：自动 + 质量优先；实时字幕：自动 + GPU</small>
            </button>
            <button class="onboard-route" data-route="light">
              <b>② 轻量本机（CPU）</b>
              <span>没有显卡或内存较小；先用 SenseVoice。</span>
              <small>识别：SenseVoice；实时字幕：SenseVoice + CPU</small>
            </button>
            <button class="onboard-route" data-route="live">
              <b>③ 只做实时字幕</b>
              <span>看直播/开会，先不配置视频项目模型。</span>
              <small>打开实时字幕配置和提示词 / Skill</small>
            </button>
            <button class="onboard-route" data-route="translate">
              <b>④ 只做视频翻译</b>
              <span>已有视频/字幕，先配置翻译服务。</span>
              <small>打开视频项目翻译设置</small>
            </button>
          </div>
        </div>
        <div class="modal-foot">
          <button class="btn ghost" id="onboardWizardLater">稍后自己配</button>
        </div>
      </div>
    </div>`;
  const close = () => { root.innerHTML = ''; };
  $('#onboardWizardLater').onclick = close;
  root.querySelectorAll('[data-route]').forEach(btn => {
    btn.onclick = async () => {
      const route = btn.dataset.route;
      try {
        if (route === 'high' || route === 'light') {
          const asr = Object.assign({}, s.asr || {}, route === 'high'
            ? { engine: 'auto', auto_mode: 'quality' }
            : { engine: 'sensevoice', auto_mode: 'speed' });
          const liveAsr = Object.assign({}, (s.live || {}).asr || {}, route === 'high'
            ? { engine: 'auto', device: 'auto' }
            : { engine: 'sensevoice', device: 'cpu' });
          await api('/api/settings', {
            method: 'POST',
            body: JSON.stringify({ asr, live: { asr: liveAsr } }),
          });
          state.settings = await api('/api/settings');
          close();
          toast(route === 'high' ? '已设为质量优先' : '已设为轻量本机');
          openSettingsView('project', 'secAsr');
        } else if (route === 'live') {
          close();
          openSettingsView('live', 'liveSecAsrPrompt');
        } else {
          close();
          openSettingsView('project', 'secTranslate');
        }
      } catch (e) { toast(e.message, 5000); }
    };
  });
}

const DEMO_SCENES = [
  {
    kicker: '01 / 开始',
    title: '新建项目',
    desc: '把视频拖进首页，或点「新建项目」。单机版无需登录，打开就能用。',
    html: `
      <div class="demo-app">
        <aside class="demo-side">
          <div class="demo-logo">字</div>
          <div class="demo-side-btn active" data-demo-target>＋ 新建项目</div>
          <div class="demo-side-btn">☰ 全部项目</div>
          <div class="demo-side-label">项目</div>
          <div class="demo-side-muted">还没有项目</div>
          <div class="demo-side-bottom"><span class="demo-dot">本</span> 本地用户</div>
        </aside>
        <main class="demo-main">
          <div class="demo-topbar"><span>字幕工坊</span><span class="demo-pill">单机版</span></div>
          <div class="demo-drop">
            <div class="demo-drop-icon">🎬</div>
            <b>把视频拖到这里</b>
            <span>自动识别语音 / 读取内嵌字幕 · 翻译成中文字幕</span>
            <i>选择视频文件</i>
          </div>
          <div class="demo-onboard">
            <b>第一次使用？按这 4 步配置</b>
            <div class="demo-onboard-row">
              <span>① 检查模型</span><span>② 配置翻译</span><span>③ 设置字幕样式</span><span>④ 开始做视频</span>
            </div>
          </div>
        </main>
      </div>
      <div class="demo-focus" data-demo-focus></div>
      <div class="demo-tip">点这里开始</div>`,
  },
  {
    kicker: '02 / 配置',
    title: '视频项目配置',
    desc: '先选翻译服务，再检查识别引擎和字幕样式。实时字幕和视频项目是两套独立配置。',
    html: `
      <div class="demo-app">
        <aside class="demo-side">
          <div class="demo-logo">字</div>
          <div class="demo-side-btn active">⚙ 设置</div>
          <div class="demo-side-label">配置范围</div>
          <div class="demo-side-muted">🎧 实时字幕配置</div>
          <div class="demo-side-muted">🎬 视频项目配置</div>
        </aside>
        <main class="demo-main demo-settings">
          <div class="demo-settings-head"><b>视频项目配置</b><span>保存配置</span></div>
          <div class="demo-tabs"><span class="active">翻译服务</span><span>语音识别</span><span>字幕样式</span><span>并行处理</span></div>
          <div class="demo-form">
            <div class="demo-label">翻译方式</div>
            <div class="demo-select" data-demo-target>自动（有 Key 用大模型 / 本机 Ollama / 免费接口）⌄</div>
            <div class="demo-row"><div><div class="demo-label">模型名</div><div class="demo-input">deepseek-chat</div></div><div><div class="demo-label">API Key</div><div class="demo-input">••••••••••</div></div></div>
            <div class="demo-hint">提示词 / Skill / 术语表只对支持的大模型生效</div>
          </div>
          <div class="demo-model-row"><span>主力识别</span><b>自动</b><span>辅助模型</span><b>标点 / 说话人</b></div>
        </main>
      </div>
      <div class="demo-focus" data-demo-focus></div>
      <div class="demo-tip">先检查翻译，再检查模型</div>`,
  },
  {
    kicker: '03 / 实时字幕',
    title: '捕获系统声音',
    desc: '选择扬声器 Loopback、翻译模式、源语言和目标语言，点开始。',
    html: `
      <div class="demo-app">
        <aside class="demo-side">
          <div class="demo-logo">字</div>
          <div class="demo-side-btn active">🎧 实时字幕</div>
          <div class="demo-side-muted">提示词 / Skill</div>
          <div class="demo-side-muted">导出历史字幕</div>
        </aside>
        <main class="demo-main demo-live">
          <div class="demo-topbar"><b>实时字幕</b><span class="demo-pill live">等待开始</span></div>
          <div class="demo-live-grid">
            <div class="demo-live-panel">
              <div class="demo-label">系统声音来源</div><div class="demo-select">扬声器 (Realtek) [Loopback] ⌄</div>
              <div class="demo-label">模式</div><div class="demo-select">翻译模式（源语言 → 目标语言）⌄</div>
              <div class="demo-label">源语言 / 目标语言</div><div class="demo-select">中文 → 简体中文</div>
              <div class="demo-start" data-demo-target>开始实时字幕</div>
            </div>
            <div class="demo-live-stage">
              <div class="demo-wave"></div>
              <div class="demo-wait">等待声音…</div>
            </div>
          </div>
        </main>
      </div>
      <div class="demo-focus" data-demo-focus></div>
      <div class="demo-tip">点「开始实时字幕」</div>`,
  },
  {
    kicker: '04 / 屏幕字幕',
    title: '只显示当前一句',
    desc: '置顶字幕窗可以直接盖在直播/播放器上，可拖动、调透明度；历史只留在主界面，不挡直播。',
    html: `
      <div class="demo-screen">
        <div class="demo-video-bg"><span>直播 / 播放器画面</span></div>
        <div class="demo-overlay">
          <div class="demo-overlay-src">今天我们打这个新副本。</div>
          <div class="demo-overlay-dst">We're taking on the new dungeon today.</div>
        </div>
        <div class="demo-screen-note">屏幕字幕：只显示当前一句</div>
        <div class="demo-history-panel">
          <b>历史字幕</b>
          <div>上一句 · 留在主界面</div>
          <div>再上一句 · 可导出 SRT</div>
          <span>不上屏</span>
        </div>
      </div>
      <div class="demo-tip">拖动字幕窗 · Esc 关闭 · 背景透明度可设 0</div>`,
  },
  {
    kicker: '05 / 审核',
    title: '需复核与批量纠错',
    desc: '低置信、语速过快、过长、未翻译会集中到「需复核」；批量纠错先看 diff，再勾选应用。',
    html: `
      <div class="demo-app">
        <aside class="demo-side">
          <div class="demo-logo">字</div>
          <div class="demo-side-btn active">字幕审核</div>
          <div class="demo-side-muted">视频预览</div>
          <div class="demo-side-muted">时间轴</div>
        </aside>
        <main class="demo-main demo-review">
          <div class="demo-topbar"><b>审核页</b><span class="demo-pill warn">需复核 3</span></div>
          <div class="demo-tabs"><span>全部 24</span><span class="active" data-demo-target>需复核 3</span><span>未审 8</span></div>
          <div class="demo-diff-row">
            <span class="demo-idx">12</span>
            <div><div class="demo-src">他说明天再来。</div><div class="demo-diff">他说明天<b>在</b>来。</div></div>
            <span class="demo-chip">识别不确定</span>
          </div>
          <div class="demo-diff-row">
            <span class="demo-idx">13</span>
            <div><div class="demo-src">这个技能很强。</div><div class="demo-diff">This skill is <b>very strong</b>.</div></div>
            <span class="demo-chip">语速过快</span>
          </div>
          <div class="demo-batch-bar"><span>批量纠错</span><i>先看 diff · 勾选后应用</i></div>
        </main>
      </div>
      <div class="demo-focus" data-demo-focus></div>
      <div class="demo-tip">先处理「需复核」，再批量纠错</div>`,
  },
  {
    kicker: '06 / 时间轴',
    title: '自动分轨 / 按说话人分轨',
    desc: '有说话人信息时，一键把每个说话人放到自己的轨道；也可以按时间重叠自动分轨。',
    html: `
      <div class="demo-app">
        <aside class="demo-side">
          <div class="demo-logo">字</div>
          <div class="demo-side-btn active">字幕审核</div>
          <div class="demo-side-muted">时间轴</div>
        </aside>
        <main class="demo-main demo-timeline">
          <div class="demo-topbar"><b>字幕时间轴</b><span class="demo-pill">3 条轨道</span><span class="demo-btn" data-demo-target>按说话人分轨</span></div>
          <div class="demo-ruler"><span>00:00</span><span>00:10</span><span>00:20</span><span>00:30</span></div>
          <div class="demo-track"><b>说话人1</b><i style="left:18px;width:160px"></i><i style="left:340px;width:150px"></i></div>
          <div class="demo-track"><b>说话人2</b><i style="left:200px;width:120px"></i><i style="left:510px;width:130px"></i></div>
          <div class="demo-track"><b>说话人3</b><i style="left:660px;width:150px"></i></div>
          <div class="demo-playhead"></div>
        </main>
      </div>
      <div class="demo-focus" data-demo-focus></div>
      <div class="demo-tip">说话人分轨后，字幕不会挤在一起</div>`,
  },
  {
    kicker: '07 / 导出',
    title: '生成视频或字幕',
    desc: '审核完可以生成带字幕视频、软字幕 MKV、SRT/Excel；实时字幕历史也能单独导出 SRT。',
    html: `
      <div class="demo-app">
        <aside class="demo-side">
          <div class="demo-logo">字</div>
          <div class="demo-side-btn active">导出</div>
        </aside>
        <main class="demo-main demo-export">
          <div class="demo-topbar"><b>导出</b><span class="demo-pill ok">可以生成</span></div>
          <div class="demo-export-grid">
            <div class="demo-export-card"><span>SRT</span><b>字幕文件</b><small>给播放器 / 平台</small></div>
            <div class="demo-export-card active"><span>MP4</span><b>带字幕视频</b><small>直接发布</small></div>
            <div class="demo-export-card"><span>MKV</span><b>软字幕</b><small>可开关字幕</small></div>
          </div>
          <div class="demo-export-note">✓ 字幕已按时间轴写入 · 可先预览再导出</div>
        </main>
      </div>
      <div class="demo-tip">先预览，再生成</div>`,
  },
];

function openDemoTourMock() {
  const root = $('#modalRoot');
  let index = 0;
  let playing = true;
  let timer = null;
  root.innerHTML = `
    <div class="demo-mask">
      <div class="demo-shell">
        <div class="demo-head">
          <div><b>字幕工坊 · 完整演示</b><span>从新建到实时字幕、审核、分轨和导出</span></div>
          <button class="demo-close" id="demoClose" title="关闭">×</button>
        </div>
        <div class="demo-stage" id="demoStage">
          ${DEMO_SCENES.map((s, i) => `<section class="demo-scene ${i === 0 ? 'active' : ''}" data-demo-scene="${i}">${s.html}</section>`).join('')}
        </div>
        <div class="demo-caption">
          <div class="demo-caption-main">
            <span class="demo-kicker" id="demoKicker">${DEMO_SCENES[0].kicker}</span>
            <b id="demoTitle">${DEMO_SCENES[0].title}</b>
            <p id="demoDesc">${DEMO_SCENES[0].desc}</p>
          </div>
          <div class="demo-count"><b id="demoIndex">1</b> / ${DEMO_SCENES.length}</div>
        </div>
        <div class="demo-controls">
          <button class="demo-btn" id="demoPrev">‹ 上一步</button>
          <button class="demo-btn primary" id="demoPlay">暂停</button>
          <button class="demo-btn" id="demoNext">下一步 ›</button>
          <div class="demo-progress"><i id="demoBar"></i></div>
        </div>
        <div class="demo-dots" id="demoDots">
          ${DEMO_SCENES.map((s, i) => `<button data-demo-jump="${i}" class="${i === 0 ? 'active' : ''}" title="${s.title}"></button>`).join('')}
        </div>
      </div>
    </div>`;
  const stage = $('#demoStage');
  const scenes = $$('.demo-scene', stage);
  const dots = $$('#demoDots button');
  const positionFocus = () => {
    const scene = scenes[index];
    if (!scene) return;
    const focus = scene.querySelector('[data-demo-focus]');
    const target = scene.querySelector('[data-demo-target]');
    if (!focus) return;
    if (!target) { focus.style.display = 'none'; return; }
    const sr = scene.getBoundingClientRect();
    const tr = target.getBoundingClientRect();
    focus.style.display = 'block';
    focus.style.left = `${tr.left - sr.left - 4}px`;
    focus.style.top = `${tr.top - sr.top - 4}px`;
    focus.style.width = `${tr.width + 8}px`;
    focus.style.height = `${tr.height + 8}px`;
  };
  const clear = () => { if (timer) { clearTimeout(timer); timer = null; } };
  const schedule = () => {
    clear();
    if (!playing) return;
    timer = setTimeout(() => {
      if (index < DEMO_SCENES.length - 1) { index += 1; render(); }
      else { playing = false; $('#demoPlay').textContent = '重播'; }
    }, 6500);
  };
  const render = () => {
    scenes.forEach((el, i) => el.classList.toggle('active', i === index));
    dots.forEach((el, i) => el.classList.toggle('active', i === index));
    const s = DEMO_SCENES[index];
    $('#demoKicker').textContent = s.kicker;
    $('#demoTitle').textContent = s.title;
    $('#demoDesc').textContent = s.desc;
    $('#demoIndex').textContent = String(index + 1);
    $('#demoPlay').textContent = playing ? '暂停' : (index === DEMO_SCENES.length - 1 ? '重播' : '继续');
    $('#demoBar').style.width = `${((index + 1) / DEMO_SCENES.length) * 100}%`;
    requestAnimationFrame(positionFocus);
    setTimeout(positionFocus, 520);
    schedule();
  };
  const go = (n) => {
    index = Math.max(0, Math.min(DEMO_SCENES.length - 1, n));
    if (index === DEMO_SCENES.length - 1 && playing) {
      playing = false;
      $('#demoPlay').textContent = '重播';
    }
    render();
  };
  const onResize = () => positionFocus();
  const close = () => {
    clear();
    document.removeEventListener('keydown', onKey);
    window.removeEventListener('resize', onResize);
    root.innerHTML = '';
  };
  const onKey = (e) => {
    if (!$('.demo-mask')) return;
    if (e.key === 'Escape') close();
    else if (e.key === 'ArrowRight') { e.preventDefault(); go(index + 1); }
    else if (e.key === 'ArrowLeft') { e.preventDefault(); go(index - 1); }
    else if (e.key === ' ') { e.preventDefault(); $('#demoPlay').click(); }
  };
  $('#demoClose').onclick = close;
  $('#demoPrev').onclick = () => go(index - 1);
  $('#demoNext').onclick = () => go(index + 1);
  $('#demoPlay').onclick = () => {
    if (!playing && index === DEMO_SCENES.length - 1) {
      index = 0;
      playing = true;
    } else {
      playing = !playing;
    }
    render();
  };
  dots.forEach(d => d.onclick = () => go(Number(d.dataset.demoJump)));
  document.addEventListener('keydown', onKey);
  window.addEventListener('resize', onResize);
  render();
}

function waitForUi(selector, timeout = 5000) {
  return new Promise((resolve, reject) => {
    const deadline = Date.now() + timeout;
    const tick = () => {
      const el = document.querySelector(selector);
      if (el && el.getBoundingClientRect().width > 0) return resolve(el);
      if (Date.now() > deadline) return reject(new Error('找不到界面元素：' + selector));
      setTimeout(tick, 80);
    };
    tick();
  });
}

async function waitForTourTarget(step, timeout = 5000) {
  const seen = new Set();
  const selectors = [step.selector].concat(step.fallback || []);
  for (const sel of selectors) {
    if (!sel || seen.has(sel)) continue;
    seen.add(sel);
    try { return await waitForUi(sel, timeout); }
    catch (e) { /* 试下一个兜底目标 */ }
  }
  throw new Error('找不到界面元素：' + step.selector);
}

const REAL_TOUR_STEPS = [
  {
    page: 'home', selector: '#btnNew',
    title: '从首页开始',
    desc: '这是真实首页。点「新建项目」或把视频拖进来，开始做字幕。',
  },
  {
    page: 'settings-project', focus: 'secTranslate', selector: '#secTranslate',
    title: '视频项目：翻译服务',
    desc: '真实设置页。先选翻译服务：自动、免费、DeepSeek、Ollama 或云翻译。',
  },
  {
    page: 'settings-project', focus: 'secAsr', selector: '#asrPacks',
    title: '模型工坊',
    desc: '模型按主力识别、辅助模型、Whisper 多版本分组；按电脑和语言选。',
  },
  {
    page: 'settings-live', focus: 'liveSecAsrPrompt', selector: '#liveCfgAsrPrompt',
    title: '实时字幕：识别提示词 / Skill',
    desc: '实时字幕和视频项目分开配置。这里可以写直播风格、角色名、术语，或选择 Skill。',
  },
  {
    page: 'live', selector: '#liveStart',
    title: '实时字幕页',
    desc: '选择系统声音、模式、语言，点「开始实时字幕」。字幕会进入置顶窗。',
  },
  {
    page: 'project', selector: '#tabs',
    fallback: ['.review', '#btnBatchFix', '#btnTimeline'],
    prepare: async () => {
      const menu = $('#polishMenu');
      if (menu) menu.open = false;
    },
    title: '真实审核页',
    desc: '这是用临时示例项目打开的真实审核页：左边视频，右边字幕列表。',
  },
  {
    page: 'project', selector: '#btnBatchFix',
    fallback: ['#polishMenu', '.review'],
    prepare: async () => {
      const menu = $('#polishMenu');
      if (menu && !menu.open) menu.open = true;
      await waitForUi('#btnBatchFix', 3000);
    },
    title: '批量纠错',
    desc: '对当前筛选或整个项目做 AI 校对；先看 diff，勾选后再写入。',
  },
  {
    page: 'project', selector: '#btnTimeline',
    fallback: ['#timelineCard', '.review'],
    title: '时间轴',
    desc: '打开时间轴，查看字幕在时间上的位置。',
  },
  {
    page: 'project', selector: '#tlSpeakerLane',
    fallback: ['#timelineCard', '#btnTimeline'],
    prepare: async () => {
      const lane = $('#tlSpeakerLane');
      const visible = lane && lane.getBoundingClientRect().width > 0;
      if (!visible) {
        const btn = $('#btnTimeline');
        if (btn) btn.click();
      }
      await waitForUi('#tlSpeakerLane', 4000);
    },
    title: '按说话人分轨',
    desc: '示例项目有 2 个说话人，点这里会把每个说话人放到自己的轨道。',
  },
  {
    page: 'project', selector: '#btnRender',
    fallback: ['.review'],
    title: '导出成片',
    desc: '审核完成后生成带字幕视频；也可以只导出 SRT / Excel / 软字幕。',
  },
  {
    page: 'home', selector: '#btnNew',
    title: '演示完成',
    desc: '这就是真实工作流：新建 → 配置 → 识别/翻译 → 审核 → 分轨 → 导出。',
    final: true,
  },
];

async function openDemoTour() {
  let demo = null;
  const loading = document.createElement('div');
  loading.className = 'tour-loading';
  loading.innerHTML = '<div class="tour-loading-box"><b>正在准备真实演示…</b><span>创建一个临时示例项目，不会动你的数据</span></div>';
  document.body.appendChild(loading);
  try {
    demo = await api('/api/demo/tour', { method: 'POST', body: '{}' });
  } catch (e) {
    loading.remove();
    toast(e.message || '演示项目创建失败', 5000);
    return openDemoTourMock();
  }
  loading.remove();
  const root = document.createElement('div');
  root.id = 'uiTour';
  root.className = 'tour-root';
  root.innerHTML = `
    <div class="tour-spot" id="tourSpot"></div>
    <div class="tour-card" id="tourCard">
      <div class="tour-top"><span class="tour-kicker" id="tourKicker">真实界面导览</span>
        <button class="tour-close" id="tourClose" title="关闭">×</button></div>
      <h3 id="tourTitle"></h3>
      <p id="tourDesc"></p>
      <div class="tour-actions">
        <button class="tour-btn" id="tourPrev">上一步</button>
        <span class="tour-count" id="tourCount"></span>
        <button class="tour-btn primary" id="tourNext">下一步</button>
      </div>
      <div class="tour-hint">真实页面 · 临时示例项目 · 关闭后自动清理</div>
    </div>`;
  document.body.appendChild(root);
  let index = 0;
  let closed = false;
  let busy = false;
  const spot = $('#tourSpot');
  const card = $('#tourCard');
  const position = () => {
    const step = REAL_TOUR_STEPS[index];
    let target = step && step._target;
    if (!target || !target.isConnected) {
      target = step && step.selector ? document.querySelector(step.selector) : null;
    }
    if (!target) {
      spot.style.display = 'none';
      card.classList.add('centered');
      root.classList.add('tour-centered');
      card.style.left = `${Math.max(12, (innerWidth - card.offsetWidth) / 2)}px`;
      card.style.top = `${Math.max(12, (innerHeight - card.offsetHeight) / 2)}px`;
      return;
    }
    card.classList.remove('centered');
    root.classList.remove('tour-centered');
    const r = target.getBoundingClientRect();
    spot.style.display = 'block';
    spot.style.left = `${Math.max(0, r.left - 6)}px`;
    spot.style.top = `${Math.max(0, r.top - 6)}px`;
    spot.style.width = `${r.width + 12}px`;
    spot.style.height = `${r.height + 12}px`;
    const cw = card.offsetWidth || 330;
    const ch = card.offsetHeight || 180;
    const gap = 14;
    let left = r.right + gap;
    if (left + cw > innerWidth - 12) left = r.left - cw - gap;
    if (left < 12) left = Math.min(innerWidth - cw - 12, Math.max(12, r.left));
    let top = Math.min(Math.max(12, r.top), innerHeight - ch - 12);
    card.style.left = `${Math.max(12, left)}px`;
    card.style.top = `${top}px`;
  };
  const render = () => {
    const step = REAL_TOUR_STEPS[index];
    $('#tourKicker').textContent = step.final ? '完成' : `真实界面导览 · ${index + 1}`;
    $('#tourTitle').textContent = step.title;
    $('#tourDesc').textContent = step.desc;
    $('#tourCount').textContent = `${index + 1} / ${REAL_TOUR_STEPS.length}`;
    $('#tourPrev').disabled = index === 0 || busy;
    $('#tourNext').disabled = busy;
    $('#tourNext').textContent = busy ? '加载中…' : (step.final ? '完成' : '下一步');
    requestAnimationFrame(position);
    setTimeout(position, 300);
  };
  const go = async (n) => {
    if (busy) return;
    index = Math.max(0, Math.min(REAL_TOUR_STEPS.length - 1, n));
    const step = REAL_TOUR_STEPS[index];
    if (step.final) {
      if (step.page === 'home') homeView();
      render();
      return;
    }
    busy = true;
    step._target = null;
    render();
    try {
      if (step.page === 'home') {
        homeView();
      } else if (step.page === 'settings-project') {
        await openSettingsView('project', step.focus || '');
      } else if (step.page === 'settings-live') {
        await openSettingsView('live', step.focus || '');
      } else if (step.page === 'live') {
        if (!$('#liveStart')) await liveView();
      } else if (step.page === 'project') {
        // 每一步都从普通审核页重新开始：后退时不要沿用上一步的时间轴/菜单状态
        state.timelineOpen = false;
        const menu = $('#polishMenu');
        if (menu) menu.open = false;
        await openProject(demo.project_id);
      }
      if (step.prepare) await step.prepare();
      // 设置页自己有一个 120ms 的滚动定位；等它结束再定位导览目标
      await new Promise(r => setTimeout(r, 240));
      let target;
      try {
        target = await waitForTourTarget(step, 6000);
      } catch (firstErr) {
        // 后退时偶尔会落在旧页面/旧折叠状态：重新打开目标页，再试一次
        if (step.page === 'project') {
          state.timelineOpen = false;
          const menu = $('#polishMenu');
          if (menu) menu.open = false;
          await openProject(demo.project_id);
          await new Promise(r => setTimeout(r, 240));
          if (step.selector === '#btnBatchFix' && $('#polishMenu')) $('#polishMenu').open = true;
          if (step.selector === '#tlSpeakerLane' && !($('#tlSpeakerLane') || {}).getBoundingClientRect().width) {
            const tb = $('#btnTimeline');
            if (tb) tb.click();
          }
          if (step.prepare) await step.prepare();
          target = await waitForTourTarget(step, 5000);
        } else {
          throw firstErr;
        }
      }
      step._target = target;
      if (target && target.scrollIntoView) target.scrollIntoView({ block: 'center', behavior: 'auto' });
      await new Promise(r => setTimeout(r, 220));
    } catch (e) {
      step._target = null;
      toast('这一步页面还在加载，已跳过高亮；可以点“下一步”继续。', 4200);
    } finally {
      busy = false;
      render();
    }
  };
  const close = async () => {
    if (closed) return;
    closed = true;
    document.removeEventListener('keydown', onKey);
    window.removeEventListener('resize', onResize);
    window.removeEventListener('scroll', onResize, true);
    root.remove();
    try { homeView(); } catch (e) {}
    if (demo) {
      try { await api('/api/demo/tour/cleanup', { method: 'POST', body: '{}' }); } catch (e) {}
    }
  };
  const onResize = () => position();
  const onKey = (e) => {
    if (e.key === 'Escape') { e.preventDefault(); close(); }
    else if (e.key === 'ArrowRight') { e.preventDefault(); go(index + 1); }
    else if (e.key === 'ArrowLeft') { e.preventDefault(); go(index - 1); }
  };
  $('#tourClose').onclick = close;
  $('#tourPrev').onclick = () => { if (index > 0) go(index - 1); };
  $('#tourNext').onclick = () => {
    if (REAL_TOUR_STEPS[index].final) return close();
    go(index + 1);
  };
  document.addEventListener('keydown', onKey);
  window.addEventListener('resize', onResize);
  window.addEventListener('scroll', onResize, true);
  await go(0);
}

function homeView() {
  main().innerHTML = `
    <div class="page">
      <div class="dropzone" id="dz">
        <div style="font-size:34px;line-height:1">🎬</div>
        <h3 style="margin:12px 0 4px;font-size:16px">把视频拖到这里</h3>
        <p class="muted" style="margin:0 0 14px;font-size:12.5px">
          自动识别语音 / 读取内嵌字幕 · 翻译成中文字幕 · 生成带字幕的视频
        </p>
        <button class="btn primary" id="btnPick">选择视频文件</button>
        <div class="muted" style="margin-top:12px;font-size:11.5px">
          支持 mp4 / mkv / mov / avi / wmv / flv / webm / ts 等 20+ 种格式
          <a href="#" id="fmtMore" style="margin-left:4px">查看全部</a>
        </div>
        <div id="fmtList" class="fmt-list hidden"></div>
        <div class="muted" style="margin-top:8px;font-size:11.5px">视频只在本机处理，不会上传到任何服务器</div>
      </div>
      ${!((state.teamStatus || {}).team_mode) && !localStorage.getItem('substudio_onboard_hidden') ? `
      <div class="onboard-card" id="onboardCard">
        <div class="onboard-head">
          <div>
            <h3>第一次使用？按这 4 步配置</h3>
            <p class="muted">单机版无需登录。先检查模型和翻译，再做第一条字幕。</p>
          </div>
          <button class="btn ghost sm" id="onboardHide">不再显示</button>
        </div>
        <div class="onboard-grid">
          <button class="onboard-step" data-settings="project" data-focus="secAsr">
            <span class="onboard-num">1</span>
            <b>检查模型与 GPU</b>
            <small>设置 → 视频项目配置 → 语音识别</small>
          </button>
          <button class="onboard-step" data-settings="project" data-focus="secTranslate">
            <span class="onboard-num">2</span>
            <b>配置翻译</b>
            <small>自动 / 免费 / DeepSeek / Ollama</small>
          </button>
          <button class="onboard-step" data-settings="project" data-focus="secSubtitle">
            <span class="onboard-num">3</span>
            <b>设置字幕样式</b>
            <small>字体、字号、颜色、描边</small>
          </button>
          <button class="onboard-step" data-settings="live">
            <span class="onboard-num">4</span>
            <b>开始做视频 / 实时字幕</b>
            <small>新建项目，或打开 🎧 实时字幕</small>
          </button>
        </div>
        <div class="onboard-foot">
          <button class="btn primary sm" id="onboardNew">＋ 新建第一个项目</button>
          <button class="btn sm" id="onboardDemo">▶ 观看完整演示</button>
          <button class="btn sm" id="onboardRecommend">按电脑推荐</button>
          <button class="btn sm" id="onboardLive">🎧 试试实时字幕</button>
          <button class="btn ghost sm" id="onboardHelp">查看完整使用说明</button>
        </div>
      </div>` : ''}
      <div id="queueCard" style="margin-top:16px"></div>
      <div style="height:18px"></div>
      ${envStrip()}
      <div style="height:18px"></div>
      <div class="side-label" style="padding-left:0">项目（每个项目可包含多个视频）</div>
      <div class="grid" id="grid"></div>
    </div>`;

  const grid = $('#grid');
  const cols = state.collections || [];
  if (!cols.length) {
    grid.innerHTML = `<div class="empty" style="grid-column:1/-1;padding:40px">
      <div style="font-size:13px">项目会显示在这里：一个项目可以放多集视频，批量处理</div></div>`;
  } else {
    for (const c of cols) {
      const card = document.createElement('div');
      card.className = 'card proj-card';
      const status = collStatusText(c);
      card.innerHTML = `<button class="card-del" title="删除项目">×</button>
        <h3>${esc(c.name)}</h3>
        <div class="meta"><span>${status}</span><span>${c.count || 0} 个视频</span><span>${fmtDur(c.duration)}</span>
          ${c.estimate_text ? `<span>预计 ${esc(c.estimate_text)}</span>` : ''}</div>`;
      card.onclick = () => openCollection(c.id);
      card.querySelector('.card-del').onclick = async (e) => {
        e.stopPropagation();
        if (!confirm(`删除项目「${c.name}」及其中 ${c.count || 0} 个视频？\n翻译表和已生成的视频会一起删掉。`)) return;
        try {
          await api(`/api/collections/${c.id}/delete`, { method: 'POST', body: '{}' });
          if (state.cid === c.id) { state.cid = ''; state.collData = null; }
          await loadProjects();
          if (state.view === 'home') homeView();
          toast('已删除');
        } catch (err) { toast(err.message); }
      };
      grid.appendChild(card);
    }
  }

  $$('.onboard-step').forEach(btn => {
    btn.onclick = () => openSettingsView(btn.dataset.settings || 'project', btn.dataset.focus || '');
  });
  if ($('#onboardHide')) $('#onboardHide').onclick = () => {
    localStorage.setItem('substudio_onboard_hidden', '1');
    $('#onboardCard').remove();
  };
  if ($('#onboardNew')) $('#onboardNew').onclick = () => pickAndCreate();
  if ($('#onboardDemo')) $('#onboardDemo').onclick = () => openDemoTour();
  if ($('#onboardRecommend')) $('#onboardRecommend').onclick = () => openOnboardingWizard();
  if ($('#onboardLive')) $('#onboardLive').onclick = () => liveView();
  if ($('#onboardHelp')) $('#onboardHelp').onclick = () => helpView();
  $('#btnPick').onclick = pickAndCreate;
  if ($('#envFix')) {
    $('#envFix').onclick = async () => {
      try {
        state.settings = await api('/api/settings');
        state.view = 'settings';
        settingsView();
      } catch (e) { toast(e.message || '打不开设置', 4000); }
    };
  }
  $('#fmtMore').onclick = (e) => {
    e.preventDefault();
    const el = $('#fmtList');
    el.classList.toggle('hidden');
    if (!el.dataset.filled) {
      el.dataset.filled = '1';
      el.innerHTML = (state.formats || []).map(x => `<span class="fmt-chip">${esc(x)}</span>`).join('');
    }
  };
  const dz = $('#dz');
  dz.ondragover = (e) => { e.preventDefault(); dz.classList.add('over'); };
  dz.ondragleave = () => dz.classList.remove('over');
  dz.ondrop = async (e) => {
    e.preventDefault(); dz.classList.remove('over');
    const files = Array.from(e.dataTransfer.files || []);
    if (files.length) await uploadBatch(files, () => {});
  };
  startQueuePoll();
}


/* AI 配音成片：合成音轨 + 可选烧字幕/保留原声 */
function dubDialog(p) {
  const root = $('#modalRoot');
  root.innerHTML = `
    <div class="modal-mask">
      <div class="modal" style="width:min(560px,94vw)">
        <div class="modal-head"><h3>AI 配音成片</h3>
          <p>用本地中文 TTS 把每条译文读出来，替换原音轨，输出新的 mp4</p></div>
        <div class="modal-body">
          <label class="flex" style="font-size:13px">
            <input type="checkbox" id="dubBurn" checked> 同时把字幕烧进画面（推荐，出片即是成片）
          </label>
          <label class="flex" style="font-size:13px;margin-top:8px">
            <input type="checkbox" id="dubBg"> 保留原声当背景（音乐/环境声压低到 18%）
          </label>
          <div class="hint" style="margin-top:10px">
            首次使用会下载配音模型（约 150MB）。只支持中文译文；
            配音按字幕时间轴摆放，句子比时间槽长会自动提速，不会截断。
          </div>
        </div>
        <div class="modal-foot">
          <button class="btn" id="dubCancel">取消</button>
          <button class="btn primary" id="dubOk">开始配音</button>
        </div>
      </div>
    </div>`;
  $('#dubCancel').onclick = () => root.innerHTML = '';
  $('#dubOk').onclick = async () => {
    const body = { burn_subs: $('#dubBurn').checked, keep_bg: $('#dubBg').checked };
    root.innerHTML = '';
    try {
      await api(`/api/projects/${p.id}/dub`, { method: 'POST', body: JSON.stringify(body) });
      toast('已开始配音，完成后可在「打开输出文件夹」里找到');
      setView('job');
      jobView();
      startJobPoll(p.id);
    } catch (e) { toast(e.message, 5000); }
  };
}

/* 应用内文件夹浏览器：不依赖系统对话框，打包后也能用 */
async function folderPickerDialog(startPath, onPick) {
  const root = $('#modalRoot');
  let cur = startPath || '';
  let last = { path: '', parent: '', dirs: [], drives: [], videos: 0 };

  const render = async () => {
    let r;
    try {
      r = await api('/api/browse?path=' + encodeURIComponent(cur));
    } catch (e) {
      return toast(e.message || '读不了这个文件夹', 5000);
    }
    if (r.error) return toast(r.error, 5000);
    last = r;
    const drives = (r.drives || []).map(d =>
      `<button class="fp-row" data-path="${esc(d)}">💽 ${esc(d)}</button>`).join('');
    const dirs = (r.dirs || []).map(d =>
      `<button class="fp-row" data-path="${esc(d.path)}">📁 ${esc(d.name)}</button>`).join('');
    root.innerHTML = `
      <div class="modal-mask">
        <div class="modal" style="width:min(680px,94vw)">
          <div class="modal-head"><h3>选择文件夹</h3>
            <p>选一个文件夹，导入其中所有视频（含子文件夹）</p></div>
          <div class="modal-body">
            <div class="fp-path">${cur ? esc(cur) : '此电脑'}</div>
            <div class="fp-list">
              ${cur ? '' : drives}
              ${dirs || (cur ? '<div class="muted" style="font-size:12px;padding:8px">这里没有子文件夹</div>' : '')}
            </div>
            <div class="muted" style="font-size:12px;margin-top:8px">
              当前文件夹直接包含 <b>${r.videos || 0}</b> 个视频（子文件夹里的会在导入时一起扫描）
            </div>
          </div>
          <div class="modal-foot">
            <button class="btn" id="fpUp" ${cur ? '' : 'disabled'}>↑ 上级</button>
            <div class="grow"></div>
            <button class="btn" id="fpCancel">取消</button>
            <button class="btn primary" id="fpOk" ${cur ? '' : 'disabled'}>选择此文件夹</button>
          </div>
        </div>
      </div>`;
    root.querySelectorAll('.fp-row').forEach(b => {
      b.onclick = () => { cur = b.dataset.path; render(); };
    });
    $('#fpCancel').onclick = () => { root.innerHTML = ''; };
    $('#fpUp').onclick = () => {
      if (!last.parent) { cur = ''; }
      else cur = last.parent;
      render();
    };
    $('#fpOk').onclick = () => {
      if (!cur) return toast('先进入一个文件夹再选');
      root.innerHTML = '';
      onPick(cur);
    };
  };
  render();
}

/* ---------------------------------------------------------------- 项目（一个项目多个视频） */
function collStatusText(c) {
  if (!c) return '';
  if (c.running) return '处理中';
  if (c.queued) return '排队中';
  if (c.count && c.finished >= c.count) return '已完成';
  if (c.failed) return '有失败';
  return '待处理';
}

async function goHome() {
  stopJobPoll();
  state.openSeq = (state.openSeq || 0) + 1;
  clearTimeout(state.collTimer);
  state.collGen = (state.collGen || 0) + 1;   // 作废还在飞的旧项目轮询
  state.openCollSeq = (state.openCollSeq || 0) + 1;
  state.collBusy = null;
  state.view = 'home';
  syncAssistantVisibility();
  state.cid = null;
  state.collData = null;
  state.sel = new Set();
  await loadProjects();
  homeView();
  renderSide();
}

async function openCollection(cid) {
  stopJobPoll();
  state.openSeq = (state.openSeq || 0) + 1;   // 作废还在飞的项目页请求
  clearTimeout(state.collTimer);
  const seq = (state.openCollSeq = (state.openCollSeq || 0) + 1);
  if (state.cid !== cid) state.sel = new Set();
  let r;
  try {
    r = await api('/api/collections/' + cid);
  } catch (err) {
    toast('打开项目失败：' + (err.message || err), 4000);
    return;
  }
  if (seq !== state.openCollSeq) return;   // 快速连点 A→B，别让 A 的旧响应覆盖 B
  state.cid = cid;
  state.collData = r;
  state.collBusy = null;
  setView('collection');
  collectionView(true);      // 刚切过来必须重绘（不能因为数据没变就跳过）
  renderSide();
  startCollPoll(cid);
}

function collVideoStatus(v) {
  return ({
    running: '处理中', queued: '排队中', review: '待审核', done: '已完成',
    failed: '失败', cancelled: '已取消', rendering: '渲染中', created: '待处理',
    translating: '翻译中', paused: '已暂停', pausing: '正在暂停',
  })[v.status] || v.status;
}

function collectionView(force) {
  const r = state.collData || { collection: {}, videos: [], estimate: {} };
  const c = r.collection || {};
  const vids = r.videos || [];
  const viewSig = JSON.stringify([c.id, c.name, r.estimate_text,
    vids.map(v => [v.id, v.status, v.title, v.seg_count, v.duration])]);
  if (!force && state.view === 'collection' && viewSig === state.collViewSig) {
    updateSelBar();                       // 只刷新勾选条，不重建整页
    return;
  }
  state.collViewSig = viewSig;
  const dur = vids.reduce((a, v) => a + (Number(v.duration) || 0), 0);
  const est = r.estimate || {};
  const remain = (est.remaining && est.remaining < est.total) ? ` · 还剩约 ${esc(r.remain_text || '')}` : '';
  main().innerHTML = `
    <div class="page">
      <div class="review-head">
        <div class="review-title">
          <div class="review-name">${esc(c.name || '项目')}</div>
          <div class="review-meta muted">
            ${vids.length} 个视频 · 总时长 ${fmtDur(dur)} · 预计 ${esc(r.estimate_text || '—')}${remain}
          </div>
        </div>
        <div class="review-actions">
          <button class="btn" id="btnAddVideos">＋ 添加视频</button>
          <details class="menu" id="batchMenu">
            <summary class="btn" title="对项目里的视频批量操作">批量操作 ▾</summary>
            <div class="menu-body">
              <button id="btnSelTodo" title="勾选所有还没完成的视频">全选未完成</button>
              <button id="btnSelProcessed" title="勾选已有字幕、处理过或已完成审核的视频">全选已处理</button>
              <button id="btnSelUnprocessed" title="勾选还没有字幕的视频">全选未处理</button>
              <button id="btnSelAll" title="勾选全部视频">全选所有</button>
              <button id="btnSelClear" title="清空勾选">清除选择</button>
              <div class="menu-sep"></div>
              <button id="btnBatchCancel" style="color:#d64545" title="取消所有排队/处理中的视频">取消全部</button>
            </div>
          </details>
          <button class="btn" id="btnCollMore" title="项目名称 / 批量默认设置 / 删除项目">项目设置</button>
          <button class="btn" id="btnBatchPause" title="暂停批量处理和批量导出；当前正在跑的视频做完后停">暂停批量</button>
          <button class="btn" id="btnBatchExport" title="只导出有字幕的视频，显示预计时间">批量导出</button>
          <button class="btn primary" id="btnBatchRun">批量处理</button>
        </div>
      </div>
      <div class="selbar hidden" id="selBar">
        <span class="muted">已选 <b id="selCount">0</b> 个 <span id="selSummary"></span></span>
        <button class="btn sm" id="selRetrans" title="保留原文，只重跑翻译">重新翻译</button>
        <button class="btn sm" id="selRegen" title="清空字幕，从头识别+翻译">重新生成</button>
        <button class="btn sm" id="selRender" title="把选中有字幕的视频都导出成片">导出视频</button>
        <button class="btn sm" id="selCancel" title="取消选中视频的处理">取消处理</button>
        <div class="grow"></div>
        <button class="btn sm ghost" id="selClear2">清除选择</button>
      </div>
      <div class="dropzone small" id="collDrop">
        <span>把视频 / 文件夹拖到这里加入项目</span>
      </div>
      <div id="videoList"></div>
    </div>`;
  renderVideoList(vids);
  updateVideoProgress(vids);

  $('#btnAddVideos').onclick = () => addVideosDialog(c.id);  $('#btnBatchRun').onclick = () => runVideos(c.id);
  $('#btnCollMore').onclick = () => collMoreMenu(c);
  $('#btnBatchExport').onclick = () => openBatchExport(null);
  const syncBatchPause = async () => {
    try {
      const q = await api('/api/queue');
      const b = $('#btnBatchPause');
      if (b) b.textContent = q.paused ? '继续批量' : '暂停批量';
    } catch (e) {}
  };
  $('#btnBatchPause').onclick = async () => {
    try {
      const q = await api('/api/queue');
      const pause = !q.paused;
      await api(`/api/collections/${c.id}/batch`, {
        method: 'POST', body: JSON.stringify({ op: pause ? 'pause' : 'resume' }),
      });
      toast(pause ? '已暂停：当前视频做完后停下，排队的不会开始' : '已继续批量', 4000);
      syncBatchPause();
    } catch (e) { toast(e.message, 5000); }
  };
  syncBatchPause();
  const batchOp = async (op, ids, confirmText) => {
    if (confirmText && !confirm(confirmText)) return;
    try {
      const body = { op };
      if (ids && ids.length) body.ids = ids;
      const r = await api(`/api/collections/${c.id}/batch`, {
        method: 'POST', body: JSON.stringify(body),
      });
      const n = (r.started || []).length;
      const sk = (r.skipped || []).length;
      toast(n
        ? `已提交 ${n} 个视频${sk ? `，跳过 ${sk} 个` : ''}`
        : (sk ? `没有可处理的视频，已跳过 ${sk} 个` : '没有符合条件的视频'), 5000);
      state.sel = new Set();
      openCollection(c.id);
      loadProjects();
    } catch (e) { toast(e.message, 5000); }
  };
  const sel = () => Array.from(state.sel || []);
  const picked = () => vids.filter(v => sel().includes(v.id));
  const batchStats = () => {
    const p = picked();
    const busy = p.filter(v => isBusyStatus(v.status));
    const rest = p.filter(v => !isBusyStatus(v.status));
    const processed = rest.filter(v => int(v.seg_count) > 0);
    const unprocessed = rest.filter(v => !(int(v.seg_count) > 0));
    return { total: p.length, busy: busy.length, processed: processed.length,
             unprocessed: unprocessed.length };
  };
  const int = (v) => { try { return parseInt(v || 0, 10) || 0; } catch (e) { return 0; } };
  const runBatch = (op) => {
    const s = batchStats();
    if (!s.total) return toast('先勾选要处理的视频');
    let text = '';
    if (op === 'retranslate') {
      if (!s.processed) return toast('选中的视频都还没有字幕，不能重新翻译；请先批量处理或重新生成');
      text = `已选 ${s.total} 个视频：\n已处理 ${s.processed} 个，未处理 ${s.unprocessed} 个，处理中 ${s.busy} 个。\n\n重新翻译只处理已处理的 ${s.processed} 个（保留原文）。\n未处理 ${s.unprocessed} 个没有字幕，处理中 ${s.busy} 个会跳过。\n\n继续？`;
    } else if (op === 'render') {
      if (!s.processed) return toast('选中的视频都还没有字幕，不能导出；请先处理或重新生成');
      text = `已选 ${s.total} 个视频：\n有字幕可导出 ${s.processed} 个，未处理 ${s.unprocessed} 个，处理中 ${s.busy} 个。\n\n只导出有字幕的 ${s.processed} 个；\n未处理 ${s.unprocessed} 个不会导出，处理中 ${s.busy} 个会跳过。\n\n继续？`;
    } else if (op === 'regenerate') {
      const can = s.total - s.busy;
      if (!can) return toast('选中的视频都在处理中，请先等完成或取消处理');
      text = `已选 ${s.total} 个视频：\n已处理 ${s.processed} 个（会清空字幕重新识别），未处理 ${s.unprocessed} 个（会开始识别），处理中 ${s.busy} 个（跳过）。\n\n继续？`;
    } else if (op === 'cancel') {
      text = `取消选中的 ${s.total} 个视频的处理？`;
    }
    batchOp(op, sel(), text);
  };
  function openBatchExport(selectedIds) {
    const pool = (selectedIds && selectedIds.length)
      ? vids.filter(v => selectedIds.includes(v.id)) : vids;
    const busy = pool.filter(v => isBusyStatus(v.status));
    const exportable = pool.filter(v => !isBusyStatus(v.status) && int(v.seg_count) > 0);
    const unprocessed = pool.filter(v => !isBusyStatus(v.status) && !(int(v.seg_count) > 0));
    if (!exportable.length) {
      return toast('没有已处理、带字幕的视频可以导出；请先批量处理');
    }
    const exported = exportable.filter(v => v.exported);
    const estimateSecs = exportable.reduce((sum, v) => {
      const r = v.estimate && Number(v.estimate.render);
      return sum + (Number.isFinite(r) && r > 0 ? r : Math.max(1, Number(v.duration || 0) * 0.4));
    }, 0);
    const root = $('#modalRoot');
    root.innerHTML = `
      <div class="modal-mask">
        <div class="modal" style="width:min(560px,94vw)">
          <div class="modal-head"><h3>批量导出视频</h3><p>只导出已经有字幕的视频；未处理和处理中的会跳过</p>
            <button class="modal-x" id="bexpX">×</button></div>
          <div class="modal-body">
            <div class="hint" style="margin-bottom:12px">
              已选 ${pool.length} 个：可导出 <b>${exportable.length}</b> 个
              ${exported.length ? `，其中已导出 <b>${exported.length}</b> 个` : ''}；
              未处理 ${unprocessed.length} 个，处理中 ${busy.length} 个会跳过。
            </div>
            <div class="hint">预计约 <b>${fmtDur(estimateSecs)}</b>（按当前字幕和电脑性能估算，实际可能略有出入）。</div>
            ${exported.length ? `<label class="flex" style="margin-top:12px;font-size:13px">
              <input type="checkbox" id="bexpReexport">
              <span>重新导出已导出的 ${exported.length} 个视频；不勾选则只导出未导出的</span>
            </label>` : ''}
          </div>
          <div class="modal-foot">
            <button class="btn" id="bexpCancel">取消</button>
            <button class="btn primary" id="bexpStart">开始导出</button>
          </div>
        </div>
      </div>`;
    $('#bexpX').onclick = $('#bexpCancel').onclick = () => { root.innerHTML = ''; };
    $('#bexpStart').onclick = () => {
      const again = !!(document.querySelector('#bexpReexport') && document.querySelector('#bexpReexport').checked);
      const ids = exportable.filter(v => again || !v.exported).map(v => v.id);
      if (!ids.length) return toast('没有未导出的视频；要重新导出请勾选上面的选项', 5000);
      root.innerHTML = '';
      batchOp('render', ids, null);
    };
  }

  $('#btnSelTodo').onclick = () => selectVideos(vids.filter(v => !['done', 'review'].includes(v.status)));
  $('#btnSelProcessed').onclick = () => selectVideos(vids.filter(v => int(v.seg_count) > 0));
  $('#btnSelUnprocessed').onclick = () => selectVideos(vids.filter(v => !(int(v.seg_count) > 0)));
  $('#btnSelAll').onclick = () => selectVideos(vids);
  $('#btnSelClear').onclick = () => selectVideos([]);
  if ($('#selClear2')) $('#selClear2').onclick = () => selectVideos([]);
  $('#btnBatchCancel').onclick = () => batchOp('cancel', null,
    '取消项目里所有排队 / 处理中的视频？');
  if ($('#selRetrans')) $('#selRetrans').onclick = () => runBatch('retranslate');
  if ($('#selRegen')) $('#selRegen').onclick = () => runBatch('regenerate');
  if ($('#selRender')) $('#selRender').onclick = () => openBatchExport(sel());
  if ($('#selCancel')) $('#selCancel').onclick = () => runBatch('cancel');
  updateSelBar();

  const dz = $('#collDrop');
  dz.ondragover = (e) => { e.preventDefault(); dz.classList.add('over'); };
  dz.ondragleave = () => dz.classList.remove('over');
  dz.ondrop = async (e) => {
    e.preventDefault(); dz.classList.remove('over');
    const files = Array.from(e.dataTransfer.files || []);
    if (!files.length) return;
    await uploadIntoCollection(c.id, files);
  };
}

function renderVideoList(vids) {
  const box = $('#videoList');
  if (!box) return;
  if (!vids.length) {
    box.innerHTML = `<div class="empty" style="padding:40px">
      <div style="font-size:13px">还没有视频。点「＋ 添加视频」，或把文件拖到上面的框里</div></div>`;
    return;
  }
  box.innerHTML = '';
  vids.forEach(v => {
    const row = document.createElement('div');
    const st = v.status || 'created';
    const paused = ['paused', 'pausing'].includes(st);
    const running = ['running', 'queued', 'rendering', 'translating', 'paused', 'pausing'].includes(st);
    const finished = ['review', 'done'].includes(st);
    const exported = !!v.exported;
    const canOpenReview = finished || exported;
    row.className = 'vrow';
    row.dataset.id = v.id;
    const checked = state.sel && state.sel.has(v.id);
    if (checked) row.classList.add('sel');
    const estTxt = v.estimate_text ? `预计 ${v.estimate_text}` : '';
    row.innerHTML = `
      <label class="vchk" title="勾选后可以批量操作"><input type="checkbox" data-id="${v.id}"></label>
      <div class="vmain">
        <div class="vname" data-detail="${v.id}" style="cursor:pointer">${esc(v.name)}</div>
        <div class="vmeta muted">${fmtDur(v.duration)}${estTxt ? ' · ' + esc(estTxt) : ''}
          · ${v.seg_count || 0} 条字幕${v.updated_at ? ' · ' + new Date(v.updated_at * 1000).toLocaleString() : ''}</div>
        ${running ? `<div class="vbar"><i style="width:${Math.round((v.progress || 0) * 100)}%"></i></div>
          <div class="vmeta muted vstage">${esc(v.stage || '')} ${v.message ? '· ' + esc(v.message) : ''}</div>` : ''}
      </div>
      <span class="chip ${exported || st === 'done' ? 'ok' : st === 'failed' ? 'bad' : ''}">${exported && !running ? '已导出' : collVideoStatus(v)}</span>
      <div class="vacts">
        ${paused ? `<button class="btn sm" data-act="resume">继续</button>
                   <button class="btn sm" data-act="cancel">取消</button>` :
          running ? `<button class="btn sm" data-act="pause">暂停</button>
                     <button class="btn sm" data-act="cancel">取消</button>` :
          `<button class="btn sm" data-act="run">${st === 'created' ? '开始' : '重跑'}</button>`}
        <button class="btn sm" data-act="detail">详情</button>
        <button class="btn sm" data-act="settings">设置</button>
        ${canOpenReview ? '<button class="btn sm" data-act="open">字幕</button>' : ''}
        <button class="btn sm ghost" data-act="del" title="从项目里移除">×</button>
      </div>`;
    row.querySelectorAll('button[data-act]').forEach(b => {
      b.onclick = async (e) => {
        e.stopPropagation();
        const act = b.dataset.act;
        if (act === 'detail') openVideoIntro(v.id);
        else if (act === 'open') openProject(v.id);
        else if (act === 'settings') videoSettingsDialog(v, state.cid);
        else if (act === 'run') runVideos(state.cid, [v.id]);
        else if (act === 'pause' || act === 'resume') {
          try {
            await api(`/api/projects/${v.id}/${act}`, { method: 'POST', body: '{}' });
            toast(act === 'pause' ? '暂停请求已发送' : '已继续');
            await loadProjects();
            openCollection(state.cid);
          } catch (err) { toast(err.message); }
        }
        else if (act === 'cancel') {
        try { await api(`/api/projects/${v.id}/cancel`, { method: 'POST', body: '{}' }); toast('已取消'); await loadProjects(); openCollection(state.cid); }
          catch (err) { toast(err.message); }
        } else if (act === 'del') {
          if (!confirm(`把这个视频从项目里移除？\n「${v.name}」的翻译表和成片会一起删掉。`)) return;
          try {
            await api('/api/projects/' + v.id, { method: 'DELETE' });
            openCollection(state.cid);
            loadProjects();
          } catch (err) { toast(err.message); }
        }
      };
    });
    const chk = row.querySelector('.vchk input');
    if (chk) {
      chk.checked = checked;
      chk.onclick = (e) => e.stopPropagation();
      chk.onchange = () => {
        if (!state.sel) state.sel = new Set();
        if (chk.checked) state.sel.add(v.id); else state.sel.delete(v.id);
        row.classList.toggle('sel', chk.checked);
        updateSelBar();
      };
    }
    row.querySelector('.vchk').onclick = (e) => e.stopPropagation();
    const vname = row.querySelector('.vname');
    if (vname) vname.onclick = (e) => { e.stopPropagation(); canOpenReview ? openProject(v.id) : openVideoIntro(v.id); };
    row.onclick = () => canOpenReview ? openProject(v.id) : openVideoIntro(v.id);
    box.appendChild(row);
  });
}

function updateSelBar() {
  const bar = $('#selBar');
  if (!bar) return;
  const sel = state.sel || new Set();
  const n = sel.size;
  if ($('#selCount')) $('#selCount').textContent = String(n);
  bar.classList.toggle('hidden', n === 0);
  const vids = (state.collData && state.collData.videos) || [];
  const picked = vids.filter(v => sel.has(v.id));
  const busyN = picked.filter(v => isBusyStatus(v.status)).length;
  const processedN = picked.filter(v => !isBusyStatus(v.status) && parseInt(v.seg_count || 0, 10) > 0).length;
  const unprocessedN = Math.max(0, picked.length - busyN - processedN);
  const exportedN = picked.filter(v => !!v.exported).length;
  if ($('#selSummary')) {
    $('#selSummary').textContent = picked.length
      ? `（已处理 ${processedN} · 未处理 ${unprocessedN} · 处理中 ${busyN}${exportedN ? ` · 已导出 ${exportedN}` : ''}）` : '';
  }
  for (const id of ['selRetrans', 'selRegen', 'selRender', 'selCancel']) {
    const btn = $('#' + id);
    if (!btn) continue;
    btn.disabled = false;
    if (!btn.dataset.baseTitle) btn.dataset.baseTitle = btn.title;
    btn.title = busyN
      ? `选中的视频里有 ${busyN} 个正在处理，提交时会自动跳过`
      : btn.dataset.baseTitle;
  }
}

function updateVideoProgress(vids) {
  const rows = new Map();
  document.querySelectorAll('#videoList .vrow').forEach(r => rows.set(r.dataset.id, r));
  for (const v of vids) {
    const row = rows.get(v.id);
    if (!row) continue;
    const bar = row.querySelector('.vbar i');
    if (bar) bar.style.width = Math.round((v.progress || 0) * 100) + '%';
    const stage = row.querySelector('.vstage');
    if (stage) {
      stage.textContent = `${v.stage || ''}${v.message ? ' · ' + v.message : ''}`;
    }
  }
}

function selectVideos(list) {
  state.sel = new Set((list || []).map(v => v.id));
  const vids = (state.collData && state.collData.videos) || [];
  renderVideoList(vids);
  updateVideoProgress(vids);
  updateSelBar();
}

function startCollPoll(cid) {
  clearTimeout(state.collTimer);
  const gen = (state.collGen = (state.collGen || 0) + 1);
  const tick = async () => {
    if (gen !== state.collGen || state.view !== 'collection' || state.cid !== cid) return;
    try {
      const r = await api('/api/collections/' + cid);
      if (gen !== state.collGen || state.cid !== cid) return;
      state.collData = r;
      if (state.view === 'collection') collectionView();
      updateVideoProgress(r.videos || []);
      const busy = (r.videos || []).some(
        v => ['running', 'queued', 'rendering', 'translating', 'paused', 'pausing'].includes(v.status));
      // 侧栏/首页只在忙碌状态变化时刷新，别每 1.5 秒拉一次 169KB 的项目列表
      if (state.collBusy !== busy) {
        state.collBusy = busy;
        await loadProjects();
      }
      state.collTimer = setTimeout(tick, busy ? 1500 : 5000);
    } catch (e) {
      state.collTimer = setTimeout(tick, 5000);
    }
  };
  tick();
}

async function runVideos(cid, ids, opts = {}) {
  try {
    const body = ids && ids.length ? JSON.stringify({ ids }) : '{}';
    const r = await api(`/api/collections/${cid}/run`, { method: 'POST', body });
    const n = (r.started || []).length;
    toast(n ? `已开始处理 ${n} 个视频` : '没有需要处理的视频', 3000);
    if (opts.navigate !== false) openCollection(cid);
    loadProjects();
  } catch (e) { toast(e.message, 5000); }
}

function collMoreMenu(c) {
  const root = $('#modalRoot');
  root.innerHTML = `
    <div class="modal-mask">
      <div class="modal" style="width:min(460px,92vw)">
        <div class="modal-head"><h3>项目设置</h3><p>${esc(c.name)}</p></div>
        <div class="modal-body">
          <div class="field"><label>项目名称</label>
            <input class="input" id="collName" value="${esc(c.name)}"></div>
          <div class="hint">项目名只影响列表显示，不改变视频文件。</div>
          <div class="field" style="margin-top:14px">
            <label>批量默认设置</label>
            <button class="btn" id="collBatchCfg">打开批量设置…</button>
            <div class="hint">模式、语言、原字幕、擦除方式；单个视频可以在项目页里单独覆盖。</div>
          </div>
        </div>
        <div class="modal-foot">
          <button class="btn ghost" id="collDel" style="color:#d64545">删除项目</button>
          <div class="grow"></div>
          <button class="btn" id="collCancel">取消</button>
          <button class="btn primary" id="collSave">保存</button>
        </div>
      </div>
    </div>`;
  $('#collCancel').onclick = () => root.innerHTML = '';
  if ($('#collBatchCfg')) {
    $('#collBatchCfg').onclick = () => { root.innerHTML = ''; batchSettingsDialog(c); };
  }
  $('#collSave').onclick = async () => {
    const name = $('#collName').value.trim();
    if (!name) return toast('名称不能为空');
    await api(`/api/collections/${c.id}/update`, { method: 'POST', body: JSON.stringify({ name }) });
    root.innerHTML = '';
    await loadProjects();
    openCollection(c.id);
  };
  $('#collDel').onclick = async () => {
    if (!confirm(`删除整个项目「${c.name}」？\n里面的视频、翻译表、成片都会删掉。`)) return;
    await api(`/api/collections/${c.id}/delete`, { method: 'POST', body: '{}' });
    root.innerHTML = '';
    state.cid = '';
    await loadProjects();
    setView('home'); homeView();
    toast('已删除项目');
  };
}

/* 往项目里加视频：文件 / 文件夹 / 粘贴路径 / 拖拽 */
async function uploadIntoCollection(cid, files) {
  const paths = [];
  for (let i = 0; i < files.length; i++) {
    try {
      if (files.length > 1) toast(`正在导入 ${i + 1}/${files.length}：${files[i].name}`);
      paths.push(await uploadOne(files[i], i + 1, files.length));
    } catch (e) {
      toast(`${files[i].name}：${e.message}`, 5000);
    }
  }
  if (!paths.length) return;
  await addVideosToCollection(cid, paths);
}

async function addVideosToCollection(cid, paths) {
  try {
    const r = await api(`/api/collections/${cid}/videos`, {
      method: 'POST', body: JSON.stringify({ paths }),
    });
    const n = (r.added || []).length;
    const bad = r.failed || [];
    toast(`已添加 ${n} 个视频` + (bad.length ? `，${bad.length} 个失败` : ''), 4000);
    if (bad.length) {
      setTimeout(() => alert('以下文件没加进去：\n\n'
        + bad.map(f => `${basename(f.path)}：${f.error}`).join('\n')), 120);
    }
    await loadProjects();
    openCollection(cid);
  } catch (e) { toast(e.message, 5000); }
}

function addVideosDialog(cid) {
  const root = $('#modalRoot');
  root.innerHTML = `
    <div class="modal-mask">
      <div class="modal" style="width:min(620px,94vw)">
        <div class="modal-head"><h3>添加视频</h3><p>可以一次加多个，也可以整文件夹导入</p></div>
        <div class="modal-body">
          <div class="pick-drop" id="addDrop">
            <div style="font-size:30px;line-height:1">🎬</div>
            <div style="margin-top:10px;font-weight:600">点击选择文件，或把文件拖进来</div>
            <div class="muted" style="font-size:12px;margin-top:4px">支持 Ctrl / Shift 多选</div>
          </div>
          <input type="file" id="addFileInput" class="hidden" multiple
                 accept="video/*,audio/*,.mkv,.ts,.m2ts,.avi,.wmv,.flv,.rmvb,.mp3,.wav,.m4a,.flac,.aac,.ogg">
          <div class="flex" style="margin-top:12px;gap:8px">
            <button class="btn" id="addFolder">选择文件夹（导入其中所有视频）</button>
          </div>
          <div class="field" style="margin-top:14px">
            <label>或者粘贴本机完整路径（每行一个）</label>
            <textarea class="input" id="addPaths" rows="2" placeholder="例如 D:\\video\\ep01.mkv&#10;一行一个路径"></textarea>
          </div>
          <div id="upWrap2" class="hidden">
            <div class="bar"><i id="upBar2" style="width:0%"></i></div>
            <div class="muted" id="upText2" style="font-size:12px;margin-top:6px"></div>
          </div>
        </div>
        <div class="modal-foot">
          <button class="btn" id="addCancel">取消</button>
          <button class="btn primary" id="addPathsOk">添加路径</button>
        </div>
      </div>
    </div>`;
  const close = () => root.innerHTML = '';
  $('#addCancel').onclick = close;
  $('#addDrop').onclick = () => $('#addFileInput').click();
  $('#addFileInput').onchange = async (e) => {
    const files = Array.from(e.target.files || []);
    close();
    if (files.length) await uploadIntoCollection(cid, files);
  };
  $('#addFolder').onclick = () => {
    close();
    folderPickerDialog('', async (folder) => {
      try {
        toast('正在扫描文件夹…', 2000);
        const rr = await api(`/api/collections/${cid}/videos`, {
          method: 'POST', body: JSON.stringify({ folder }),
        });
        const n = (rr.added || []).length;
        toast(n ? `从文件夹添加了 ${n} 个视频` : '文件夹里没找到视频', 4000);
        await loadProjects();
        openCollection(cid);
      } catch (e) { toast(e.message, 5000); }
    });
  };
  $('#addPathsOk').onclick = async () => {
    const raw = $('#addPaths').value.trim();
    if (!raw) return toast('请先粘贴路径');
    const paths = raw.split(/\r?\n/).map(x => x.trim().replace(/^"|"$/g, '')).filter(Boolean);
    close();
    await addVideosToCollection(cid, paths);
  };
}

/* 项目默认设置 / 单个视频设置：共用同一套表单 */
function skillOptions(cur, withInherit, kind) {
  const want = kind || 'translate';
  let html = withInherit
    ? `<option value="" ${!cur ? 'selected' : ''}>跟随项目</option>
       <option value="none" ${cur === 'none' ? 'selected' : ''}>不使用 Skill</option>`
    : `<option value="" ${!cur ? 'selected' : ''}>不使用</option>`;
  for (const sk of (state.skills || [])) {
    if ((sk.kind || 'translate') !== want) continue;
    html += `<option value="${sk.id}" ${cur === sk.id ? 'selected' : ''}>${esc(sk.name)}</option>`;
  }
  return html;
}

function refreshSkillSelects() {
  const pairs = [['liveCfgAsrSkill', 'asr'], ['liveCfgTrSkill', 'translate']];
  for (const [id, kind] of pairs) {
    const el = document.getElementById(id);
    if (!el) continue;
    const cur = el.value;
    el.innerHTML = skillOptions(cur, false, kind);
    if (cur) el.value = cur;
  }
}

function optsFormHtml(o, p, scope) {
  const isVideo = scope === 'video';
  const tr = o.translate || {};
  const sub = o.subtitle || {};
  const prov = tr.provider || '';
  const prompt = tr.prompt || '';
  const inherit = tr.inherit_prompt !== false;
  const erased = !!o.erase;
  return `
    <div class="row2">
      <div class="field"><label>模式</label>
        <select class="input" id="${p}Mode">
          <option value="translate" ${o.mode !== 'transcribe' ? 'selected' : ''}>翻译</option>
          <option value="transcribe" ${o.mode === 'transcribe' ? 'selected' : ''}>转录（只识别，不翻译）</option>
        </select></div>
      <div class="field"><label>原字幕</label>
        <select class="input" id="${p}Sub">
          <option value="auto" ${(o.use_embedded || 'auto') === 'auto' ? 'selected' : ''}>自动判断</option>
          <option value="yes" ${o.use_embedded === 'yes' ? 'selected' : ''}>内嵌字幕轨</option>
          <option value="hard" ${o.use_embedded === 'hard' ? 'selected' : ''}>画面硬字幕（检测后擦除/避让）</option>
          <option value="ocr" ${o.use_embedded === 'ocr' ? 'selected' : ''}>画面硬字幕（OCR 读字）</option>
          <option value="no" ${o.use_embedded === 'no' ? 'selected' : ''}>没有字幕</option>
        </select></div>
    </div>
    <div class="row2" id="${p}LangRow">
      <div class="field"><label>原语言</label>
        <select class="input" id="${p}Src">${collLangOptions(o.src_lang || 'auto', true)}</select></div>
      <div class="field"><label>翻译成</label>
        <select class="input" id="${p}Dst">${collLangOptions(o.dst_lang || 'zh', false)}</select></div>
    </div>
    <div class="hint hidden" id="${p}TransHint">转录只输出识别到的原文，不需要选语言（识别语言会自动判断）。</div>
    <label class="flex" id="${p}EraseLabel" style="font-size:13px;margin-top:8px;${(o.use_embedded === 'hard' || o.use_embedded === 'ocr') ? '' : 'display:none'}">
      <input type="checkbox" id="${p}Erase" ${erased ? 'checked' : ''}> 擦除原字幕（硬字幕时生效）
    </label>
    <div id="${p}EraseWrap" class="field ${erased ? '' : 'hidden'}" style="margin-top:8px">
      <label>擦除方式</label>
      <select class="input" id="${p}EraseMode">
        <option value="fast" ${(o.erase_mode || 'fast') === 'fast' ? 'selected' : ''}>快速（秒级）</option>
        <option value="ai" ${o.erase_mode === 'ai' ? 'selected' : ''}>无痕 AI（慢，但干净）</option>
      </select>
    </div>
    <details class="adv">
      <summary>高级：识别提示词 / 翻译方式 / 翻译要求 / Skill / 双语</summary>
      <div class="field"><label>语音识别提示词（可选，喂给识别模型）</label>
        <textarea class="input" id="${p}AsrPrompt" rows="2"
          placeholder="例如：人物有 John 和 Mary；这是一部医疗剧；人名保留英文">${esc(o.asr_prompt || '')}</textarea>
        <div class="hint">这是给<b>语音识别</b>用的（Whisper 的 initial_prompt），不是给翻译用的；
          免费翻译接口下也照样生效。可以写多行。</div></div>
      <div class="field"><label>识别 Skill</label>
        <select class="input" id="${p}AsrSkill">${skillOptions(o.asr_skill || '', isVideo, 'asr')}</select>
        <div class="hint">在「设置 → 翻译 Skill」里把类型选成「识别」，就能在这里选；
          识别 Skill 的内容会追加到上面的识别提示词后面。</div></div>
      <div class="field" id="${p}ProviderWrap"><label>翻译方式</label>
        <select class="input" id="${p}Provider">
          <option value="" ${!prov ? 'selected' : ''}>跟随全局设置</option>
          <option value="mymemory" ${prov === 'mymemory' ? 'selected' : ''}>免费接口（无需配置）</option>
          <option value="google_free" ${prov === 'google_free' ? 'selected' : ''}>Google 免费（无需 Key，失败回退微软）</option>
          <option value="microsoft_free" ${prov === 'microsoft_free' ? 'selected' : ''}>微软免费（无需 Key，国内可直连）</option>
          <option value="openai" ${prov === 'openai' ? 'selected' : ''}>大模型 API（设置里填 Key）</option>
          <option value="ollama" ${prov === 'ollama' ? 'selected' : ''}>本地模型（Ollama）</option>
        </select></div>
      ${isVideo ? `<label class="flex" id="${p}InheritWrap" style="font-size:13px">
        <input type="checkbox" id="${p}Inherit" ${inherit ? 'checked' : ''}>
        使用项目的翻译要求（取消勾选就只用下面这个视频自己的）</label>` : ''}
      <div class="field" id="${p}PromptWrap">
        <label>${isVideo ? '本视频的翻译要求（可留空，会在项目要求后面追加）' : '项目翻译要求（整体提示词）'}</label>
        <textarea class="input" id="${p}Prompt" rows="3"
          placeholder="例如：这是医疗剧，术语要专业；译文口语化；人名保留英文">${esc(prompt)}</textarea>
        <div class="hint">${isVideo ? '仅供这个视频使用；项目里的整体要求会先读，除非你取消上面的勾选。' : '这个项目下所有视频默认都用它，单个视频可以取消勾选不用。'}</div>
      </div>
      <div class="field" id="${p}SkillWrap"><label>翻译 Skill</label>
        <select class="input" id="${p}Skill">${skillOptions(tr.skill || '', isVideo)}</select>
        <div class="hint">在「设置 → 翻译 Skill」里维护，可复用的翻译风格/纪律。</div></div>
      <div class="hint hidden" id="${p}FreeHint">免费接口是逐句机翻，不认提示词、Skill、术语表和回译自检；
        想用这些请把「翻译方式」改成大模型 API 或本地 Ollama。</div>
      <label class="flex" id="${p}BilingualWrap" style="font-size:13px">
        <input type="checkbox" id="${p}Bilingual" ${o.bilingual === false ? '' : 'checked'}>
        同时显示原文（双语字幕）</label>
    </details>
    <details class="adv">
      <summary>字幕样式（留空跟随${isVideo ? '项目默认' : '全局默认'}）</summary>
      <div class="hint">这里只覆盖填了的项；单条字幕的样式优先级最高。</div>
      <div class="row2">
        <div class="field"><label>字号（px）</label>
          <input class="input" id="${p}SubSize" type="number" min="8" max="240"
                 value="${sub.font_size ?? ''}" placeholder="跟随上一级"></div>
        <div class="field"><label>距底部（px）</label>
          <input class="input" id="${p}SubMargin" type="number" min="0" max="4000"
                 value="${sub.bottom_margin ?? ''}" placeholder="跟随上一级"></div>
      </div>
      <div class="row2">
        <div class="field"><label>中文字体</label>
          <input class="input" id="${p}SubCnFont" list="fontNames"
                 value="${esc(sub.cn_font || '')}" placeholder="跟随上一级"></div>
        <div class="field"><label>西文字体</label>
          <input class="input" id="${p}SubLatinFont" list="fontNames"
                 value="${esc(sub.latin_font || '')}" placeholder="跟随上一级"></div>
      </div>
      <div class="row2">
        <div class="field"><label>颜色</label>
          <div class="flex">
            <input type="color" id="${p}SubColor" value="${sub.color || '#ffffff'}"
                   style="width:44px;height:32px;padding:2px;border:1px solid var(--line-strong);border-radius:6px;background:#fff">
            <label class="flex" style="font-size:12px">
              <input type="checkbox" id="${p}SubColorOn" ${sub.color ? 'checked' : ''}> 自定义
            </label>
          </div>
        </div>
        <div class="field"><label>描边粗细</label>
          <input class="input" id="${p}SubOutline" type="number" min="0" max="20" step="0.5"
                 value="${sub.outline ?? ''}" placeholder="跟随上一级"></div>
      </div>
      <div class="row2">
        <div class="field"><label>加粗</label>
          <select class="input" id="${p}SubBold">
            <option value="" ${sub.bold === undefined ? 'selected' : ''}>跟随上一级</option>
            <option value="1" ${sub.bold === true ? 'selected' : ''}>加粗</option>
            <option value="0" ${sub.bold === false ? 'selected' : ''}>不加粗</option>
          </select></div>
        <div class="field"><label>每行最大字符</label>
          <input class="input" id="${p}SubMaxChars" type="number" min="4" max="60"
                 value="${sub.max_chars ?? ''}" placeholder="跟随上一级"></div>
      </div>
      <div class="field"><label>字号模式</label>
        <select class="input" id="${p}SubAuto">
          <option value="" ${sub.auto_font === undefined ? 'selected' : ''}>跟随上一级</option>
          <option value="1" ${sub.auto_font === true ? 'selected' : ''}>按分辨率自动适配</option>
          <option value="0" ${sub.auto_font === false ? 'selected' : ''}>固定按字号缩放</option>
        </select>
        <div class="hint">自动适配会按画面高度和宽度收放；固定模式只按画面高度缩放。</div>
      </div>
      <div class="row2">
        <div class="field"><label>原文字体</label>
          <input class="input" id="${p}SubSrcFont" list="fontNames"
                 value="${esc(sub.src_font || '')}" placeholder="跟随原文字体">
        </div>
        <div class="field"><label>原文字号比例</label>
          <input class="input" id="${p}SubSrcScale" type="number" min="0.5" max="1.5" step="0.01"
                 value="${sub.src_scale ?? ''}" placeholder="跟随上一级">
        </div>
      </div>
      <div class="row2">
        <div class="field"><label>原文颜色</label>
          <div class="flex">
            <input type="color" id="${p}SubSrcColor" value="${sub.src_color || '#E6E6E6'}"
                   style="width:44px;height:32px;padding:2px;border:1px solid var(--line-strong);border-radius:6px;background:#fff">
            <label class="flex" style="font-size:12px">
              <input type="checkbox" id="${p}SubSrcColorOn" ${sub.src_color ? 'checked' : ''}> 自定义
            </label>
          </div>
        </div>
        <div class="field"><label>原文描边</label>
          <input class="input" id="${p}SubSrcOutline" type="number" min="0" max="20" step="0.5"
                 value="${sub.src_outline ?? ''}" placeholder="跟随上一级">
        </div>
      </div>
    </details>`;
}

function readOptsForm(p) {
  const provider = ($(`#${p}Provider`) || {}).value || '';
  const prompt = (($(`#${p}Prompt`) || {}).value || '').trim();
  const skill = ($(`#${p}Skill`) || {}).value || '';
  const inheritEl = $(`#${p}Inherit`);
  const tr = { prompt, provider };
  if (skill && skill !== 'none') tr.skill = skill;
  else if (skill === 'none') tr.skill = '';
  if (inheritEl) tr.inherit_prompt = !!inheritEl.checked;
  const sub = {};
  const subSize = parseFloat(($(`#${p}SubSize`) || {}).value);
  if (!isNaN(subSize) && subSize > 0) sub.font_size = Math.round(subSize);
  const subMargin = parseFloat(($(`#${p}SubMargin`) || {}).value);
  if (!isNaN(subMargin)) sub.bottom_margin = Math.round(subMargin);
  const cnFont = (($(`#${p}SubCnFont`) || {}).value || '').trim();
  if (cnFont) sub.cn_font = cnFont;
  const latinFont = (($(`#${p}SubLatinFont`) || {}).value || '').trim();
  if (latinFont) sub.latin_font = latinFont;
  if (($(`#${p}SubColorOn`) || {}).checked) sub.color = ($(`#${p}SubColor`) || {}).value || '#ffffff';
  const subOutline = parseFloat(($(`#${p}SubOutline`) || {}).value);
  if (!isNaN(subOutline)) sub.outline = subOutline;
  const subBold = ($(`#${p}SubBold`) || {}).value;
  if (subBold === '1') sub.bold = true;
  else if (subBold === '0') sub.bold = false;
  const subMax = parseFloat(($(`#${p}SubMaxChars`) || {}).value);
  if (!isNaN(subMax) && subMax >= 4) sub.max_chars = Math.round(subMax);
  const subAuto = ($(`#${p}SubAuto`) || {}).value;
  if (subAuto === '1') sub.auto_font = true;
  else if (subAuto === '0') sub.auto_font = false;
  const srcFont = (($(`#${p}SubSrcFont`) || {}).value || '').trim();
  if (srcFont) sub.src_font = srcFont;
  const srcScale = parseFloat(($(`#${p}SubSrcScale`) || {}).value);
  if (!isNaN(srcScale)) sub.src_scale = srcScale;
  if (($(`#${p}SubSrcColorOn`) || {}).checked) sub.src_color = ($(`#${p}SubSrcColor`) || {}).value || '#E6E6E6';
  const srcOutline = parseFloat(($(`#${p}SubSrcOutline`) || {}).value);
  if (!isNaN(srcOutline)) sub.src_outline = srcOutline;
  return {
    mode: $(`#${p}Mode`).value,
    use_embedded: $(`#${p}Sub`).value,
    src_lang: $(`#${p}Src`).value,
    dst_lang: $(`#${p}Dst`).value,
    erase: $(`#${p}Erase`).checked,
    erase_mode: $(`#${p}EraseMode`).value,
    asr_prompt: (($(`#${p}AsrPrompt`) || {}).value || '').trim(),
    asr_skill: (($(`#${p}AsrSkill`) || {}).value || '') === 'none'
      ? '' : ((($(`#${p}AsrSkill`) || {}).value || '')),
    bilingual: $(`#${p}Bilingual`).checked,
    subtitle: sub,
    translate: tr,
  };
}

function wireOptsForm(p) {
  const mode = $(`#${p}Mode`);
  const langRow = $(`#${p}LangRow`);
  const hint = $(`#${p}TransHint`);
  const erase = $(`#${p}Erase`);
  const eraseWrap = $(`#${p}EraseWrap`);
  const eraseLabel = $(`#${p}EraseLabel`);
  const subSel = $(`#${p}Sub`);
  const sel = $(`#${p}Provider`);
  const wrap = $(`#${p}PromptWrap`);
  const bi = $(`#${p}Bilingual`);

  const freeHint = $(`#${p}FreeHint`);
  const skillWrap = $(`#${p}SkillWrap`);
  const effectiveProvider = () => (sel && sel.value) ||
    ((state.settings && state.settings.translate && state.settings.translate.provider) || '');
  const isFree = () => ['mymemory', 'google_free', 'microsoft_free'].includes(effectiveProvider());
  const providerWrap = $(`#${p}ProviderWrap`);
  const biWrap = $(`#${p}BilingualWrap`);
  const inheritWrap = $(`#${p}InheritWrap`);
  const syncMode = () => {
    const trans = mode && mode.value === 'transcribe';
    const free = isFree();
    if (langRow) langRow.classList.toggle('hidden', trans);
    if (hint) hint.classList.toggle('hidden', !trans);
    if (wrap) wrap.classList.toggle('hidden', trans || free);
    if (skillWrap) skillWrap.classList.toggle('hidden', trans || free);
    if (freeHint) freeHint.classList.toggle('hidden', trans || !free);
    if (providerWrap) providerWrap.classList.toggle('hidden', trans);
    if (inheritWrap) inheritWrap.classList.toggle('hidden', trans);
    if (biWrap) biWrap.classList.toggle('hidden', trans);
    else if (bi) bi.closest('label').classList.toggle('hidden', trans);
  };
  const syncErase = () => {
    if (eraseWrap && erase) eraseWrap.classList.toggle('hidden', !erase.checked);
  };
  const syncSub = () => {
    if (!subSel) return;
    const can = subSel.value === 'hard' || subSel.value === 'ocr';
    if (eraseLabel) eraseLabel.style.display = can ? '' : 'none';
    if (!can && erase) { erase.checked = false; }
    syncErase();
  };
  if (subSel) subSel.onchange = syncSub;
  if (mode) mode.onchange = syncMode;
  if (erase) erase.onchange = syncErase;
  if (sel) sel.onchange = syncMode;
  syncMode(); syncSub();
}

/* 项目默认设置（批量处理时用；单个视频可以在它上面覆盖） */
function batchSettingsDialog(c) {
  const o = c.options || {};
  const root = $('#modalRoot');
  root.innerHTML = `
    <div class="modal-mask">
      <div class="modal" style="width:min(640px,94vw)">
        <div class="modal-head"><h3>项目默认设置</h3><p>${esc(c.name)}</p>
          <p class="muted" style="font-size:12px">批量处理时生效；单个视频的「设置」会覆盖这里的值</p></div>
        <div class="modal-body">${optsFormHtml(o, 'b', 'project')}</div>
        <div class="modal-foot">
          <button class="btn" id="bCancel">取消</button>
          <button class="btn primary" id="bSave">保存</button>
        </div>
      </div>
    </div>`;
  wireOptsForm('b');
  $('#bCancel').onclick = () => root.innerHTML = '';
  $('#bSave').onclick = async () => {
    const options = readOptsForm('b');
    try {
      await api(`/api/collections/${c.id}/update`, { method: 'POST', body: JSON.stringify({ options }) });
      root.innerHTML = '';
      toast('已保存项目默认设置');
      openCollection(c.id);
    } catch (e) { toast(e.message, 5000); }
  };
}

/* 单个视频的处理设置（覆盖项目默认值） */
function videoSettingsDialog(v, cid) {
  const o = v.options || {};
  const root = $('#modalRoot');
  root.innerHTML = `
    <div class="modal-mask">
      <div class="modal" style="width:min(640px,94vw)">
        <div class="modal-head"><h3>视频设置</h3><p>${esc(v.name)}</p>
          <p class="muted" style="font-size:12px">只对这个视频生效，优先级高于项目默认设置</p></div>
        <div class="modal-body">${optsFormHtml(o, 'v', 'video')}</div>
        <div class="modal-foot">
          <button class="btn" id="vCancel">取消</button>
          <button class="btn primary" id="vSave">保存</button>
        </div>
      </div>
    </div>`;
  wireOptsForm('v');
  $('#vCancel').onclick = () => root.innerHTML = '';
  $('#vSave').onclick = async () => {
    const options = readOptsForm('v');
    try {
      await api(`/api/projects/${v.id}/settings`, {
        method: 'POST',
        body: JSON.stringify({ options, src_lang: options.src_lang, dst_lang: options.dst_lang }),
      });
      root.innerHTML = '';
      toast('已保存，下次处理生效');
      openCollection(cid || state.cid);
    } catch (e) { toast(e.message, 5000); }
  };
}

function collLangOptions(cur, withAuto) {
  const langs = [['zh', '简体中文'], ['zh-TW', '繁体中文'], ['en', '英语'], ['ja', '日语'],
    ['ko', '韩语'], ['fr', '法语'], ['de', '德语'], ['es', '西班牙语'], ['ru', '俄语'],
    ['pt', '葡萄牙语'], ['it', '意大利语'], ['ar', '阿拉伯语'], ['th', '泰语'],
    ['vi', '越南语'], ['tr', '土耳其语'], ['id', '印尼语'], ['hi', '印地语']];
  let html = withAuto ? `<option value="auto" ${cur === 'auto' ? 'selected' : ''}>自动识别</option>` : '';
  for (const [v, n] of langs) {
    html += `<option value="${v}" ${cur === v ? 'selected' : ''}>${n}</option>`;
  }
  return html;
}

/* ---------------------------------------------------------------- 处理队列 */
function startQueuePoll() {
  clearTimeout(state.queueTimer);
  const gen = (state.queueGen = (state.queueGen || 0) + 1);
  const tick = async () => {
    if (gen !== state.queueGen) return;
    if (state.view !== 'home' || !$('#queueCard')) return;
    const active = await renderQueue();
    if (gen !== state.queueGen) return;
    if (state.queueWasActive && !active) {
      // 队列排空后项目状态已经改变；不刷新首页/侧栏会一直显示“处理中”。
      state.queueWasActive = false;
      await loadProjects();
      if (state.view === 'home') { homeView(); return; }
    } else {
      state.queueWasActive = !!active;
    }
    if (gen !== state.queueGen) return;
    state.queueTimer = setTimeout(tick, 1500);
  };
  tick();
}

async function renderQueue() {
  const el = $('#queueCard');
  if (!el) return false;
  let q;
  try { q = await api('/api/queue'); } catch (e) { return false; }
  const items = q.items || [];
  if (!items.length && !q.paused) { el.innerHTML = ''; el.dataset.sig = ''; return false; }
  // 队列没变化就不重绘：否则每 1.5 秒重建一次 DOM，
  // 用户点「置顶/取消」时按钮可能正好被换掉，点了跟没点一样
  const sig = JSON.stringify([q.paused, q.parallel, q.waiting, q.active,
    items.map(i => [i.id, i.status, Math.round((i.progress || 0) * 100), i.stage])]);
  if (el.dataset.sig === sig && el.firstChild) return true;
  el.dataset.sig = sig;
  const rows = items.map((it, i) => {
    const running = it.status === 'running';
    const paused = it.status === 'paused' || it.status === 'pausing';
    const pct = Math.max(0, Math.min(100, Math.round((it.progress || 0) * 100)));
    const active = running || paused;
    return `<div class="q-row${active ? ' running' : ''}" data-id="${it.id}">
      <span class="q-pos">${paused ? '⏸' : running ? '<span class="spin"></span>' : (i + 1)}</span>
      <span class="q-name" title="${esc(it.name)}">${esc(it.name)}</span>
      <span class="q-stage muted">${esc(active ? (it.stage || (paused ? '已暂停' : '处理中')) : '排队中')}</span>
      <span class="q-bar"><i style="width:${active ? pct : 0}%"></i></span>
      <span class="q-pct mono muted">${active ? pct + '%' : ''}</span>
      <span class="q-actions">
        ${active ? `<button class="btn sm" data-act="${paused ? 'resume' : 'pause'}">${paused ? '继续' : '暂停'}</button>` :
          `<button class="btn sm" data-act="front" title="排到最前面">置顶</button>
                          <button class="btn sm" data-act="up" title="上移一位">↑</button>`}
        <button class="btn sm ghost" data-act="cancel">取消</button>
      </span>
    </div>`;
  }).join('');
  el.innerHTML = `<div class="card queue-card">
    <div class="queue-head">
      <b>处理队列</b>
      <span class="muted">排队 ${q.waiting} · 进行中 ${q.active} · 并行 ${q.parallel}</span>
      <span class="grow"></span>
      <button class="btn sm" id="qPause">${q.paused ? '继续队列' : '暂停队列'}</button>
    </div>
    ${q.paused ? '<div class="q-paused">队列已暂停：正在跑的任务会做完，排队的不会开始。</div>' : ''}
    <div class="queue-list">${rows || '<div class="muted" style="padding:8px 0">队列是空的</div>'}</div>
  </div>`;

  $('#qPause').onclick = async () => {
    try {
      await api('/api/queue', {
        method: 'POST', body: JSON.stringify({ action: q.paused ? 'resume' : 'pause' }),
      });
    } catch (e) { toast(e.message, 4000); }
    await renderQueue();
  };
  $$('.q-actions button', el).forEach(btn => {
    btn.onclick = async () => {
      const row = btn.closest('.q-row');
      const id = row && row.dataset.id;
      if (!id) return;
      const act = btn.dataset.act;
      btn.disabled = true;
      try {
        if (act === 'pause' || act === 'resume') {
          await api(`/api/projects/${id}/${act}`, { method: 'POST', body: '{}' });
          await loadProjects();
        } else if (act === 'cancel') {
          await api(`/api/projects/${id}/cancel`, { method: 'POST', body: '{}' });
          await loadProjects();
        } else {
          await api('/api/queue', {
            method: 'POST',
            body: JSON.stringify(act === 'front'
              ? { action: 'front', id }
              : { action: 'move', id, delta: -1 }),
          });
        }
      } catch (e) { toast(e.message, 4000); }
      await renderQueue();
    };
  });
  return true;
}

async function pickAndCreate() {
  if (!state.skills) { try { await loadSkills(); } catch (e) {} }
  openPicker();
}

/* 选文件：优先用浏览器自带的文件选择（100% 可用），
   同时提供“粘贴路径”和“系统对话框”两条路。 */
function openPicker() {
  const root = $('#modalRoot');
  root.innerHTML = `
    <div class="modal-mask">
      <div class="modal" style="width:min(600px,94vw)">
        <div class="modal-head">
          <h3>选择视频</h3>
          <p>支持 mp4 / mkv / mov / avi / wmv / flv / webm / ts 等 20+ 种格式</p>
        </div>
        <div class="modal-body">
          <div class="pick-drop" id="pickDrop">
            <div style="font-size:30px;line-height:1">🎬</div>
            <div style="margin-top:10px;font-weight:600">点击这里选择文件</div>
            <div class="muted" style="font-size:12px;margin-top:4px">可以一次选多个（Ctrl / Shift 多选），也可以直接拖进来</div>
          </div>
          <input type="file" id="fileInput" class="hidden" multiple accept="video/*,audio/*,.mkv,.ts,.m2ts,.avi,.wmv,.flv,.rmvb,.mp3,.wav,.m4a,.flac,.aac,.ogg">
          ${isLocalHost ? `<div class="field" style="margin-top:4px">
            <label>或者粘贴本机完整路径（不复制文件，最快；每行一个可批量）</label>
            <div class="flex" style="align-items:flex-start">
              <textarea class="input" id="pathInput" rows="2"
                placeholder="例如 D:\video\movie.mkv&#10;一行一个路径，可以一次贴多个"></textarea>
              <button class="btn" id="pathOk">确定</button>
            </div>
          </div>` : ''}
          <div id="upWrap" class="hidden">
            <div class="bar"><i id="upBar" style="width:0%"></i></div>
            <div class="muted" id="upText" style="font-size:12px;margin-top:6px">准备导入…</div>
          </div>
        </div>
        <div class="modal-foot">
          ${isLocalHost ? '<button class="btn ghost" id="sysDlg">文件夹批量导入</button>' : ''}
          <div class="grow"></div>
          <button class="btn" id="pickCancel">取消</button>
        </div>
      </div>
    </div>`;

  const close = () => root.innerHTML = '';
  $('#pickCancel').onclick = close;

  $('#pickDrop').onclick = () => $('#fileInput').click();
  $('#fileInput').onchange = async (e) => {
    const files = Array.from(e.target.files || []);
    if (files.length) await uploadBatch(files, close);
  };

  if (isLocalHost) {
    $('#pathInput').focus();
    const submitPath = async () => {
      const raw = $('#pathInput').value.trim();
      if (!raw) return toast('请先粘贴文件路径');
      const lines = raw.split(/\r?\n/).map(s => s.trim().replace(/^"|"$/g, '')).filter(Boolean);
      if (!lines.length) return toast('请先粘贴文件路径');
      if (lines.length === 1) {
        try {
          const r = await api('/api/check-path', { method: 'POST', body: JSON.stringify({ path: lines[0] }) });
          close();
          showNewDialog(r.path);
        } catch (e) { toast(e.message, 4200); }
        return;
      }
      close();
      showBatchDialog(lines);
    };
    $('#pathOk').onclick = submitPath;
    $('#pathInput').onkeydown = (e) => {
      if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); submitPath(); }
    };

    // 文件夹批量导入：应用内浏览文件夹，把里面所有视频建成一个项目
    $('#sysDlg').onclick = () => {
      close();
      folderPickerDialog('', async (folder) => {
        try {
          toast('正在扫描文件夹…', 2500);
          const name = (folder.replace(/[\\/]+$/, '').split(/[\\/]/).pop() || '文件夹导入');
          const coll = await api('/api/collections', {
            method: 'POST', body: JSON.stringify({ name }),
          });
          const rr = await api(`/api/collections/${coll.collection.id}/videos`, {
            method: 'POST', body: JSON.stringify({ folder }),
          });
          const n = (rr.added || []).length;
          await loadProjects();
          if (!n) {
            // 没视频：把刚建的空项目删掉，别留垃圾
            try { await api(`/api/collections/${coll.collection.id}/delete`, { method: 'POST', body: '{}' }); } catch (e) {}
            await loadProjects();
            toast('这个文件夹里没找到视频', 4000);
            return;
          }
          toast(`从文件夹添加了 ${n} 个视频`, 4000);
          openCollection(coll.collection.id);
        } catch (e) {
          toast(e.message || '文件夹导入失败', 6000);
        }
      });
    };
  }
}

/* 单个文件上传，返回服务器上的路径 */
function uploadOne(file, index, total) {
  const wrap = $('#upWrap');
  const bar = $('#upBar');
  const text = $('#upText');
  if (wrap) wrap.classList.remove('hidden');
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open('POST', '/api/upload?name=' + encodeURIComponent(file.name));
    const tok = authToken();
    if (tok) xhr.setRequestHeader('X-Auth-Token', tok);
    xhr.upload.onprogress = (e) => {
      if (!e.lengthComputable) return;
      const done = ((index - 1) + e.loaded / e.total) / total;
      if (bar) bar.style.width = Math.round(done * 100) + '%';
      if (text) {
        text.textContent = `正在导入 ${file.name}（第 ${index}/${total} 个）· ${Math.round(e.loaded / e.total * 100)}%`;
      }
    };
    xhr.onload = () => {
      if (xhr.status === 401) {
        showLogin();
        reject(new Error('需要登录'));
        return;
      }
      let d = {};
      try { d = JSON.parse(xhr.responseText); } catch (e) { d = {}; }
      if (xhr.status === 200 && d.path) resolve(d.path);
      else reject(new Error(d.error || `导入失败 (${xhr.status})`));
    };
    xhr.onerror = () => reject(new Error('上传失败'));
    xhr.send(file);
  });
}

/* 多文件：顺序上传（避免同时几条大文件把磁盘/带宽打满），再进入批量设置 */
async function uploadBatch(files, onDone) {
  const paths = [];
  for (let i = 0; i < files.length; i++) {
    if (!$('#upWrap')) toast(`正在导入 ${i + 1}/${files.length}：${files[i].name}`);
    try {
      paths.push(await uploadOne(files[i], i + 1, files.length));
    } catch (e) {
      toast(`${files[i].name}：${e.message}`, 5000);
    }
  }
  if (onDone) onDone();
  if (!paths.length) return;
  if (paths.length === 1) showNewDialog(paths[0]);
  else showBatchDialog(paths);
}

/* 首页拖拽：走同一套导入逻辑（支持一次拖多个） */
async function uploadAndCreate(files) {
  await uploadBatch(Array.isArray(files) ? files : [files], () => {});
}

/* ---------------------------------------------------------------- 新建 / 重新生成 */
function showNewDialog(videoPath, prefill) {
  const pre = prefill || {};
  const preOpts = pre.options || {};
  const preTr = preOpts.translate || {};
  const isRegen = !!pre.projectId;
  const name = videoPath.split(/[\\/]/).pop() || '未命名';
  const s = state.settings || {};
  const root = $('#modalRoot');
  root.innerHTML = `
    <div class="modal-mask">
      <div class="modal">
        <div class="modal-head">
          <h3>${isRegen ? '重新生成字幕' : '新建字幕项目'}</h3>
          <p title="${esc(videoPath)}">${esc(name)}</p>
        </div>
        <div class="modal-body">
          ${isRegen ? '<div class="warn-box">会清空当前字幕表，重新识别并翻译。已手工修改的内容会丢失。</div>' : ''}
          ${isRegen ? `<label class="flex" style="font-size:13px">
            <input type="checkbox" id="keepSource">
            保留现有原文，只重新翻译（不重新识别）
          </label>
          <label class="flex hidden" id="forceWrap" style="font-size:12.5px;margin-left:20px">
            <input type="checkbox" id="forceAll">
            包含已通过的字幕（会覆盖人工修改）
          </label>` : ''}
          <div class="wiz-head">
            <div class="wiz-dot active" data-n="1"><i>1</i>语言与模式</div>
            <span class="wiz-line"></span>
            <div class="wiz-dot" data-n="2"><i>2</i>原字幕</div>
            <span class="wiz-line"></span>
            <div class="wiz-dot" data-n="3"><i>3</i>确认</div>
          </div>

          <div class="wiz-step" data-step="1">
            <div class="field" id="modeField">
              <label>要做什么？</label>
              <div class="seg-ctl" id="modeCtl">
                <button data-v="translate" class="active">翻译</button>
                <button data-v="transcribe">转录（只识别，不翻译）</button>
              </div>
              <div class="hint">「翻译」把识别结果翻译成目标语言；「转录」只做语音识别，原样输出字幕。</div>
            </div>
            <div class="row2" id="langRow">
              <div class="field" id="srcField">
                <label>原语言</label>
                <select class="input" id="srcLang">
                  <option value="auto">自动识别</option>
                  <option value="en">英语</option><option value="zh">中文</option>
                  <option value="ja">日语</option><option value="ko">韩语</option>
                  <option value="fr">法语</option><option value="de">德语</option>
                  <option value="es">西班牙语</option><option value="ru">俄语</option>
                  <option value="pt">葡萄牙语</option><option value="it">意大利语</option>
                  <option value="ar">阿拉伯语</option><option value="th">泰语</option>
                  <option value="vi">越南语</option><option value="tr">土耳其语</option>
                  <option value="id">印尼语</option><option value="hi">印地语</option>
                </select>
                <div class="hint">知道就手动选，比自动识别准。</div>
              </div>
              <div class="field" id="dstField">
                <label>翻译成</label>
                <select class="input" id="dstLang">
                  <option value="zh">简体中文</option>
                  <option value="zh-TW">繁体中文</option>
                  <option value="en">英语</option><option value="ja">日语</option>
                  <option value="ko">韩语</option><option value="fr">法语</option>
                  <option value="de">德语</option><option value="es">西班牙语</option>
                  <option value="ru">俄语</option><option value="pt">葡萄牙语</option>
                  <option value="it">意大利语</option><option value="ar">阿拉伯语</option>
                  <option value="th">泰语</option><option value="vi">越南语</option><option value="tr">土耳其语</option>
                  <option value="id">印尼语</option><option value="hi">印地语</option>
                </select>
              </div>
            </div>
            <div class="hint hidden" id="transHint">转录只输出识别到的原文，不需要选语言（识别语言会自动判断）。</div>
          </div>

          <div class="wiz-step hidden" data-step="2">
            <div class="field" id="subModeField">
              <label>视频里原本有字幕吗？</label>
              <div class="seg-ctl" id="subMode">
                <button data-v="auto" class="active">自动判断</button>
                <button data-v="yes">内嵌字幕</button>
                <button data-v="hard">画面硬字幕</button>
                <button data-v="ocr">画面硬字幕（OCR 读字）</button>
                <button data-v="no">没有</button>
              </div>
              <div class="hint">「内嵌字幕」读 mkv/mp4 里的字幕轨；「画面硬字幕」是已经烧在画面里的字，
                会先检测字幕高度，再把中文让到它上方（也可以直接擦掉）。选「没有」就不做画面检测。</div>
            </div>
            <label class="flex hidden" id="eraseOptWrap" style="font-size:13px">
              <input type="checkbox" id="eraseOpt" checked>
              擦除原字幕，中文改贴底
            </label>
            <div class="field hidden" id="eraseModeWrap" style="margin-top:8px">
              <label>擦除方式</label>
              <select class="input" id="eraseMode">
                <option value="fast">快速：周边插值，秒级（纯色 / 渐变几乎看不出）</option>
                <option value="ai">无痕 AI：生成式修复，复杂背景也干净（很慢）</option>
              </select>
            </div>
            <div class="hint hidden" id="eraseOptHint">用周边像素把原字幕那条区域抹平；纯色 / 渐变背景几乎看不出来，
              复杂背景会有轻微横向拖影。</div>
          </div>

          <div class="wiz-step hidden" data-step="3">
            <div id="wizSummary" class="wiz-summary"></div>
            <details class="adv">
              <summary>高级选项：识别提示词 / 翻译方式 / 双语</summary>
              <div class="field">
                <label>识别提示词（人物名/题材，可选）</label>
                <textarea class="input" id="optAsrPrompt" rows="2"
                  placeholder="例如：人物有 John 和 Mary；这是一部医疗剧；人名保留英文。">${esc(preOpts.asr_prompt || '')}</textarea>
                <div class="hint">会作为提示喂给语音识别，帮助纠正专有名词和同音字；留空不生效。</div>
              </div>
              <div class="field">
                <label>翻译方式</label>
                <select class="input" id="provider">
                  <option value="">跟随全局设置</option>
                  <option value="mymemory">免费接口（无需配置，质量一般）</option>
                  <option value="google_free">Google 免费（无需 Key）</option>
                  <option value="microsoft_free">微软免费（无需 Key）</option>
                  <option value="openai">大模型 API（推荐，需在设置里填 Key）</option>
                  <option value="ollama">本地模型（Ollama）</option>
                </select>
              </div>
              <div class="field">
                <label>识别 Skill（语音识别用）</label>
                <select class="input" id="optAsrSkill">${skillOptions(preOpts.asr_skill || '', false, 'asr')}</select>
              </div>
              <div class="field" id="optSkillWrap">
                <label>翻译 Skill</label>
                <select class="input" id="optSkill">${skillOptions(preTr.skill || '', false)}</select>
              </div>
              <div class="hint hidden" id="freeHint">免费接口是逐句机翻，不认提示词、Skill、术语表和回译自检；
                想用这些请把「翻译方式」改成大模型 API 或本地 Ollama。</div>
              <div class="field hidden" id="promptWrap">
                <label>翻译要求 / 提示词（可留空）</label>
                <textarea class="input" id="optPrompt" rows="2"
                  placeholder="例如：这是医疗剧，术语要专业；译文口语化，不要太书面；人名保留英文。"></textarea>
                <div class="hint">仅对大模型接口生效；留空则由模型按默认规则翻译。</div>
              </div>
              <label class="flex" id="bilingualWrap" style="font-size:13px"><input type="checkbox" id="bilingual" checked> 同时显示原文（双语字幕）</label>
            </details>
          </div>
        </div>
        <div class="modal-foot">
          <button class="btn hidden" id="wizPrev">上一步</button>
          <div class="grow"></div>
          <button class="btn" id="cancel">取消</button>
          <button class="btn primary hidden" id="wizNext">下一步</button>
          <button class="btn primary" id="ok">${isRegen ? '重新生成' : '添加视频'}</button>
        </div>
      </div>
    </div>`;

  let subMode = 'auto';
  // 选了「画面硬字幕」才显示「擦除」选项
  const syncEraseOpt = () => {
    const on = subMode === 'hard' || subMode === 'ocr';
    const wrap = $('#eraseOptWrap');
    const hint = $('#eraseOptHint');
    const modeWrap = $('#eraseModeWrap');
    if (wrap) wrap.classList.toggle('hidden', !on);
    if (hint) hint.classList.toggle('hidden', !on);
    if (modeWrap) modeWrap.classList.toggle('hidden', !on || !($('#eraseOpt') && $('#eraseOpt').checked));
    if (!on && $('#eraseOpt')) $('#eraseOpt').checked = true;
  };
  $$('#subMode button').forEach(b => b.onclick = () => {
    $$('#subMode button').forEach(x => x.classList.remove('active'));
    b.classList.add('active');
    subMode = b.dataset.v;
    syncEraseOpt();
  });
  // 擦除方式：换档时更新说明
  const updateEraseHint = () => {
    const ai = $('#eraseMode') && $('#eraseMode').value === 'ai';
    const h = $('#eraseOptHint');
    if (h) {
      h.textContent = ai
        ? '生成式修复：复杂背景也能补得像样；代价是慢（1080p 约 1.8 秒/帧，静止镜头会自动复用）。'
        : '用周边像素把原字幕那条区域抹平；纯色 / 渐变背景几乎看不出来，复杂背景会有轻微横向拖影。';
    }
    syncEraseOpt();
  };
  if ($('#eraseMode')) $('#eraseMode').onchange = updateEraseHint;
  if ($('#eraseOpt')) $('#eraseOpt').onchange = syncEraseOpt;

  // 预填（重新生成时沿用上次的选择）
  if (preOpts.src_lang) $('#srcLang').value = preOpts.src_lang;
  if (preOpts.dst_lang) $('#dstLang').value = preOpts.dst_lang;
  if (preOpts.use_embedded) {
    const btn = $$('#subMode button').find(b => b.dataset.v === preOpts.use_embedded);
    if (btn) btn.click();
  }
  if (preOpts.erase_mode === 'ai' && $('#eraseMode')) $('#eraseMode').value = 'ai';
  if (preOpts.erase && $('#eraseOpt')) $('#eraseOpt').checked = true;
  syncEraseOpt();
  updateEraseHint();
  if (preOpts.bilingual === false) $('#bilingual').checked = false;
  if (preOpts.asr_prompt) $('#optAsrPrompt').value = preOpts.asr_prompt;

  // mode 要先声明：togglePrompt 里要用（否则 TDZ 报错）
  let mode = preOpts.mode === 'transcribe' ? 'transcribe' : 'translate';
  const provVal = preOpts.translate && ('provider' in preOpts.translate)
    ? preOpts.translate.provider : (s.translate && s.translate.provider) || '';
  // 空 = 跟随全局（后端会回落到设置里的翻译服务），不要默认成免费接口
  $('#provider').value = ['mymemory', 'google_free', 'microsoft_free', 'openai', 'ollama'].includes(provVal) ? provVal : '';
  $('#optPrompt').value = (preOpts.translate && preOpts.translate.prompt) || '';
  const togglePrompt = () => {
    const effective = $('#provider').value ||
      ((state.settings && state.settings.translate && state.settings.translate.provider) || '');
    const free = ['mymemory', 'google_free', 'microsoft_free'].includes(effective);
    const trans = mode === 'transcribe';
    $('#promptWrap').classList.toggle('hidden', free || trans);
    if ($('#optSkillWrap')) $('#optSkillWrap').classList.toggle('hidden', free || trans);
    if ($('#freeHint')) $('#freeHint').classList.toggle('hidden', !free || trans);
  };
  $('#provider').onchange = togglePrompt;
  togglePrompt();

  // 模式：翻译 / 转录（两个独立模式）
  const toggleMode = () => {
    const trans = mode === 'transcribe';
    $('#langRow').classList.toggle('hidden', trans);
    if ($('#transHint')) $('#transHint').classList.toggle('hidden', !trans);
    $('#dstField').classList.toggle('hidden', trans);
    $('#provider').closest('.field').classList.toggle('hidden', trans);
    $('#bilingualWrap').classList.toggle('hidden', trans);
    togglePrompt();
  };
  $$('#modeCtl button').forEach(b => {
    b.classList.toggle('active', b.dataset.v === mode);
    b.onclick = () => {
      $$('#modeCtl button').forEach(x => x.classList.remove('active'));
      b.classList.add('active');
      mode = b.dataset.v;
      toggleMode();
    };
  });
  toggleMode();

  // 只重译：隐藏“有没有原字幕/原语言”，因为不重新识别
  if (isRegen && $('#keepSource')) {
    $('#keepSource').onchange = () => {
      const keep = $('#keepSource').checked;
      $('#subModeField').classList.toggle('hidden', keep);
      $('#srcField').classList.toggle('hidden', keep);
      $('#modeField').classList.toggle('hidden', keep);
      $('#forceWrap').classList.toggle('hidden', !keep);
      if (keep) {
        // 只重译 = 翻译模式
        mode = 'translate';
        $$('#modeCtl button').forEach(x => x.classList.toggle('active', x.dataset.v === 'translate'));
        toggleMode();
      }
    };
  }

  // 三步向导：语言与模式 → 原字幕 → 确认（重新生成时不走向导，一屏出完）
  let wizStep = 1;
  const showStep = (n) => {
    wizStep = n;
    $$('.wiz-step').forEach(el => el.classList.toggle('hidden', +el.dataset.step !== n));
    $$('.wiz-dot').forEach(d => {
      const k = +d.dataset.n;
      d.classList.toggle('active', k <= n);
    });
    if ($('#wizPrev')) $('#wizPrev').classList.toggle('hidden', n === 1);
    if ($('#wizNext')) $('#wizNext').classList.toggle('hidden', n === 3);
    if ($('#ok')) $('#ok').classList.toggle('hidden', !isRegen && n !== 3);
    if (n === 3) renderSummary();
  };
  const renderSummary = () => {
    const box = $('#wizSummary');
    if (!box) return;
    const srcTxt = $('#srcLang').selectedOptions[0]?.textContent || '';
    const dstTxt = $('#dstLang').selectedOptions[0]?.textContent || '';
    const task = mode === 'transcribe' ? '转录（只识别，不翻译）' : `翻译：${srcTxt} → ${dstTxt}`;
    const subTxt = ({ auto: '自动判断', yes: '内嵌字幕轨', hard: '画面硬字幕', ocr: '画面硬字幕（OCR 读字）', no: '没有字幕' })[subMode] || subMode;
    let eraseTxt = '';
    if ((subMode === 'hard' || subMode === 'ocr') && $('#eraseOpt') && $('#eraseOpt').checked) {
      eraseTxt = '，并擦除原字幕（' + ($('#eraseMode').value === 'ai' ? '无痕 AI' : '快速') + '）';
    }
    const provTxt = $('#provider')?.selectedOptions[0]?.textContent || '';
    box.innerHTML = `
      <div class="sum-row"><b>任务</b><span>${esc(task)}</span></div>
      <div class="sum-row"><b>原字幕</b><span>${esc(subTxt + eraseTxt)}</span></div>
      <div class="sum-row"><b>翻译方式</b><span>${esc(provTxt)}</span></div>`;
  };
  if (!isRegen) {
    showStep(1);
    if ($('#wizNext')) $('#wizNext').onclick = () => { if (wizStep < 3) showStep(wizStep + 1); };
    if ($('#wizPrev')) $('#wizPrev').onclick = () => { if (wizStep > 1) showStep(wizStep - 1); };
  } else {
    // 重新生成：所有步骤展开
    $$('.wiz-step').forEach(el => el.classList.remove('hidden'));
    $$('.wiz-head').forEach(el => el.classList.add('hidden'));
    if ($('#ok')) $('#ok').classList.remove('hidden');
    renderSummary();
  }

  $('#cancel').onclick = () => root.innerHTML = '';
  $('#ok').onclick = async () => {
    const transcribe = mode === 'transcribe';
    const srcL = $('#srcLang').value;
    // 必须在清空弹窗之前读，否则元素已经没了
    const keepSource = !!(isRegen && $('#keepSource') && $('#keepSource').checked);
    const forceAll = !!(keepSource && $('#forceAll') && $('#forceAll').checked);
    const trOpt = {
      prompt: $('#optPrompt').value.trim(),
      skill: ($('#optSkill') && $('#optSkill').value) || '',
    };
    const provValNow = $('#provider').value;
    if (provValNow) trOpt.provider = provValNow;   // 空 = 跟随全局，别覆盖全局服务
    const options = {
      src_lang: srcL,
      dst_lang: transcribe ? (srcL === 'auto' ? 'en' : srcL) : $('#dstLang').value,
      use_embedded: subMode,
      erase: (subMode === 'hard' || subMode === 'ocr') && !!($('#eraseOpt') && $('#eraseOpt').checked),
      erase_mode: ($('#eraseMode') && $('#eraseMode').value) || 'fast',
      bilingual: transcribe ? false : $('#bilingual').checked,
      mode: transcribe ? 'transcribe' : 'translate',
      translate: trOpt,
      asr_model: s.asr?.model || 'small',
      asr_prompt: $('#optAsrPrompt').value.trim(),
      asr_skill: ($('#optAsrSkill') && $('#optAsrSkill').value) || '',
    };
    // 防连点：按钮立刻禁用（弹窗先留着，成功后再关）
    const okBtn = $('#ok');
    okBtn.disabled = true;
    okBtn.textContent = isRegen ? '重新生成中…' : '添加中…';
    try {
      if (isRegen) {
        await api(`/api/projects/${pre.projectId}/regenerate`, {
          method: 'POST',
          body: JSON.stringify({ options, keep_source: keepSource, force: forceAll }),
        });
        await loadProjects();
        root.innerHTML = '';
        openVideoIntro(pre.projectId);
      } else {
        const r = await api('/api/projects', { method: 'POST', body: JSON.stringify({ video_path: videoPath, options }) });
        await loadProjects();
        root.innerHTML = '';
        if (r.project && r.project.collection_id) openCollection(r.project.collection_id);
        else openVideoIntro(r.project.id);
      }
    } catch (e) {
      toast(e.message, 5000);
      if (okBtn.isConnected) {
        okBtn.disabled = false;
        okBtn.textContent = isRegen ? '重新生成' : '添加视频';
      }
    }
  };
}

/* ---------------------------------------------------------------- 批量新建 */
function showBatchDialog(paths) {
  const s = state.settings || {};
  const pre = s.translate || {};
  const root = $('#modalRoot');
  const preview = paths.slice(0, 8).map(p => `<li title="${esc(p)}">${esc(basename(p))}</li>`).join('');
  const more = paths.length > 8 ? `<li class="muted">…等 ${paths.length} 个文件</li>` : '';
  root.innerHTML = `
    <div class="modal-mask">
      <div class="modal" style="width:min(580px,94vw)">
        <div class="modal-head">
          <h3>批量加入队列（${paths.length} 个）</h3>
          <p>这些文件按顺序排队，下面的设置一次套用到全部</p>
        </div>
        <div class="modal-body">
          <ul class="batch-list">${preview}${more}</ul>
          <div class="row2">
            <div class="field">
              <label>模式</label>
              <select class="input" id="bMode">
                <option value="translate">翻译</option>
                <option value="transcribe">转录（只识别，不翻译）</option>
              </select>
            </div>
            <div class="field" id="bDstWrap">
              <label>翻译成</label>
              <select class="input" id="bDst">${langOptions(DST_LANGS, 'zh')}</select>
            </div>
          </div>
          <div class="row2">
            <div class="field">
              <label>原语言</label>
              <select class="input" id="bSrc">${langOptions(SRC_LANGS, 'auto')}</select>
            </div>
            <div class="field">
              <label>视频里原本有字幕吗</label>
              <select class="input" id="bEmb">
                <option value="auto">自动判断</option>
                <option value="yes">有（内嵌字幕）</option>
                <option value="hard">有（画面硬字幕）</option>
                <option value="no">没有</option>
              </select>
            </div>
          </div>
          <label class="flex hidden" id="bEraseWrap" style="font-size:13px">
            <input type="checkbox" id="bErase" checked> 擦除原字幕，中文改贴底
          </label>
          <div class="field hidden" id="bEraseModeWrap" style="margin-top:8px">
            <label>擦除方式</label>
            <select class="input" id="bEraseMode">
              <option value="fast">快速（周边插值，秒级）</option>
              <option value="ai">无痕 AI（很慢）</option>
            </select>
          </div>
          <div class="hint hidden" id="bEraseHint">纯色 / 渐变背景几乎看不出来，复杂背景会有轻微横向拖影。</div>
          <div class="hint">翻译方式沿用「设置」里的配置（${esc(pre.provider === 'openai' ? '大模型 API'
            : pre.provider === 'ollama' ? '本地 Ollama' : '免费接口')}）；要单独指定请单个新建。</div>
        </div>
        <div class="modal-foot">
          <button class="btn" id="bCancel">取消</button>
          <button class="btn primary" id="bOk">添加视频</button>
        </div>
      </div>
    </div>`;

  const syncMode = () => {
    const trans = $('#bMode').value === 'transcribe';
    $('#bDstWrap').classList.toggle('hidden', trans);
  };
  const syncBErase = () => {
    const on = $('#bEmb').value === 'hard';
    $('#bEraseWrap').classList.toggle('hidden', !on);
    $('#bEraseHint').classList.toggle('hidden', !on);
    $('#bEraseModeWrap').classList.toggle('hidden', !on || !$('#bErase').checked);
  };
  $('#bErase').onchange = syncBErase;
  $('#bMode').onchange = syncMode;
  $('#bEmb').onchange = syncBErase;
  syncMode();
  syncBErase();
  $('#bCancel').onclick = () => root.innerHTML = '';
  $('#bOk').onclick = async () => {
    const mode = $('#bMode').value;
    const src = $('#bSrc').value;
    const options = {
      src_lang: src,
      dst_lang: mode === 'transcribe' ? (src === 'auto' ? 'en' : src) : $('#bDst').value,
      mode,
      use_embedded: $('#bEmb').value,
      erase: $('#bEmb').value === 'hard' && !!($('#bErase') && $('#bErase').checked),
      erase_mode: ($('#bEraseMode') && $('#bEraseMode').value) || 'fast',
      bilingual: mode !== 'transcribe',
      translate: { provider: pre.provider || 'mymemory', prompt: '' },
      asr_model: s.asr?.model || 'small',
    };
    const btn = $('#bOk');
    btn.disabled = true;
    btn.textContent = '创建中…';
    try {
      const r = await api('/api/projects/batch', {
        method: 'POST', body: JSON.stringify({ paths, options }),
      });
      root.innerHTML = '';
      await loadProjects();
      setView('home');
      homeView();
      const okN = (r.created || []).length;
      const bad = r.failed || [];
      toast(`已创建 ${okN} 个视频，打开视频可以选择开始处理` + (bad.length ? `，${bad.length} 个失败` : ''), 5000);
      const firstColl = (r.created || []).find(x => x.collection_id);
      if (bad.length) {
        setTimeout(() => alert('以下文件没加进去：\n\n'
          + bad.map(f => `${basename(f.path)}：${f.error}`).join('\n')), 120);
      }
      if (firstColl) { openCollection(firstColl.collection_id); return; }
    } catch (e) {
      toast(e.message, 5000);
      if (btn.isConnected) { btn.disabled = false; btn.textContent = '添加视频'; }
    }
  };
}

/* ---------------------------------------------------------------- 打开 */
/* 失败 / 已取消的项目：一键重跑。
   渲染类的错误只重跑渲染；其余（识别、翻译、队列中断）用原设置从头重新生成。 */
async function retryProject(p) {
  if (!p || !p.id) return;
  const err = String(p.error || '');
  try {
    if (/渲染失败|ffmpeg|编码失败|输出文件/i.test(err)) {
      await api(`/api/projects/${p.id}/render`, { method: 'POST', body: '{}' });
      toast('已重新开始渲染', 3000);
    } else {
      await api(`/api/projects/${p.id}/regenerate`, {
        method: 'POST',
        body: JSON.stringify({ options: p.options || {} }),
      });
      toast('已按原设置重新加入队列', 3000);
    }
    await loadProjects();
    await openProject(p.id);
  } catch (e) {
    toast(e.message || '重试失败', 5000);
  }
}

async function openVideoIntro(id) {
  stopJobPoll();
  state.pollGen = (state.pollGen || 0) + 1;
  state.collGen = (state.collGen || 0) + 1;
  const data = await api('/api/projects/' + id);
  if (!data.project) return toast('项目不存在', 4000);
  state.data = data;
  state.cid = (data.collection && data.collection.id) || data.project.collection_id || state.cid;
  setView('video');
  videoIntroView();
  renderSide();
  // 取消/重跑后详情页会重新打开；同步刷新侧栏的项目状态
  await loadProjects();
}

function videoIntroView() {
  const d = state.data;
  if (!d || !d.project) return homeView();
  const p = d.project;
  const st = p.status || 'created';
  const paused = ['paused', 'pausing'].includes(st);
  const busy = ['running', 'queued', 'translating', 'rendering', 'paused', 'pausing'].includes(st);
  const finished = ['review', 'done'].includes(st);
  const failed = st === 'failed';
  const cancelled = st === 'cancelled';
  const backProject = () => p.collection_id ? openCollection(p.collection_id) : (setView('home'), homeView());
  const backHome = () => { setView('home'); homeView(); };
  const start = async () => {
    try {
      await runVideos(p.collection_id || state.cid, [p.id], { navigate: false });
      await openProject(p.id);
    } catch (e) { toast(e.message, 5000); }
  };
  main().innerHTML = `
    <div class="page" style="max-width:760px;padding-top:40px">
      <div class="flex" style="gap:8px;margin-bottom:16px">
        <button class="btn sm" id="viHome">← 返回首页</button>
        <button class="btn sm" id="viProject">← 返回项目</button>
      </div>
      <div class="card" style="padding:26px 28px">
        <div class="muted" style="font-size:12px">${esc((d.collection && d.collection.name) || '视频')}</div>
        <h1 style="margin:6px 0 8px;font-size:24px">${esc(p.name || '未命名视频')}</h1>
        <div class="muted">${fmtDur(p.duration)} · ${p.width || 0}×${p.height || 0} · ${(d.segments || []).length} 条字幕</div>
        <div style="margin-top:14px"><span class="chip ${finished ? 'ok' : failed ? 'bad' : ''}">${collVideoStatus(p)}</span></div>
        ${busy ? `<div style="margin-top:22px"><div class="bar"><i style="width:${Math.round((p.progress || 0) * 100)}%"></i></div>
          <div class="muted" style="margin-top:8px;font-size:12.5px">${esc(p.message || p.stage || '处理中')} · ${Math.round((p.progress || 0) * 100)}%</div></div>` : ''}
        ${failed && p.error ? `<div style="margin-top:16px;padding:12px;background:var(--red-weak);border-radius:10px;color:#8c2b2e;font-size:12.5px">${esc(p.error)}</div>` : ''}

        <div class="flex" style="gap:10px;margin-top:26px;flex-wrap:wrap">
          ${busy ? (paused ? `<button class="btn" id="viResume">继续处理</button>`
                           : `<button class="btn" id="viPause">暂停处理</button>`) : ''}
          ${busy ? `<button class="btn" id="viCancel">取消处理</button>` : ''}
          ${finished ? `<button class="btn primary" id="viReview">打开字幕 / 审核</button>` : ''}
          ${!finished && !busy ? `<button class="btn primary" id="viStart">${failed || cancelled ? '重新处理' : '开始处理'}</button>` : ''}
          ${!finished ? `<button class="btn" id="viSettings">视频设置</button>` : ''}
        </div>

        ${!finished && !busy ? `<div class="hint" style="margin-top:20px">
          这个视频还没有处理。可以点「开始处理」，或先打开「视频设置」调整语言、字幕模式；
          未完成的视频不能打开字幕列表。
        </div>` : ''}
        ${busy ? `<div class="hint" style="margin-top:20px">处理中可以点「取消处理」；也可以返回项目或首页，任务会留在后台。</div>` : ''}
        ${finished ? `<div class="hint" style="margin-top:20px">处理已完成，点「打开字幕 / 审核」查看和修改字幕。</div>` : ''}
      </div>
    </div>`;
  $('#viHome').onclick = backHome;
  $('#viProject').onclick = backProject;
  if ($('#viReview')) $('#viReview').onclick = () => openProject(p.id);
  if ($('#viStart')) $('#viStart').onclick = start;
  if ($('#viSettings')) $('#viSettings').onclick = async () => {
    await videoSettingsDialog(p, p.collection_id || state.cid);
    openVideoIntro(p.id);
  };
  if ($('#viCancel')) $('#viCancel').onclick = async () => {
    try {
      await api('/api/projects/' + p.id + '/cancel', { method: 'POST', body: '{}' });
      toast('已取消处理');
      openVideoIntro(p.id);
    } catch (e) { toast(e.message, 5000); }
  };
  const viToggle = async (act) => {
    try {
      const r = await api(`/api/projects/${p.id}/${act}`, { method: 'POST', body: '{}' });
      toast(r.message || (act === 'pause' ? '已请求暂停' : '已继续'), 3000);
      await loadProjects();
      await openVideoIntro(p.id);
    } catch (e) { toast(e.message, 5000); }
  };
  if ($('#viPause')) $('#viPause').onclick = () => viToggle('pause');
  if ($('#viResume')) $('#viResume').onclick = () => viToggle('resume');
}

async function openProject(id) {
  const seq = ++state.openSeq;
  state.pollGen = (state.pollGen || 0) + 1;
  const gen = state.pollGen;
  clearTimeout(state.pollTimer);
  const data = await api('/api/projects/' + id);
  if (seq !== state.openSeq) return;      // 用户又点了别的项目，旧响应丢掉
  const prevPid = state.data && state.data.project && state.data.project.id;
  if (prevPid !== id) {
    // 筛选/搜索/AI 会话都是「每个项目独立」的，切项目必须清掉
    state.filter = 'all';
    state.query = '';
    state.aiMessages = [];
    state.aiProjectId = id;
    state.keepPlay = null;
    state.overlayKey = '';
    state.pendingActiveId = null;
  }
  state.data = data;
  state.jobStart = 0;
  state.jobId = null;
  const p = data.project;
  if (!p) return;
  if (['created', 'running', 'rendering', 'queued', 'translating', 'paused', 'pausing'].includes(p.status)) {
    setView('job'); jobView();
    pollJob(id, gen);
  } else if (p.status === 'failed' && !(data.segments || []).length) {
    setView('job'); jobView();
  } else if (p.status === 'cancelled') {
    setView('job'); jobView();
  } else {
    setView('review'); reviewView();
  }
  renderSide();
  const ai = $('#aiPanel');
  if (ai && !ai.classList.contains('hidden')) renderAssistant();
}

function startJobPoll(id) {
  state.pollGen = (state.pollGen || 0) + 1;
  clearTimeout(state.pollTimer);
  pollJob(id, state.pollGen);
}

function pollJob(id, gen) {
  clearTimeout(state.pollTimer);
  if (gen !== state.pollGen) return;
  state.pollTimer = setTimeout(async () => {
    if (gen !== state.pollGen) return;
    let st;
    try {
      st = await api(`/api/projects/${id}/status`);
      state.pollFails = 0;
    } catch (e) {
      // 项目被删掉或服务断了，别无限重试
      state.pollFails = (state.pollFails || 0) + 1;
      if (state.pollFails < 5) pollJob(id, gen);
      return;
    }
    if (gen !== state.pollGen) return;
    // 当前打开的项目已经换了：旧项目的轮询必须停，不能覆盖 state.data
    const curPid = state.data && state.data.project && state.data.project.id;
    if (curPid && curPid !== id) return;
    const p = st.project || {};
    const stt = p.status;
    const finished = ['review', 'done'].includes(stt);
    const dead = ['failed', 'cancelled'].includes(stt);
    state.data = { ...(state.data || {}), project: p, stats: st.stats || {},
                   live: st.live || {} };

    // 用户可能已经切到设置/说明页，这时只后台刷新，绝不把界面抢回来
    if (state.view !== 'job') {
      if (finished) {
        await loadProjects();
        toast(`项目「${p.name}」处理完成，可以开始审核了`, 4000);
      } else if (!dead) {
        pollJob(id, gen);
      } else {
        await loadProjects();
      }
      renderSide();
      return;
    }
    if (finished) {
      try {
        const full = await api('/api/projects/' + id);
        if (gen !== state.pollGen) return;
        state.data = full;
      } catch (e) {
        pollJob(id, gen);
        return;
      }
      await loadProjects();
      state.overlayKey = '';
      setView('review'); reviewView(); renderSide();
    } else if (dead) {
      await loadProjects();
      jobView(); renderSide();
    } else {
      jobView();
      pollJob(id, gen);
    }
  }, 900);
}

/* ---------------------------------------------------------------- 进度页 */
function jobView() {
  const d = state.data;
  if (!d) return homeView();
  const p = d.project;
  const prog = Math.round((p.progress || 0) * 100);
  const stages = p.status === 'rendering'
    ? [['准备渲染', 0.04], ['逐帧合成字幕', 0.2], ['封装输出', 0.9]]
    : [
      ['读取视频', 0.02], ['分析画面', 0.06], ['语音识别', 0.15],
      ['智能断句', 0.64], ['翻译', 0.68], ['生成字幕表', 0.96],
    ];
  const failed = p.status === 'failed';
  const cancelled = p.status === 'cancelled';
  const queued = p.status === 'queued';
  const paused = ['paused', 'pausing'].includes(p.status);
  const cur = p.progress || 0;

  // 进度条与已用/预计时间：以前只有一个百分比，长任务看不出「还要多久」
  if (state.jobId !== p.id) { state.jobId = p.id; state.jobStart = 0; }
  if (!state.jobStart) state.jobStart = Date.now();
  const elapsed = Math.max(0, (Date.now() - state.jobStart) / 1000);
  const stageText = `${p.stage || ''} ${p.message || ''}`;
  // 进度百分比不是线性的：回译自检/润色开始时 progress 已经接近 100%，
  // 再按 elapsed*(1-cur)/cur 算就会得出“还要 5 秒”这种明显错误的结果。
  const checking = /回译|自检|润色/.test(stageText);
  const eta = (!checking && cur > 0.05 && cur < 0.9) ? elapsed * (1 - cur) / cur : 0;
  const etaText = checking
    ? ' · 正在回译自检，剩余时间取决于接口响应'
    : (cur >= 0.9 ? ' · 收尾中' : (eta ? ` · 预计还要 ${fmtDur(eta)}` : ''));
  const running = !(failed || cancelled || queued || paused);

  main().innerHTML = `
    <div class="page" style="max-width:760px;padding-top:52px">
      <div class="card" style="padding:28px 30px">
        <div style="font-size:19px;font-weight:700">${esc(p.name)}</div>
        <div class="muted" style="font-size:12.5px;margin-top:4px">${esc(p.video_path)}</div>
        <div style="height:24px"></div>
        <div class="bar"><i style="width:${prog}%"></i></div>
        <div class="flex" style="margin-top:10px">
          <span class="flex" style="gap:8px">${(failed || cancelled || paused) ? '' : '<span class="spin"></span>'}
            <span style="font-size:13px">${esc(p.message || p.stage || '处理中')}</span></span>
          <span class="grow"></span>
          <span class="mono muted" style="font-size:12px">${prog}%</span>
        </div>
        ${running ? `<div class="muted" style="font-size:12px;margin-top:6px">
           已用 ${fmtDur(elapsed)}${etaText}
         </div>` : ''}
        ${queued ? '' : `<ul class="stage-list">
          ${stages.map(([name, at]) => {
            const done = cur > at + 0.02;
            const now = !done && cur >= at - 0.01 && !failed && !cancelled;
            return `<li class="${done ? 'done' : now ? 'now' : ''}"><span class="dot"></span>${name}</li>`;
          }).join('')}
        </ul>`}
        ${queued ? `<div class="muted" style="margin-top:16px;font-size:12.5px">
            正在排队。可以先去处理别的项目，轮到它会自动开始——这个页面不用一直开着。</div>` : ''}
        ${failed ? `<div style="margin-top:16px;padding:12px;background:var(--red-weak);border-radius:10px;font-size:12.5px;color:#8c2b2e">
            出错了：${esc(p.error || '未知错误')}</div>` : ''}
        <div class="flex" style="margin-top:22px">
          ${(failed || cancelled)
            ? '<button class="btn primary" id="btnRetry">重试</button><button class="btn" id="btnRetryOpts">改设置后重试</button>'
            : (paused
              ? '<button class="btn primary" id="btnResume">继续</button>'
              : '<button class="btn" id="btnPause">暂停</button>')
              + '<button class="btn" id="btnCancel">取消</button>'}
          <button class="btn" id="btnBack">${(failed || cancelled)
            ? ((d.segments || []).length ? '返回审核页' : '返回首页')
            : '返回首页'}</button>
          <div class="grow"></div>
          ${(failed || cancelled) ? '<span class="muted" style="font-size:12px">重试会按原来的设置从头再跑一次</span>' : ''}
          ${p.stage?.includes('下载') ? '<span class="muted" style="font-size:12px">首次使用需要下载语音模型，请耐心等待</span>' : ''}
        </div>
      </div>
    </div>`;

  if ($('#btnRetry')) {
    $('#btnRetry').onclick = async () => {
      const btn = $('#btnRetry');
      btn.disabled = true;
      btn.textContent = '正在重试…';
      await retryProject(p);
    };
  }
  if ($('#btnRetryOpts')) {
    $('#btnRetryOpts').onclick = () => {
      const pr = state.data.project;
      const opt = pr.options || {};
      showNewDialog(pr.video_path, {
        projectId: pr.id,
        options: {
          src_lang: pr.src_lang || 'auto',
          dst_lang: pr.dst_lang || 'zh',
          use_embedded: opt.use_embedded || 'auto',
          erase: opt.erase, erase_mode: opt.erase_mode,
          bilingual: opt.bilingual !== false,
          translate: opt.translate || {},
          asr_prompt: opt.asr_prompt || '',
        },
      });
    };
  }
  if ($('#btnBack')) {
    $('#btnBack').onclick = () => {
      if ((d.segments || []).length) { setView('review'); reviewView(); }
      else { setView('home'); homeView(); }
    };
  }
  if ($('#btnCancel')) {
    $('#btnCancel').onclick = async () => {
      await api(`/api/projects/${p.id}/cancel`, { method: 'POST', body: '{}' });
      toast('已取消');
      await loadProjects();
      await openVideoIntro(p.id);
    };
  }
  if ($('#btnPause')) {
    $('#btnPause').onclick = async () => {
      try {
        const r = await api(`/api/projects/${p.id}/pause`, { method: 'POST', body: '{}' });
        toast(r.message || '已请求暂停', 3000);
        await openProject(p.id);
      } catch (e) { toast(e.message, 5000); }
    };
  }
  if ($('#btnResume')) {
    $('#btnResume').onclick = async () => {
      try {
        const r = await api(`/api/projects/${p.id}/resume`, { method: 'POST', body: '{}' });
        toast(r.message || '已继续', 3000);
        await openProject(p.id);
      } catch (e) { toast(e.message, 5000); }
    };
  }
}

/* ---------------------------------------------------------------- 审核页 */
function reviewView() {
  const d = state.data;
  if (!d) return homeView();
  const p = d.project;
  const busy = isBusyStatus(p.status);
  if (state.reviewPid !== p.id) state.timelineOpen = false;
  const segs = d.segments || [];
  const flagged = segs.filter(isFlagged);
  const approved = segs.filter(s => s.status === 'approved').length;
  const h = p.height || 1080, w = p.width || 1920;
  const eraseOn = !!((p.layout || {}).erase);
  const eraseAvailable = (p.sub_mode === 'hard' || p.sub_mode === 'ocr') &&
    p.band_top != null && p.band_bottom != null;

  main().innerHTML = `
    <div class="page">
      <div class="review-head">
        <div class="review-title" title="${esc(p.name)}">
          ${(d.collection && d.collection.id) ? `<button class="btn sm crumb-btn" id="collBack" title="返回项目：${esc(d.collection.name || '')}">← 返回项目</button>` : ''}
          <div class="review-name">${esc(p.name)}</div>
          <div class="review-meta muted">
            ${fmtDur(p.duration)} · ${w}×${h} · ${segs.length} 条 ·
            ${subModeText(p)}${(p.options && p.options.erase && !['hard', 'ocr'].includes(p.sub_mode))
              ? ' · 擦除未生效（没检测到画面里的字幕）' : ''}${langHint(p)}${audioHint(p)}${asrHint(p)}
          </div>
          <div class="review-progress" title="审校完成度">
            <div class="rp-track"><i id="rpFill"></i></div>
            <span class="rp-text" id="rpText">已确认 0 / 0</span>
          </div>
        </div>
        <div class="review-actions">
          <button class="btn" id="btnApproveAll" title="只标记当前筛选/搜索出来的条目">全部通过</button>
          <button class="btn sm" id="btnUndo" title="撤销上一步（Ctrl+Z）" disabled>↶ 撤销</button>
          <button class="btn sm" id="btnRedo" title="重做（Ctrl+Y）" disabled>↷ 重做</button>
          <button class="btn sm" id="btnTimeline">${state.timelineOpen ? '关闭时间轴' : '时间轴'}</button>
          <details class="menu" id="exportMenu">
            <summary class="btn" title="只导出字幕文件，不导出视频">导出字幕 ▾</summary>
            <div class="menu-body">
              <button data-export="srt-bi">SRT（中英对照）</button>
              <button data-export="srt-cn">SRT（仅译文）</button>
              <button data-export="xlsx">翻译表 Excel</button>
            </div>
          </details>
          <details class="menu" id="polishMenu">
            <summary class="btn" title="重新翻译 / 润色 / 术语表 / AI 配音 / 软字幕封装 / 删除项目">其他功能 ▾</summary>
            <div class="menu-body">
              <button id="btnRetrans" title="${busy ? '正在处理中，完成或取消后才能重新翻译' : '只重译当前筛选/搜索出来的条目'}" ${busy ? 'disabled' : ''}>重新翻译</button>
              <button id="btnRegen" title="${busy ? '正在处理中，完成或取消后才能重新生成' : '重新识别/翻译整个项目'}" ${busy ? 'disabled' : ''}>重新生成</button>
              <div class="menu-sep"></div>
              <button id="btnAiReview" ${busy ? 'disabled' : ''}>AI 校对（先看 diff）…</button>
              <button id="btnBatchFix" ${busy ? 'disabled' : ''}>批量纠错…</button>
              <button id="btnReplace" ${busy ? 'disabled' : ''}>批量替换…</button>
              <div class="menu-sep"></div>
              <button id="btnPolish" ${busy ? 'disabled' : ''} title="用大模型润色当前选中这条译文">润色当前条</button>
              <button id="btnPolishList" ${busy ? 'disabled' : ''}>润色当前列表（<span id="polishCount">0</span> 条）</button>
              <div class="menu-sep"></div>
              <button id="btnGlossary" title="人名、地名、专有名词的固定译法">术语表</button>
              ${(state.teamStatus || {}).team_mode ? '<button id="btnProjectMembers" title="邀请固定账号加入这个项目，并指定项目角色">项目成员 / 邀请…</button>' : ''}
              <div class="menu-sep"></div>
              <button id="btnDub" ${busy ? 'disabled' : ''} title="用本地 AI 把译文合成配音，替换原音频">AI 配音成片</button>
              <button id="btnMux" ${busy ? 'disabled' : ''} title="不重编码，字幕轨直接封进视频（mkv，无损、秒级）">软字幕封装（mkv）</button>
              <button id="btnDeleteProj" style="color:#d64545" title="删除这个项目和它的全部文件">删除项目</button>
            </div>
          </details>
          <button class="btn primary" id="btnRender" ${busy ? 'disabled title="正在处理中，完成或取消后才能生成视频"' : ''}>生成视频</button>
        </div>
      </div>

      ${busy ? '<div class="hint" style="margin:8px 0">正在处理中，重新翻译 / 重新生成 / 渲染等操作暂不可用；完成或取消后自动恢复。</div>' : ''}
      ${p.error ? `<div class="err-banner">
        <div>⚠ ${esc(p.error)}</div>
        <div class="grow"></div>
        <button class="btn sm" id="btnRetryRender">${/渲染|ffmpeg/i.test(p.error) ? '重试渲染' : '重新生成'}</button>
        <button class="btn sm ghost" id="btnDismissErr">知道了</button>
      </div>` : ''}

      <div class="review${state.timelineOpen ? ' timeline-mode' : ''}">
        <div class="card player-card" style="--player-max:calc(58vh * ${w} / ${h})">          <div class="video-wrap" id="vwrap" style="aspect-ratio:${w}/${h}">
            <video id="video" src="${videoSrc(p)}" controls preload="metadata"></video>
            <div class="overlay" id="overlay"></div>
          </div>
          <div class="player-foot">
            <span class="timecode" id="tc">00:00.0 / ${fmtMs((p.duration || 0) * 1000)}</span>
            <div class="grow"></div>
            <label class="flex muted" style="font-size:12px;cursor:pointer" title="播放时表格自动滚到当前这条">
              <input type="checkbox" id="followToggle" ${state.follow ? 'checked' : ''}> 跟随播放
            </label>
            <label class="flex muted" style="font-size:12px;cursor:pointer" title="在原字幕所在的位置画一个虚线框">
              <input type="checkbox" id="ovToggle" ${state.overlay ? 'checked' : ''}> 标注原字幕区域
            </label>
            <label class="flex muted" id="eraseWrap" style="font-size:12px;cursor:pointer"
              title="${eraseAvailable ? '把画面里的原字幕抹掉（按周边像素插值），中文就能贴底显示；下次「生成视频」生效' : '没有检测到画面里的原字幕区域，无法擦除'}">
              <input type="checkbox" id="eraseToggle" ${eraseOn ? 'checked' : ''} ${eraseAvailable ? '' : 'disabled'}> 擦除原字幕
            </label>
            <select class="input sm" id="eraseModeSel" title="快速=周边插值；无痕=AI 生成修复（慢）"
              style="width:auto;${eraseOn && eraseAvailable ? '' : 'display:none'}">
              <option value="fast">快速擦除</option>
              <option value="ai">无痕 AI（慢）</option>
            </select>
            <div class="flex" style="gap:8px;min-width:260px" title="调整所有字幕的垂直位置（整片生效）">
              <span class="muted" style="font-size:12px">字幕位置</span>
              <input type="range" id="posRange" min="-300" max="600" step="5" style="width:110px" title="也可以直接在画面上拖动当前字幕">
              <span class="mono" id="posVal" style="font-size:11px;width:56px">0 px</span>
              <button class="btn sm" id="posReset" title="恢复默认位置">复位</button>
            </div>
            ${(p.sub_mode === 'hard' || p.sub_mode === 'ocr') && p.band_top != null ? `
            <div class="flex" style="gap:6px;min-width:230px" title="只移动检测到的原字幕区域（擦除范围 / 译文字幕避让用）">
              <span class="muted" style="font-size:12px">原字幕区域</span>
              <button class="btn sm" id="bandUp" title="原字幕区域上移">↑</button>
              <button class="btn sm" id="bandDown" title="原字幕区域下移">↓</button>
              <button class="btn sm" id="bandReset" title="恢复检测位置">复位</button>
              <span class="mono" id="bandVal" style="font-size:11px">0 px</span>
            </div>` : ''}
            <button class="btn sm" id="btnPreview">打开输出文件夹</button>
          </div>
          ${(p.layout && p.layout.band_reject && p.sub_mode === 'none') ? `
          <div class="hint" style="margin-top:6px">
            画面里检测到文字，但出现太少或内容固定不变（台标/招牌/片头字），已按「无字幕」处理。
          </div>` : ''}
          <div class="hint" id="lamaHint" style="display:none;margin-top:6px">
            无痕擦除需要先下载模型（约 208MB，只下一次）。
            <button class="btn sm" id="btnLama">下载模型</button>
            <span id="lamaProg" class="muted"></span>
          </div>
          ${downloadLinks(p)}
        </div>

        <div class="card table-card">
          <div class="table-head">
            <div class="tabs" id="tabs">
              <button class="tab${state.filter === 'all' ? ' active' : ''}" data-f="all">全部 <span class="muted">${segs.length}</span></button>
              <button class="tab${state.filter === 'flag' ? ' active' : ''}" data-f="flag">需复核 <span class="muted">${flagged.length}</span></button>
              <button class="tab${state.filter === 'todo' ? ' active' : ''}" data-f="todo">未审 <span class="muted">${segs.length - approved}</span></button>
            </div>
            <div class="grow"></div>
            <label class="flex muted" style="font-size:12px;cursor:pointer" title="显示机翻原文，改动处高亮">
              <input type="checkbox" id="diffToggle" ${state.diff ? 'checked' : ''}> 对比机翻
            </label>
            <input class="input sm search" id="searchBox" placeholder="搜索原文 / 译文" value="${esc(state.query || '')}">
            <input class="input sm jump" id="jumpBox" placeholder="跳到 时:分:秒" title="支持 1:23:45 / 23:45 / 5025（秒）">
            <button class="btn sm" id="btnSemantic">语义断句</button>
            <button class="btn sm" id="btnImportSrt">导入字幕</button>
            <button class="btn sm" id="btnAddCue">＋ 添加字幕</button>
          </div>
          <div class="rows" id="rows"></div>
        </div>
      </div>
      <div class="card timeline-card${state.timelineOpen ? '' : ' hidden'}" id="timelineCard">
        <div class="tl-head">
          <div><b>字幕时间轴</b>
            <span class="muted" style="font-size:11.5px;margin-left:8px">拖动字幕块改时间，拖两端改入点/出点；点字幕块单独编辑</span></div>
          <div class="grow"></div>
          <button class="btn sm" id="tlOut" title="缩小时间轴">−</button>
          <span class="mono muted" id="tlZoomVal" style="font-size:11px;width:58px;text-align:center"></span>
          <button class="btn sm" id="tlIn" title="放大时间轴">+</button>
          <button class="btn sm" id="tlFit">适应全片</button>
          <button class="btn sm" id="tlAddTrack" title="新增一条字幕轨道">+ 轨道</button>
          <button class="btn sm" id="tlAutoLane" title="把时间上重叠的字幕自动分到不同轨道">自动分轨</button>
          <button class="btn sm" id="tlSpeakerLane" title="按说话人分到不同轨道">按说话人分轨</button>
        </div>
        <div class="tl-scroll" id="tlScroll"><div class="tl-inner" id="tlInner"></div></div>
        <div class="hint" style="font-size:11px;margin-top:5px">字幕时间重叠时点「自动分轨」；有说话人信息时点「按说话人分轨」；也可以点单条字幕在编辑里手动选轨。轨道最多 8 条。</div>
      </div>
      <div class="muted" style="font-size:11.5px;margin-top:14px;line-height:1.9">
        快捷键：<span class="kbd">空格</span> 播放 ·
        <span class="kbd">J</span>/<span class="kbd">K</span> 上/下一条 ·
        <span class="kbd">Enter</span> 通过并跳下一条 ·
        <span class="kbd">Ctrl</span>+<span class="kbd">Enter</span> 重译当前条
      </div>
    </div>`;

  if (state.reviewPid !== p.id) {
    state.reviewPid = p.id;
    state.timelineOpen = false;
    state.undoStack = [];
    state.redoStack = [];
  }
  state.active = segs.length ? 0 : -1;
  if (state.pendingActiveId) {
    // pendingActiveId 记的是「当前筛选后列表」里的条目，不能拿全量数组定位
    const vis = visibleSegs();
    const keep = vis.findIndex(s => s.id === state.pendingActiveId);
    state.pendingActiveId = null;
    if (keep >= 0) state.active = keep;
  }
  state.overlayKey = '';
  renderRows();
  drawOverlay();
  bindReview();
  renderTimeline();

  const v = $('#video');
  v.addEventListener('timeupdate', () => {
    $('#tc').textContent = `${fmtMs(v.currentTime * 1000)} / ${fmtMs((p.duration || 0) * 1000)}`;
    drawOverlay();
    updateTimelinePlayhead(v.currentTime);
    if (state.follow && !v.paused) followPlayhead(v.currentTime);
  });
  v.addEventListener('seeked', () => drawOverlay());
  v.addEventListener('pause', () => drawOverlay());
  v.addEventListener('loadedmetadata', () => {
    drawOverlay();
    // 有些编码能读出时长却解不出画面（宽高为 0）
    if (v.videoWidth === 0) autoProxy(p, v);
  });
  v.addEventListener('error', () => autoProxy(p, v));
  // mpeg4/mp4v、wmv 这类编码，浏览器可能既不报错也不出画面，超时兜底
  setTimeout(() => {
    if (v.readyState === 0 && v.videoWidth === 0) autoProxy(p, v);
  }, 2500);
  // 处理流程里已经在后台转预览：显示进度条，转好自动切过去（不用等播放失败）
  const lay0 = p.layout || {};
  if (!lay0.preview_ready && (lay0.previewing || lay0.needs_preview)) {
    setTimeout(() => autoProxy(p, v), 300);
  }

  // 保存/撤销等操作会重建整页，这里把播放位置和滚动位置恢复回去
  const keep = state.keepPlay;
  state.keepPlay = null;
  if (keep) {
    const restore = () => {
      try {
        if (keep.t > 0.05) v.currentTime = keep.t;
        if (!keep.paused) v.play().catch(() => {});
      } catch (e) { /* 忽略 */ }
      requestAnimationFrame(() => window.scrollTo(0, keep.y || 0));
    };
    if (v.readyState >= 1) restore();
    else v.addEventListener('loadedmetadata', restore, { once: true });
  }
}

/* 浏览器解不了的编码/容器 → 自动转一份 H.264 预览，不用用户点 */
async function autoProxy(p, v) {
  if (!v || !v.isConnected) return;
  if (!state.data || !state.data.project || state.data.project.id !== p.id) return;
  const wrap = v.closest ? v.closest('.video-wrap') : $('#vwrap');
  if (!wrap || wrap.querySelector('.proxy-bar')) return;
  if ((v.getAttribute('src') || '').includes('preview=1')) return;

  const lay = p.layout || {};
  if (lay.preview_ready) {
    switchToPreview(v, p, v.currentTime || 0);
    return;
  }

  const bar = document.createElement('div');
  bar.className = 'proxy-bar';
  bar.innerHTML = `<div class="spin"></div>
    <div style="margin-top:10px">这个格式浏览器解不了，正在生成预览版…</div>
    <div class="muted proxy-elapsed" style="font-size:11px;margin-top:6px">已等待 0 秒</div>
    <div class="muted" style="font-size:11px;margin-top:2px">只影响预览，成片输出不受影响</div>`;
  wrap.appendChild(bar);

  const at = v.currentTime || 0;
  try {
    await api(`/api/projects/${p.id}/proxy`, { method: 'POST', body: '{}' });
  } catch (e) {
    bar.innerHTML = `<div>预览生成失败：${esc(e.message)}</div>`;
    return;
  }

  const t0 = Date.now();
  const timer = setInterval(async () => {
    if (!v.isConnected || !state.data || !state.data.project ||
        state.data.project.id !== p.id) {
      clearInterval(timer);
      return;
    }
    try {
      const d = await api('/api/projects/' + p.id);
      const l = d.project.layout || {};
      if (l.preview_ready) {
        clearInterval(timer);
        bar.remove();
        switchToPreview(v, p, at);
        toast('预览版已就绪');
        return;
      }
      if (l.preview_error) {
        clearInterval(timer);
        bar.innerHTML = `<div>预览生成失败：${esc(l.preview_error)}</div>
          <button class="btn sm primary" id="retryProxy" style="margin-top:10px">重试</button>`;
        $('#retryProxy').onclick = () => { bar.remove(); autoProxy(p, v); };
        return;
      }
      // 显示已等待时长，避免用户以为卡死
      const el = bar.querySelector('.proxy-elapsed');
      if (el) el.textContent = `已等待 ${Math.round((Date.now() - t0) / 1000)} 秒`;
    } catch (e) { /* 继续等 */ }
  }, 2000);
}

function switchToPreview(v, p, t) {
  v.src = mediaUrl(`/api/projects/${p.id}/video?preview=1`);
  v.addEventListener('loadedmetadata', () => {
    if (t > 0) v.currentTime = t;
  }, { once: true });
  v.load();
}

function isFlagged(s) {
  return !!(s.flags || '').trim() || !((s.final || '').trim());
}

function isBusyStatus(st) {
  return ['running', 'queued', 'translating', 'rendering', 'paused', 'pausing'].includes(String(st || ''));
}

function subModeText(p) {
  if (p.sub_mode === 'hard') return '检测到原字幕，中文置于上方';
  if (p.sub_mode === 'ocr') return 'OCR 读取画面字幕';
  if (p.sub_mode === 'soft') return '使用内嵌字幕';
  if (p.sub_mode === 'soft-fallback') return '内嵌字幕读不出来，已改用语音识别';
  return '无原字幕';
}

/* 自动识别语言但置信度很低时提醒：多半是片头音乐/多语种，手动指定语言能明显更准 */
function langHint(p) {
  const lay = p.layout || {};
  if (!lay.src_was_auto) return '';
  const prob = Number(lay.lang_prob || 0);
  if (prob > 0 && prob < 0.5) {
    return ` · 语言识别置信度只有 ${Math.round(prob * 100)}%，建议在「重新生成」里手动指定原语言`;
  }
  return '';
}

/* 多音轨片源：告诉用户这次用的是第几条音轨 */
function asrHint(p) {
  const l = (p && p.layout) || {};
  if (!l.asr_device) return '';
  const model = l.asr_model ? String(l.asr_model) : '';
  const dev = l.asr_device === 'cuda' ? 'GPU' : (l.asr_device === 'cpu' ? 'CPU' : l.asr_device);
  return ` · 识别 ${model ? esc(model) + ' / ' : ''}${esc(dev)}`;
}

function audioHint(p) {
  const idx = (p.layout || {}).audio_track;
  if (idx === null || idx === undefined) return '';
  return ` · 使用第 ${Number(idx) + 1} 条音轨`;
}

/* 已经产出的成片都在这里列出来，各自单独下载（以前只显示最后一个） */
function downloadLinks(p) {
  const lay = p.layout || {};
  const items = [];
  if (p.out_path) {
    // 老版本把软字幕 mkv 也写进 out_path 了，按扩展名认一下，别标错
    const isMux = /\.mkv$/i.test(p.out_path);
    items.push([isMux ? 'mux' : 'render', p.out_path, isMux ? '软字幕封装' : '硬字幕成片']);
  }
  if (lay.mux_path && lay.mux_path !== p.out_path) {
    items.push(['mux', lay.mux_path, '软字幕封装']);
  }
  if (lay.dub_path) items.push(['dub', lay.dub_path, '配音版']);
  if (!items.length) return '';
  return '<div class="dl-row">' + items.map(([kind, path, label]) =>
    `<a class="dl" href="${esc(mediaUrl(`/api/projects/${p.id}/download?kind=${kind}`))}">`
    + `下载${label}：${esc(basename(path))}</a>`).join('') + '</div>';
}

/* 双语（译文上、原文下）；纯转录没有译文，不算双语 */
function subtitleCfgFor(p) {
  const g = (state.settings && state.settings.subtitle) || {};
  const coll = (state.data && state.data.collection && state.data.collection.options
    && state.data.collection.options.subtitle) || {};
  const vid = (p && p.options && p.options.subtitle) || {};
  return { ...g, ...coll, ...vid };
}

function isBilingualProject(p) {
  const o = { ...((state.data && state.data.collection && state.data.collection.options) || {}),
              ...((p && p.options) || {}) };
  return o.mode !== 'transcribe' && o.bilingual !== false;
}

/* 与后端 build_ass 保持同一套边距规则（含双语/内嵌字幕给原文让出的那一行） */
function cnMarginPx(p, cfg, h, w) {
  const c = cfg || {};
  const size = Math.round(previewFontPx(c, h, w));
  const lineH = Math.trunc(size * 1.28);
  const bottom = Math.max(10, Math.round(Number(c.bottom_margin ?? 40) * h / 1080));
  const gap = Math.max(6, Math.round(Number(c.band_gap ?? 16) * h / 1080));
  const shift = Number((p.layout && p.layout.cn_shift) || 0);
  let m;
  if (p.band_top != null) m = Math.max(bottom, Math.round(h - p.band_top + gap));
  else if (p.sub_mode === 'soft' && isBilingualProject(p)) m = bottom + Math.trunc(lineH * 1.3);
  else if (isBilingualProject(p)) m = bottom + Math.trunc(lineH * 1.15);
  else m = bottom;
  return Math.max(6, m + shift);
}

function visibleSegs() {
  const segs = state.data?.segments || [];
  let list = segs;
  if (state.filter === 'flag') list = list.filter(isFlagged);
  else if (state.filter === 'todo') list = list.filter(s => s.status !== 'approved');
  const q = (state.query || '').trim().toLowerCase();
  if (q) list = list.filter(s => (((s.source || '') + ' ' + (s.final || '')).toLowerCase()).includes(q));
  return list;
}

/* 审校完成度：已确认 / 总数 */
function updateReviewProgress() {
  const fill = $('#rpFill');
  const txt = $('#rpText');
  if (!fill || !txt) return;
  const segs = (state.data && state.data.segments) || [];
  const total = segs.length;
  const done = segs.filter(s => s.status === 'approved').length;
  fill.style.width = (total ? Math.round(done * 100 / total) : 0) + '%';
  txt.textContent = `已确认 ${done} / ${total}`;
  txt.style.color = total && done === total ? 'var(--green)' : '';
}

/* 「润色 ▾」菜单里显示的条数：当前列表里真正会被润色的条目 */
function updatePolishCount() {
  const el = $('#polishCount');
  if (!el) return;
  const n = visibleSegs().filter(s => (s.final || '').trim() && s.status !== 'approved').length;
  el.textContent = String(n);
  updateReviewProgress();
}


/* ------------------------------------------------------------ 校对历史 / diff */
function snapSegs() {
  return (state.data?.segments || []).map(s => ({
    id: s.id, source: s.source || '', final: s.final || '',
    status: s.status || 'machine',
    start_ms: s.start_ms, end_ms: s.end_ms,
    speaker: s.speaker || '', track: s.track || '',
    style: (s.style && typeof s.style === 'object') ? { ...s.style } : {},
  }));
}

function pushHistory(snap) {
  state.undoStack.push(snap || snapSegs());
  if (state.undoStack.length > 100) state.undoStack.shift();
  state.redoStack = [];
  updateHistoryButtons();
}

function updateHistoryButtons() {
  const u = $('#btnUndo'), r = $('#btnRedo');
  if (u) u.disabled = !state.undoStack.length;
  if (r) r.disabled = !state.redoStack.length;
}

async function restoreSnapshot(snap) {
  const pid = state.data?.project?.id;
  if (!pid || !snap) return;
  const updates = snap.map(s => ({
    id: s.id, source: s.source, final: s.final, status: s.status,
    start_ms: s.start_ms, end_ms: s.end_ms,
    speaker: s.speaker || '', track: s.track || '',
    style: s.style || {},
  }));
  await api(`/api/projects/${pid}/segments`, {
    method: 'POST', body: JSON.stringify({ updates }),
  });
  await reload();
}

async function undoReview() {
  if (!state.undoStack.length) return toast('没有可撤销的操作');
  const cur = snapSegs();
  const snap = state.undoStack.pop();
  state.redoStack.push(cur);
  try { await restoreSnapshot(snap); toast('已撤销'); }
  catch (e) { state.undoStack.push(snap); toast(e.message, 4000); }
  updateHistoryButtons();
}

async function redoReview() {
  if (!state.redoStack.length) return toast('没有可重做的操作');
  const cur = snapSegs();
  const snap = state.redoStack.pop();
  state.undoStack.push(cur);
  try { await restoreSnapshot(snap); toast('已重做'); }
  catch (e) { state.redoStack.push(snap); toast(e.message, 4000); }
  updateHistoryButtons();
}

/* 字级 diff：返回 {oldHtml,newHtml}，把增删字符包成 span */
function diffHtml(oldText, newText) {
  const a = Array.from(String(oldText || ''));
  const b = Array.from(String(newText || ''));
  const n = a.length, m = b.length;
  if (n * m > 40000) {
    return { oldHtml: esc(oldText), newHtml: esc(newText), changed: a.join('') !== b.join('') };
  }
  const dp = Array.from({ length: n + 1 }, () => new Uint16Array(m + 1));
  for (let i = n - 1; i >= 0; i--) {
    for (let j = m - 1; j >= 0; j--) {
      dp[i][j] = a[i] === b[j] ? dp[i + 1][j + 1] + 1 : Math.max(dp[i + 1][j], dp[i][j + 1]);
    }
  }
  let i = 0, j = 0, oh = '', nh = '';
  const push = (arr, cls, ch) => { arr += `<span class="${cls}">${esc(ch)}</span>`; return arr; };
  while (i < n && j < m) {
    if (a[i] === b[j]) { oh += esc(a[i]); nh += esc(b[j]); i++; j++; }
    else if (dp[i + 1][j] >= dp[i][j + 1]) { oh = push(oh, 'diff-del', a[i]); i++; }
    else { nh = push(nh, 'diff-ins', b[j]); j++; }
  }
  while (i < n) { oh = push(oh, 'diff-del', a[i]); i++; }
  while (j < m) { nh = push(nh, 'diff-ins', b[j]); j++; }
  return { oldHtml: oh, newHtml: nh, changed: a.join('') !== b.join('') };
}

function openReplaceDialog() {
  const root = $('#modalRoot');
  const p = state.data.project;
  const segs = visibleSegs();
  root.innerHTML = `
    <div class="modal-mask">
      <div class="modal" style="width:min(520px,94vw)">
        <div class="modal-head"><h3>批量替换</h3>
          <p>只影响当前筛选/搜索出来的 ${segs.length} 条；替换后可点“撤销”。</p></div>
        <div class="modal-body">
          <div class="field"><label>查找</label><input class="input" id="repFind" placeholder="要查找的文字"></div>
          <div class="field"><label>替换为</label><input class="input" id="repWith" placeholder="留空 = 删除"></div>
          <div class="row2">
            <div class="field"><label>范围</label>
              <select class="input" id="repField">
                <option value="final">译文</option><option value="source">原文</option>
              </select></div>
            <div class="field"><label class="flex" style="font-size:13px;margin-top:24px">
              <input type="checkbox" id="repRegex"> 正则</label></div>
          </div>
          <label class="flex" style="font-size:13px">
            <input type="checkbox" id="repSkip" checked> 跳过已通过的条目</label>
          <div class="hint" id="repInfo"></div>
        </div>
        <div class="modal-foot">
          <button class="btn" id="repCancel">取消</button>
          <button class="btn primary" id="repApply">替换</button>
        </div>
      </div>
    </div>`;
  $('#repCancel').onclick = () => { root.innerHTML = ''; };
  $('#repApply').onclick = async () => {
    const find = $('#repFind').value;
    if (!find) { $('#repInfo').textContent = '查找内容不能为空'; return; }
    const ids = segs.map(s => s.id);
    if (!ids.length) return;
    pushHistory();
    try {
      const r = await api(`/api/projects/${p.id}/replace`, {
        method: 'POST',
        body: JSON.stringify({
          find, replace: $('#repWith').value, field: $('#repField').value,
          regex: $('#repRegex').checked, skip_approved: $('#repSkip').checked, ids,
        }),
      });
      root.innerHTML = '';
      await reload();
      toast(`已替换 ${r.changed || 0} 条`);
    } catch (e) { toast(e.message, 5000); }
  };
}

function openAIReviewDialog(all) {
  const root = $('#modalRoot');
  const p = state.data.project;
  state.aiField = null;
  const source = all ? (state.data.segments || []) : visibleSegs();
  const segs = source.filter(s => (s.final || '').trim() || (s.source || '').trim());
  if (!segs.length) return toast(all ? '项目里没有可纠错的条目' : '当前列表没有可校对的条目');
  const ids = segs.map(s => s.id);
  root.innerHTML = `
    <div class="modal-mask">
      <div class="modal" style="width:min(760px,96vw)">
        <div class="modal-head"><h3>${all ? '批量纠错' : 'AI 校对'}</h3>
          <p>${all ? `检查整个项目的 ${ids.length} 条字幕；` : `检查当前筛选的 ${ids.length} 条字幕；`}
            先出 diff，确认后才写入，可逐条勾选，写入后能撤销。</p></div>
        <div class="modal-body">
          <div class="row2">
            <div class="field"><label>纠错内容</label>
              <select class="input" id="aiField">
                <option value="final">润色译文（更口语/通顺）</option>
                <option value="source">纠正原文（错别字/同音字）</option>
              </select></div>
            <div class="field" style="align-self:end">
              <button class="btn primary" id="aiRun">开始检查（${ids.length} 条）</button></div>
          </div>
          <div class="hint" id="aiInfo">使用设置里当前的翻译服务（大模型/Ollama）来做纠错；免费接口和云厂商逐句机翻不支持。</div>
          <div id="aiChanges" style="max-height:52vh;overflow:auto;display:grid;gap:8px"></div>
        </div>
        <div class="modal-foot">
          <button class="btn" id="aiCancel">关闭</button>
          <div class="grow"></div>
          <button class="btn" id="aiToggleAll">全选/全不选</button>
          <button class="btn primary" id="aiApply" disabled>应用选中</button>
        </div>
      </div>
    </div>`;
  $('#aiCancel').onclick = () => { root.innerHTML = ''; };
  $('#aiRun').onclick = async () => {
    const btn = $('#aiRun');
    const fieldSel = $('#aiField');
    const field = fieldSel.value;
    state.aiField = field;
    fieldSel.disabled = true;       // 结果和字段绑定，跑完之前不许改
    btn.disabled = true;
    const info = $('#aiInfo');
    if (info) info.textContent = 'AI 校对中…（会分块请求，可能需要几十秒）';
    try {
      const r = await api(`/api/projects/${p.id}/ai-review`, {
        method: 'POST',
        body: JSON.stringify({ ids, field }),
      });
      const changes = r.changes || [];
      if (!info) return;
      if (!changes.length) {
        info.textContent = '没有发现需要修改的条目。';
        fieldSel.disabled = false;
        state.aiField = null;
        return;
      }
      info.textContent = `发现 ${changes.length} 条建议修改；勾选后点“应用选中”。`;
      const box = $('#aiChanges');
      box.innerHTML = changes.map((c, i) => {
        const d = diffHtml(c.old, c.new);
        return `<label class="ai-change">
          <input type="checkbox" data-i="${i}" checked>
          <div style="min-width:0">
            <div class="ai-old">${d.oldHtml}</div>
            <div class="ai-new">${d.newHtml}</div>
          </div>
        </label>`;
      }).join('');
      state.aiChanges = changes;
      $('#aiApply').disabled = false;
      $('#aiToggleAll').onclick = () => {
        const boxes = Array.from(box.querySelectorAll('input[type=checkbox]'));
        const all = boxes.every(b => b.checked);
        boxes.forEach(b => { b.checked = !all; });
      };
      $('#aiApply').onclick = async () => {
        const picked = Array.from(box.querySelectorAll('input[type=checkbox]'))
          .filter(b => b.checked).map(b => changes[+b.dataset.i]);
        if (!picked.length) return toast('没有勾选任何修改');
        pushHistory();
        const applyField = state.aiField || field;
        try {
          await api(`/api/projects/${p.id}/segments`, {
            method: 'POST',
            body: JSON.stringify({ updates: picked.map(c => ({
              id: c.id, [applyField]: c.new, status: 'edited',
            })) }),
          });
          root.innerHTML = '';
          await reload();
          toast(`已应用 ${picked.length} 条 AI 校对`);
        } catch (e) { toast(e.message, 5000); }
      };
    } catch (e) {
      if (info) info.textContent = e.message;
      fieldSel.disabled = false;
      state.aiField = null;
    } finally { btn.disabled = false; }
  };
}



function openSemanticDialog() {
  const root = $('#modalRoot');
  const p = state.data.project;
  root.innerHTML = `<div class="modal-mask"><div class="modal" style="width:min(860px,96vw)">
    <div class="modal-head"><h3>语义断句预览 / 撤销</h3>
      <p>只对保存了「语义断句前原稿」的项目有效；应用前可先看 diff。</p></div>
    <div class="modal-body">
      <div class="hint" id="semInfo">检查原稿…</div>
      <div id="semList" style="max-height:52vh;overflow:auto;display:grid;gap:6px"></div>
    </div>
    <div class="modal-foot">
      <button class="btn" id="semClose">关闭</button>
      <div class="grow"></div>
      <button class="btn" id="semRestore" disabled>撤销到原断句</button>
      <button class="btn" id="semPreview" disabled>预览新断句</button>
      <button class="btn primary" id="semApply" disabled>应用预览</button>
    </div></div></div>`;
  $('#semClose').onclick = () => { root.innerHTML = ''; };
  const setInfo = (t) => { const e = $('#semInfo'); if (e) e.textContent = t; };
  const render = (data) => {
    const box = $('#semList');
    if (!box) return;
    if (!data || !data.proposed) return;
    const oldv = data.original || [], newv = data.proposed || [];
    const n = Math.max(oldv.length, newv.length);
    box.innerHTML = Array.from({ length: Math.min(n, 80) }, (_, i) => {
      const a = oldv[i] || {}, b = newv[i] || {};
      return `<div class="ai-change" style="cursor:default">
        <div style="min-width:0;width:50%;padding-right:8px">
          <div class="ai-old">原：${esc(a.source || '')}</div>
          <div class="hint" style="font-size:11px">${a.start_ms ?? ''} → ${a.end_ms ?? ''}</div>
        </div>
        <div style="min-width:0;width:50%">
          <div class="ai-new">新：${esc(b.source || '')}</div>
          <div class="hint" style="font-size:11px">${b.start_ms ?? ''} → ${b.end_ms ?? ''}</div>
        </div>
      </div>`;
    }).join('') + (n > 80 ? `<div class="hint">只显示前 80 条，共 ${n} 条</div>` : '');
  };
  (async () => {
    try {
      const st = await api(`/api/projects/${p.id}/semantic`);
      if (!st.has_backup) {
        setInfo('这个项目没有保存语义断句前的原稿。重新生成一次后，再来这里预览/撤销。');
        return;
      }
      setInfo(`原稿 ${st.original_count} 条 · 当前 ${st.current_count} 条`);
      $('#semPreview').disabled = false;
      $('#semRestore').disabled = false;
      $('#semPreview').onclick = async () => {
        setInfo('重新跑语义断句…');
        try {
          const r = await api(`/api/projects/${p.id}/semantic`, {
            method: 'POST', body: JSON.stringify({ action: 'preview' }),
          });
          state.semPreview = r;
          setInfo(`原稿 ${r.original_count} 条 → 预览 ${r.proposed_count} 条`);
          render(r);
          $('#semApply').disabled = false;
        } catch (e) { setInfo(e.message); }
      };
      $('#semApply').onclick = async () => {
        try {
          const r = await api(`/api/projects/${p.id}/semantic`, {
            method: 'POST', body: JSON.stringify({ action: 'apply' }),
          });
          root.innerHTML = '';
          await reload();
          toast(`已应用语义断句：${r.count || 0} 条`);
        } catch (e) { toast(e.message, 5000); }
      };
      $('#semRestore').onclick = async () => {
        if (!confirm('恢复语义断句前的原稿？当前译文/校对会被替换。')) return;
        try {
          const r = await api(`/api/projects/${p.id}/semantic`, {
            method: 'POST', body: JSON.stringify({ action: 'restore' }),
          });
          root.innerHTML = '';
          await reload();
          toast(`已恢复原断句：${r.count || 0} 条`);
        } catch (e) { toast(e.message, 5000); }
      };
    } catch (e) { setInfo(e.message); }
  })();
}

function openImportSrtDialog() {
  const p = state.data.project;
  const hasSegs = !!(state.data.segments || []).length;
  const root = $('#modalRoot');
  root.innerHTML = `
    <div class="modal-mask">
      <div class="modal" style="width:min(520px,94vw)">
        <div class="modal-head"><h3>导入字幕</h3>
          <p>支持 .srt / .ass；导入后直接进审核页，可继续翻译、校对、生成视频。</p></div>
        <div class="modal-body">
          <div class="field"><label>字幕文件</label>
            <input class="input" id="srtFile" type="file" accept=".srt,.ass,.ssa"></div>
          <div class="row2">
            <div class="field"><label>导入方式</label>
              <select class="input" id="srtMode">
                <option value="merge" ${hasSegs ? 'selected' : ''}>合并到现有字幕</option>
                <option value="replace" ${hasSegs ? '' : 'selected'}>替换现有字幕</option>
              </select></div>
            <div class="field"><label>导入后</label>
              <select class="input" id="srtTranslate">
                <option value="">只导入（不翻译）</option>
                <option value="1">导入并翻译</option>
              </select></div>
          </div>
          <div class="field hidden" id="srtDstField"><label>翻译成</label>
            <select class="input" id="srtDst">${DST_LANGS.map(([v,l]) => `<option value="${v}" ${v === (p.dst_lang || 'zh') ? 'selected' : ''}>${l}</option>`).join('')}</select>
            <div class="hint">合并模式不支持自动翻译；需要翻译请把导入方式改成“替换”。</div>
          </div>
          <div class="progress hidden" id="srtProgress"><div class="bar"><i id="srtBar" style="width:0%"></i></div><div class="hint" id="srtInfo"></div></div>
        </div>
        <div class="modal-foot">
          <button class="btn" id="srtCancel">取消</button>
          <button class="btn primary" id="srtApply">导入</button>
        </div>
      </div>
    </div>`;
  let cancelled = false;
  let currentXhr = null;
  const sync = () => {
    const tr = $('#srtTranslate').value === '1';
    $('#srtDstField').classList.toggle('hidden', !tr);
  };
  $('#srtTranslate').onchange = sync;
  $('#srtMode').onchange = sync;
  sync();
  $('#srtCancel').onclick = () => {
    cancelled = true;
    try { if (currentXhr) currentXhr.abort(); } catch (e) { /* 忽略 */ }
    root.innerHTML = '';
  };
  $('#srtApply').onclick = async () => {
    const file = ($('#srtFile').files || [])[0];
    if (!file) return toast('先选择一个字幕文件');
    const mode = $('#srtMode').value;
    const tr = $('#srtTranslate').value === '1';
    if (tr && mode === 'merge') return toast('合并模式不支持自动翻译，请把导入方式改成「替换」');
    if (mode === 'replace' && hasSegs) {
      const n = (state.data.segments || []).length;
      if (!confirm(`替换会清空当前 ${n} 条字幕（人工译文、通过状态、单条样式都会丢）。\n旧字幕会自动备份到项目目录。继续？`)) return;
    }
    const btn = $('#srtApply');
    btn.disabled = true;
    $('#srtProgress').classList.remove('hidden');
    const info = $('#srtInfo');
    try {
      info.textContent = '上传中…';
      const path = await new Promise((resolve, reject) => {
        const xhr = new XMLHttpRequest();
        currentXhr = xhr;
        xhr.open('POST', '/api/upload?name=' + encodeURIComponent(file.name));
        const tok = authToken();
        if (tok) xhr.setRequestHeader('X-Auth-Token', tok);
        xhr.upload.onprogress = (e) => {
          if (cancelled) return;
          const pct = e.lengthComputable ? Math.round(e.loaded / e.total * 100) : 0;
          if ($('#srtBar')) $('#srtBar').style.width = pct + '%';
          if (info && info.isConnected) info.textContent = `上传中 ${pct}%`;
        };
        xhr.onload = () => {
          try {
            const r = JSON.parse(xhr.responseText);
            if (r.ok && r.path) resolve(r.path);
            else reject(new Error(r.error || '上传失败'));
          } catch (e) { reject(new Error('上传失败')); }
        };
        xhr.onerror = () => reject(new Error('上传失败'));
        xhr.onabort = () => reject(new Error('已取消'));
        xhr.send(file);
      }).finally(() => { currentXhr = null; });
      if (cancelled) return;
      info.textContent = '解析并导入…';
      const r = await api(`/api/projects/${p.id}/import-subtitle`, {
        method: 'POST',
        body: JSON.stringify({
          path, mode, translate: tr,
          dst_lang: tr ? $('#srtDst').value : '',
          src_lang: p.src_lang || 'auto',
        }),
      });
      if (cancelled) return;
      root.innerHTML = '';
      toast(`已导入 ${r.count || 0} 条字幕` + (r.backup ? '（旧字幕已备份）' : ''), 5000);
      if (tr) {
        await loadProjects();
        await openProject(p.id);
      } else {
        await reload();
      }
    } catch (e) {
      if (!cancelled) {
        if (info && info.isConnected) info.textContent = e.message;
        toast(e.message, 5000);
      }
    } finally { btn.disabled = false; }
  };
}

function renderRows() {
  const rows = $('#rows');
  if (!rows) return;
  const segs = visibleSegs();
  if (!segs.length) {
    rows.innerHTML = '<div class="empty" style="padding:50px 10px">没有符合条件的字幕</div>';
    updatePolishCount();
    return;
  }
  rows.innerHTML = '';
  const isTrans = ((state.data.project.options || {}).mode === 'transcribe');
  segs.forEach((s, i) => {
    const el = document.createElement('div');
    const flags = (s.flags || '').split(',').filter(Boolean);
    el.className = 'row' + (i === state.active ? ' active' : '') +
      flags.map(f => ' flag-' + f).join('');
    el.dataset.id = s.id;
    el.innerHTML = `
      <div class="tc" title="点击修改时间">${fmtMs(s.start_ms)}<br>${fmtMs(s.end_ms)}</div>
      <div>
        ${isTrans ? '' : `<div class="t-src" contenteditable="plaintext-only" spellcheck="false"
             title="点击可以修正识别原文">${esc(s.source)}</div>`}
        <div class="t-main" contenteditable="plaintext-only" spellcheck="false"
             data-id="${s.id}">${esc(s.final || '')}</div>
        ${state.diff && s.mt && s.mt !== s.final ? `
          <div class="t-mt" title="机翻原文；红字是被你改掉的部分">
            机翻：${diffHtml(s.mt, s.final).oldHtml}
            <button class="btn sm ghost t-restore">恢复机翻</button>
          </div>` : ''}
      </div>
      <div class="row-side">
        ${s.track ? `<span class="chip">${esc(s.track)} 轨</span>` : ''}
        ${(s.style && Object.keys(s.style).length) ? '<span class="chip style">样式</span>' : ''}
        ${s.status === 'approved' ? '<span class="chip ok">已通过</span>' :
          s.status === 'edited' ? '<span class="chip">已修改</span>' :
          flags.length ? `<span class="chip warn">${flagText(flags)}</span>` :
          '<span class="chip">机翻</span>'}
      </div>`;
    el.querySelector('.tc').onclick = (e) => { e.stopPropagation(); openCueEditor(s); };
    el.onclick = (e) => {
      if (e.target.classList.contains('t-main')) return;
      state.active = i;
      seekTo(s);
      highlight();
    };
    const edit = el.querySelector('.t-main');
    edit.addEventListener('focus', () => { state.editing = true; state.active = i; });
    const srcEl = el.querySelector('.t-src');
    if (srcEl) {
      srcEl.addEventListener('focus', () => { state.editing = true; state.active = i; });
      srcEl.addEventListener('blur', async () => {
        state.editing = false;
        const t = srcEl.innerText.trim();
        if (t === (s.source || '')) return;
        pushHistory();
        s.source = t;
        try {
          const r = await api(`/api/projects/${state.data.project.id}/segments`, {
            method: 'POST', body: JSON.stringify({ updates: [{ id: s.id, source: t }] }),
          });
          applySegmentUpdate(r, s, el);
        } catch (e) { toast(e.message); }
      });
      srcEl.addEventListener('keydown', (e) => {
        if (e.key === 'Enter' && !e.ctrlKey) { e.preventDefault(); srcEl.blur(); }
      });
    }
    edit.addEventListener('blur', async () => {
      state.editing = false;
      const text = edit.innerText.trim();
      if (text === (s.final || '')) return;
      pushHistory();
      s.final = text;
      try {
        const r = await api(`/api/projects/${state.data.project.id}/segments`, {
          method: 'POST',
          body: JSON.stringify({ updates: [{ id: s.id, final: text, status: 'edited' }] }),
        });
        // 服务端会重算「过长 / 语速」标记，这里同步到这一行
        applySegmentUpdate(r, s, el);
      } catch (e) {
        toast(e.message, 4000);
      }
    });
    edit.addEventListener('keydown', (e) => {
      if (e.key === 'Enter' && !e.ctrlKey) { e.preventDefault(); edit.blur(); }
    });
    const restoreBtn = el.querySelector('.t-restore');
    if (restoreBtn) {
      restoreBtn.onclick = async (e) => {
        e.stopPropagation();
        pushHistory();
        try {
          await api(`/api/projects/${state.data.project.id}/segments`, {
            method: 'POST',
            body: JSON.stringify({ updates: [{ id: s.id, final: s.mt || '', status: 'edited' }] }),
          });
          s.final = s.mt || '';
          renderRows();
          toast('已恢复机翻');
        } catch (err) { toast(err.message, 4000); }
      };
    }
    rows.appendChild(el);
  });
  highlight();
  updatePolishCount();
}

function flagText(flags) {
  if (flags.includes('unt')) return '未翻译';
  if (flags.includes('low')) return '识别不确定';
  if (flags.includes('cps')) return '语速过快';
  if (flags.includes('long')) return '过长';
  return '需检查';
}

function highlight() {
  $$('#rows .row').forEach((r, i) => r.classList.toggle('active', i === state.active));
  const active = $('#rows .row.active');
  if (active) active.scrollIntoView({ block: 'nearest' });
  const seg = visibleSegs()[state.active];
  $$('#tlInner .tl-clip').forEach((c) => {
    c.classList.toggle('selected', !!seg && c.dataset.id === String(seg.id));
  });
}

function refreshStats() {
  const segs = state.data?.segments || [];
  const approved = segs.filter(s => s.status === 'approved').length;
  const flagged = segs.filter(isFlagged).length;
  const tabs = $('#tabs');
  if (!tabs) return;
  tabs.children[0].innerHTML = `全部 <span class="muted">${segs.length}</span>`;
  tabs.children[1].innerHTML = `需复核 <span class="muted">${flagged}</span>`;
  tabs.children[2].innerHTML = `未审 <span class="muted">${segs.length - approved}</span>`;
}

/* 单条保存后：把服务端重算的 flags 同步到这一行，不整表重绘 */
function applySegmentUpdate(resp, s, el) {
  if (resp && resp.segments) {
    const fresh = resp.segments.find(x => x.id === s.id);
    if (fresh) Object.assign(s, fresh);
  }
  refreshStats();
  if (!el) return;
  const flags = (s.flags || '').split(',').filter(Boolean);
  el.classList.remove('flag-cps', 'flag-long', 'flag-unt');
  flags.forEach(f => el.classList.add('flag-' + f));
  const side = el.querySelector('.row-side');
  if (side) {
    side.innerHTML = s.status === 'approved' ? '<span class="chip ok">已通过</span>'
      : flags.length ? `<span class="chip warn">${flagText(flags)}</span>`
      : s.status === 'edited' ? '<span class="chip">已修改</span>'
      : '<span class="chip">机翻</span>';
  }
}

function seekTo(s) {
  const v = $('#video');
  if (!v) return;
  v.currentTime = (s.start_ms || 0) / 1000 + 0.01;
  drawOverlay(s);
}

/* 播放时让表格跟着当前字幕走（只改高亮，不动播放位置） */
function timelineDuration(p) {
  const segs = state.data?.segments || [];
  const end = segs.reduce((m, s) => Math.max(m, (Number(s.end_ms) || 0) / 1000), 0);
  return Math.max(0.5, Number(p && p.duration) || end || 0.5);
}

function timelineZoom() {
  return Math.max(0.5, Math.min(400, Number(state.tlZoom) || 24));
}

function updateTimelinePlayhead(t) {
  const head = $('#tlPlayhead');
  if (!head) return;
  const zoom = timelineZoom();
  const left = Math.max(0, Number(t || 0) * zoom);
  head.style.left = `${left}px`;
  const sc = $('#tlScroll');
  if (sc && state.follow && !($('#video') && $('#video').paused)) {
    if (left < sc.scrollLeft + 20 || left > sc.scrollLeft + sc.clientWidth - 50) {
      sc.scrollLeft = Math.max(0, left - sc.clientWidth * 0.45);
    }
  }
}

function renderTimeline() {
  const p = state.data?.project;
  const inner = $('#tlInner');
  if (!p || !inner) return;
  const segs = state.data.segments || [];
  const dur = timelineDuration(p);
  const zoom = timelineZoom();
  const sc = $('#tlScroll');
  const width = Math.max((sc ? sc.clientWidth - 2 : 600), dur * zoom + 24);
  inner.style.width = `${Math.round(width)}px`;
  const zl = $('#tlZoomVal');
  if (zl) zl.textContent = `${zoom.toFixed(0)} px/s`;

  const steps = [0.5, 1, 2, 5, 10, 15, 30, 60, 120, 300, 600];
  const step = steps.find(x => x * zoom >= 62) || 600;
  let ruler = '';
  for (let t = 0; t <= dur + 0.001; t += step) {
    ruler += `<div class="tl-tick" style="left:${t * zoom}px"><span>${fmtMs(t * 1000)}</span></div>`;
  }
  const activeId = (visibleSegs()[state.active] || {}).id;
  const usedTracks = Array.from(new Set(segs.map(s => String(s.track || '').trim())))
    .filter(Boolean);
  const layoutTracks = Array.isArray((p.layout || {}).tracks)
    ? (p.layout.tracks || []).map(x => String(x || '').trim()).filter(Boolean) : [];
  const tracks = Array.from(new Set([...layoutTracks, ...usedTracks])).sort().slice(0, 8);
  const trackList = tracks.length ? tracks : [''];
  const laneOf = Object.fromEntries(trackList.map((t, i) => [t, i]));
  const laneH = 76;
  const trackH = Math.max(180, trackList.length * laneH + 16);
  const innerH = 22 + 8 + trackH;
  inner.style.height = `${innerH}px`;
  const clips = segs.map((s, i) => {
    const start = Math.max(0, Number(s.start_ms) || 0);
    const end = Math.max(start + 100, Number(s.end_ms) || start + 100);
    const left = (start / 1000) * zoom;
    const w = Math.max(3, ((end - start) / 1000) * zoom);
    const lane = laneOf[String(s.track || '').trim()] || 0;
    const top = lane * laneH + 12;
    const cls = [
      'tl-clip',
      s.id === activeId ? 'selected' : '',
      s.status === 'approved' ? 'approved' : '',
      isFlagged(s) ? 'flagged' : '',
    ].filter(Boolean).join(' ');
    const text = String(s.final || s.source || '（空字幕）');
    const short = text.length > 60 ? text.slice(0, 60) + '…' : text;
    return `<div class="${cls}" data-id="${s.id}" data-idx="${i}" style="left:${left}px;top:${top}px;width:${w}px" title="${esc(text)}">
      <div class="tl-handle l" data-edge="l"></div>
      <div class="tl-label">${esc(short)}</div>
      <div class="tl-handle r" data-edge="r"></div>
    </div>`;
  }).join('');
  const laneLabels = trackList.length > 1
    ? trackList.map((t, i) => `<div class="tl-lane-label" style="top:${i * laneH + 12}px">${esc(t || '主轨')}</div>`).join('')
    : '';
  inner.innerHTML = `<div class="tl-ruler">${ruler}</div><div class="tl-track" style="height:${trackH}px">${laneLabels}${clips}</div>
    <div class="tl-playhead" id="tlPlayhead"></div>`;
  updateTimelinePlayhead($('#video') ? $('#video').currentTime : 0);
  bindTimeline(p, segs, zoom, dur);
}

function bindTimeline(p, segs, zoom, dur) {
  const inner = $('#tlInner');
  if (!inner) return;
  const busy = isBusyStatus(p.status);
  inner.onclick = (e) => {
    if (e.target.closest('.tl-clip')) return;
    const rect = inner.getBoundingClientRect();
    const t = Math.max(0, Math.min(dur, (e.clientX - rect.left) / zoom));
    const v = $('#video');
    if (v) {
      v.currentTime = t;
      updateTimelinePlayhead(t);
    }
  };
  const bind = (clip, i) => {
    const s = segs[i];
    let dragged = false;
    const startDrag = (e, edge) => {
      if (busy) return toast('视频正在处理中，完成后才能调整时间轴');
      e.preventDefault();
      e.stopPropagation();
      const video = $('#video');
      if (video && !video.paused) video.pause();
      const before = snapSegs();
      const x0 = e.clientX;
      const os = Number(s.start_ms) || 0;
      const oe = Number(s.end_ms) || (os + 500);
      let moved = false;
      let ns = os, ne = oe;
      const apply = (ev) => {
        let d = ((ev.clientX - x0) / zoom) * 1000;
        d = Math.round(d / 100) * 100;
        if (edge === 'l') {
          ns = Math.max(0, Math.min(oe - 300, os + d));
          ne = oe;
        } else if (edge === 'r') {
          ns = os;
          ne = Math.max(os + 300, Math.min(dur * 1000, oe + d));
        } else {
          const len = oe - os;
          ns = Math.max(0, Math.min(dur * 1000 - len, os + d));
          ne = ns + len;
        }
        s.start_ms = Math.round(ns);
        s.end_ms = Math.round(ne);
        clip.style.left = `${(s.start_ms / 1000) * zoom}px`;
        clip.style.width = `${Math.max(3, ((s.end_ms - s.start_ms) / 1000) * zoom)}px`;
        const tl = clip.querySelector('.tl-time');
        if (tl) tl.textContent = `${fmtMs(s.start_ms)}–${fmtMs(s.end_ms)}`;
        moved = true;
      };
      const up = async () => {
        window.removeEventListener('pointermove', apply);
        window.removeEventListener('pointerup', up);
        window.removeEventListener('pointercancel', up);
        clip.classList.remove('dragging');
        if (!moved) return;
        dragged = true;
        pushHistory(before);
        try {
          await api(`/api/projects/${p.id}/segments`, {
            method: 'POST',
            body: JSON.stringify({ updates: [{ id: s.id, start_ms: s.start_ms, end_ms: s.end_ms }] }),
          });
          await reload();
        } catch (err) {
          toast('保存时间轴失败：' + err.message, 4000);
        }
      };
      clip.classList.add('dragging');
      window.addEventListener('pointermove', apply);
      window.addEventListener('pointerup', up);
      window.addEventListener('pointercancel', up);
    };
    clip.onpointerdown = (e) => {
      if (e.button !== undefined && e.button !== 0) return;
      const h = e.target.closest('.tl-handle');
      startDrag(e, h ? h.dataset.edge : '');
    };
    clip.onclick = (e) => {
      e.stopPropagation();
      if (dragged) { dragged = false; return; }
      const vis = visibleSegs();
      let vi = vis.findIndex(x => x.id === s.id);
      if (vi < 0) {
        state.filter = 'all';
        state.query = '';
        if ($('#searchBox')) $('#searchBox').value = '';
        $$('#tabs .tab').forEach(t => t.classList.toggle('active', t.dataset.f === 'all'));
        renderRows();
        refreshStats();
        vi = visibleSegs().findIndex(x => x.id === s.id);
      }
      state.active = vi;
      highlight();
      seekTo(s);
      openCueEditor(s);
    };
  };
  inner.querySelectorAll('.tl-clip').forEach((clip) => bind(clip, Number(clip.dataset.idx)));
  $('#tlIn').onclick = () => zoomTimeline(1.35);
  $('#tlOut').onclick = () => zoomTimeline(1 / 1.35);
  $('#tlFit').onclick = () => {
    const sc = $('#tlScroll');
    if (!sc) return;
    state.tlZoom = Math.max(0.5, Math.min(400, (sc.clientWidth - 24) / dur));
    renderTimeline();
  };
  $('#tlAddTrack').onclick = async () => {
    const existing = new Set([
      ...(Array.isArray((p.layout || {}).tracks) ? p.layout.tracks : []),
      ...segs.map(s => String(s.track || '').trim()).filter(Boolean),
    ]);
    if (existing.size >= 8) return toast('最多 8 条轨道（A-H）；先整理已有轨道');
    const next = 'ABCDEFGH'.split('').find(c => !existing.has(c)) || `T${existing.size + 1}`;
    const tracks = Array.from(existing).concat(next).sort();
    try {
      await api(`/api/projects/${p.id}/layout`, {
        method: 'POST', body: JSON.stringify({ tracks }),
      });
      p.layout = { ...(p.layout || {}), tracks };
      renderTimeline();
      toast(`已新增 ${next} 轨；在单条字幕编辑里把字幕切到这条轨`);
    } catch (err) {
      toast('新增轨道失败：' + err.message, 4000);
    }
  };
  $('#tlAutoLane').onclick = async () => {
    if (segs.some(s => String(s.track || '').trim())) {
      return toast('已经有字幕分了轨道；需要重排请先在单条编辑里清空轨道');
    }
    const updates = [];
    const laneEnd = [];
    const sorted = [...segs].sort((a, b) => (a.start_ms || 0) - (b.start_ms || 0));
    for (const s of sorted) {
      if (String(s.track || '').trim()) continue;
      const st = Number(s.start_ms) || 0;
      const en = Number(s.end_ms) || st + 300;
      let lane = laneEnd.findIndex(end => end <= st);
      if (lane < 0) {
        lane = laneEnd.length;
        laneEnd.push(en);
      } else {
        laneEnd[lane] = en;
      }
      s.track = lane < 26 ? String.fromCharCode(65 + lane) : `T${lane + 1}`;
      updates.push({ id: s.id, track: s.track });
    }
    if (!updates.length) return toast('没有需要自动分轨的字幕');
    try {
      await api(`/api/projects/${p.id}/segments`, {
        method: 'POST', body: JSON.stringify({ updates }),
      });
      await reload();
      toast(`已把 ${updates.length} 条重叠字幕分到不同轨道`);
    } catch (err) {
      toast('自动分轨失败：' + err.message, 4000);
    }
  };
  $('#tlSpeakerLane').onclick = async () => {
    const speakers = [...new Set(segs.map(s => String(s.speaker || '').trim()).filter(Boolean))];
    if (!speakers.length) return toast('没有说话人信息；先在设置里开启说话人识别并重新生成');
    if (speakers.length > 8) return toast(`检测到 ${speakers.length} 个说话人，超过 8 条轨道上限；先合并说话人`);
    if (segs.some(s => String(s.track || '').trim()) &&
        !confirm('已有字幕分了轨道，按说话人重排会覆盖现有轨道，继续吗？')) return;
    const sortKey = (v) => /^\d+$/.test(v) ? Number(v) : 999;
    speakers.sort((a, b) => sortKey(a) - sortKey(b));
    const labelOf = (v) => /^\d+$/.test(v) ? `说话人${Number(v) + 1}` : (v || '说话人');
    const used = new Set();
    const trackOf = {};
    for (const sp of speakers) {
      let label = labelOf(sp).slice(0, 24) || '说话人';
      let n = 2;
      while (used.has(label)) label = `${labelOf(sp).slice(0, 20)} ${n++}`;
      used.add(label);
      trackOf[sp] = label;
    }
    const updates = segs.filter(s => String(s.speaker || '').trim())
      .map(s => ({ id: s.id, track: trackOf[String(s.speaker || '').trim()] }));
    if (!updates.length) return toast('没有说话人对应的字幕');
    try {
      await api(`/api/projects/${p.id}/segments`, {
        method: 'POST', body: JSON.stringify({ updates }),
      });
      await reload();
      toast(`已按 ${speakers.length} 个说话人分轨`);
    } catch (err) {
      toast('按说话人分轨失败：' + err.message, 4000);
    }
  };
  const zl = $('#tlZoomVal');
  if (zl) zl.textContent = `${zoom.toFixed(0)} px/s`;
}

function zoomTimeline(factor) {
  const sc = $('#tlScroll');
  const centerT = sc ? (sc.scrollLeft + sc.clientWidth / 2) / timelineZoom() : 0;
  state.tlZoom = Math.max(0.5, Math.min(400, timelineZoom() * factor));
  renderTimeline();
  if (sc) sc.scrollLeft = Math.max(0, centerT * timelineZoom() - sc.clientWidth / 2);
}

function followPlayhead(t) {
  const segs = visibleSegs();
  if (!segs.length) return;
  const cur = cueAt(t);
  if (!cur) return;
  const i = segs.findIndex(x => x.id === cur.id);
  if (i < 0 || i === state.active) return;
  state.active = i;
  highlight();
}

/* 按播放时间找当前字幕（二分查找） */
function cueAt(t) {
  const segs = state.data?.segments || [];
  if (!segs.length) return null;
  const ms = t * 1000;
  let lo = 0, hi = segs.length - 1, idx = -1;
  while (lo <= hi) {
    const mid = (lo + hi) >> 1;
    if (segs[mid].start_ms <= ms) { idx = mid; lo = mid + 1; } else { hi = mid - 1; }
  }
  if (idx < 0) return null;
  const s = segs[idx];
  if (ms >= s.start_ms && ms < s.end_ms) return s;
  return null;
}

function drawOverlay(seg) {
  const ov = $('#overlay');
  if (!ov) return;
  const p = state.data.project;
  const h = p.height || 1080, w = p.width || 1920;
  const cfg = subtitleCfgFor(p);
  const bandTop = p.band_top;
  // 和后端 build_ass 同一套规则：双语/内嵌字幕时中文会被抬高一行
  const marginV = cnMarginPx(p, cfg, h, w);

  const v = $('#video');
  const cur = seg || (v ? cueAt(v.currentTime) : null);

  // 播放时 timeupdate 约 4 次/秒：当前字幕和样式没变就别重建 DOM
  const wrapEl = $('#vwrap');
  const key = [
    cur ? cur.id : '', cur ? cur.final : '', cur ? cur.source : '',
    cur && cur.style ? JSON.stringify(cur.style) : '',
    state.overlay ? 1 : 0, bandTop, p.band_bottom,
    (p.layout || {}).band_left, (p.layout || {}).band_right,
    (p.layout || {}).cn_shift, (p.layout || {}).erase ? 1 : 0,
    JSON.stringify(cfg),
    wrapEl ? wrapEl.clientHeight : 0,
  ].join('|');
  if (state.overlayKey === key) return;
  state.overlayKey = key;

  let html = '';
  const eraseOn = !!((p.layout || {}).erase);
  // 原字幕区域只作为参考显示（开了擦除就换个颜色和文案）
  if (state.overlay && bandTop != null && p.band_bottom != null) {
    const lay = p.layout || {};
    const top = bandTop / h * 100;
    const height = Math.max(2, (p.band_bottom - bandTop) / h * 100);
    // 有横向范围就只框字幕那一段：擦除也只擦这一段
    const hasX = lay.band_left != null && lay.band_right != null;
    const left = hasX ? Math.max(0, lay.band_left / w * 100) : 0;
    const width = hasX ? Math.max(4, (lay.band_right - lay.band_left) / w * 100) : 100;
    html += `<div class="band${eraseOn ? ' erased' : ''}"
        style="top:${top}%;height:${height}%;left:${left}%;right:auto;width:${width}%">
        <span class="band-tag">${eraseOn ? '原字幕将被擦除' : '原字幕区域'}</span></div>`;
  }
  // 实时字幕：和成片同样的位置、字号（支持单条样式覆盖）
  const text = cur ? String(cur.final || '').trim() : '';
  if (text) {
    const wrap = $('#vwrap');
    const scale = (wrap && wrap.clientHeight ? wrap.clientHeight / h : 0) || 1;
    const st = (cur && cur.style) || {};
    let basePx = previewFontPx(cfg, h, w);
    if (st.size) basePx = Number(st.size);
    const px = Math.max(9, basePx * scale);
    let bottom = marginV;
    if (st.margin_v !== undefined && st.margin_v !== null && st.margin_v !== '') {
      bottom = Number(st.margin_v);
    }
    const colorRaw = st.color || cfg.color || '#ffffff';
    const color = /^#[0-9a-f]{6}$/i.test(colorRaw) ? colorRaw : '#ffffff';
    const boldOn = st.bold !== undefined ? !!st.bold : !!cfg.bold;
    const weight = boldOn ? '800' : '700';
    const isLatinOut = !['zh', 'zh-TW', 'ja', 'ko'].includes(String(p.dst_lang || 'zh'));
    const fam = st.font || (isLatinOut ? (cfg.latin_font || 'Arial') : (cfg.cn_font || 'Microsoft YaHei'));
    const outlineVal = st.outline !== undefined && st.outline !== null && st.outline !== ''
      ? st.outline : (cfg.outline ?? 0);
    const outline = Math.max(0, Number(outlineVal) * scale);
    const stroke = outline > 0 ? `-webkit-text-stroke:${outline}px #000;` : '';
    const hasPos = st.pos_x !== undefined && st.pos_x !== null && st.pos_x !== ''
      && st.pos_y !== undefined && st.pos_y !== null && st.pos_y !== '';
    const posStyle = hasPos
      ? `left:${Math.max(0, Math.min(100, Number(st.pos_x) / w * 100))}%;`
        + `top:${Math.max(0, Math.min(100, Number(st.pos_y) / h * 100))}%;`
        + 'bottom:auto;right:auto;transform:translate(-50%,-50%);'
      : `bottom:${bottom / h * 100}%;`;
    // 和成片一样折行：否则超长句子会在预览里糊住半个画面
    const maxCharsCfg = Number(cfg.max_chars || 18);
    const maxLinesCfg = Number(cfg.max_lines || 2);
    const sizeInt = Math.round(previewFontPx(cfg, h, w));
    let wrapW = maxCharsCfg;
    if (st.size) wrapW = maxCharsCfg * Math.max(0.4, Math.min(3, sizeInt / Number(st.size)));
    const shown = wrapPreview(text, wrapW, maxLinesCfg);
    html += `<div class="sub-preview" data-cue-id="${cur.id}" style="${posStyle}font-size:${px}px;`
      + `color:${color};font-weight:${weight};font-family:'${esc(fam)}',sans-serif;${stroke}">${esc(shown)}</div>`;

    // 双语：预览里也把原文画出来（成片里就是这条），否则「所见」和「所得」对不上
    const srcText = String(cur.source || '').trim();
    const perCueMargin = st.margin_v !== undefined && st.margin_v !== null && st.margin_v !== '';
    if (srcText && srcText !== text && !perCueMargin &&
        p.band_top == null && isBilingualProject(p)) {
      const size = Math.round(previewFontPx(cfg, h, w));
      const lineH = Math.trunc(size * 1.28);
      const gapPx = p.sub_mode === 'soft' ? Math.trunc(lineH * 1.3) : Math.trunc(lineH * 1.15);
      const origBottom = Math.max(6, bottom - gapPx);
      const srcScale = Math.max(0.5, Math.min(1.5, Number(cfg.src_scale ?? 0.86)));
      const origPx = Math.max(8, size * srcScale * scale);
      const srcColor = /^#[0-9a-f]{6}$/i.test(cfg.src_color || '') ? cfg.src_color : '#e6e6e6';
      const srcFont = cfg.src_font || cfg.latin_font || 'Arial';
      const srcOutline = Math.max(0, Number(cfg.src_outline ?? 0) * scale);
      const srcStroke = srcOutline > 0 ? `-webkit-text-stroke:${srcOutline}px #000;` : '';
      const origShown = wrapPreview(srcText, maxCharsCfg * 1.25, maxLinesCfg);
      html += `<div class="sub-preview orig" style="bottom:${origBottom / h * 100}%;font-size:${origPx}px;`
        + `color:${srcColor};font-family:'${esc(srcFont)}',sans-serif;${srcStroke}">`
        + `${esc(origShown)}</div>`;
    }
  }
  ov.innerHTML = html;
  bindCueDrag(p, cur, ov);
}

function bindCueDrag(p, cur, ov) {
  if (!cur || state.view !== 'review' || !ov) return;
  const el = ov.querySelector('.sub-preview[data-cue-id]');
  const wrap = $('#vwrap');
  if (!el || !wrap) return;
  el.onpointerdown = (e) => {
    if (e.button !== undefined && e.button !== 0) return;
    e.preventDefault();
    e.stopPropagation();
    const video = $('#video');
    if (video && !video.paused) video.pause();
    const rect = wrap.getBoundingClientRect();
    const w = Math.max(1, Number(p.width) || 1920);
    const h = Math.max(1, Number(p.height) || 1080);
    const er = el.getBoundingClientRect();
    let x = ((er.left + er.width / 2 - rect.left) / rect.width) * w;
    let y = ((er.top + er.height / 2 - rect.top) / rect.height) * h;
    let moved = false;
    const st = { ...(cur.style || {}) };
    const apply = (nx, ny) => {
      x = Math.max(0, Math.min(w, nx));
      y = Math.max(0, Math.min(h, ny));
      st.pos_x = Math.round(x);
      st.pos_y = Math.round(y);
      el.style.left = `${x / w * 100}%`;
      el.style.top = `${y / h * 100}%`;
      el.style.bottom = 'auto';
      el.style.right = 'auto';
      el.style.transform = 'translate(-50%,-50%)';
    };
    apply(x, y);
    el.classList.add('dragging');
    try { el.setPointerCapture(e.pointerId); } catch (e2) { /* ignore */ }
    const move = (ev) => {
      moved = true;
      apply(((ev.clientX - rect.left) / rect.width) * w,
            ((ev.clientY - rect.top) / rect.height) * h);
    };
    const up = async () => {
      el.removeEventListener('pointermove', move);
      el.classList.remove('dragging');
      if (!moved) return;
      const before = snapSegs();
      cur.style = { ...(cur.style || {}), pos_x: st.pos_x, pos_y: st.pos_y };
      if (state.view === 'review') pushHistory(before);
      try {
        await api(`/api/projects/${p.id}/segments/save`, {
          method: 'POST',
          body: JSON.stringify({
            id: cur.id, start_ms: cur.start_ms, end_ms: cur.end_ms,
            source: cur.source || '', final: cur.final || '', style: cur.style,
          }),
        });
        toast('字幕位置已保存');
        drawOverlay(cur);
      } catch (err) {
        toast('保存字幕位置失败：' + err.message, 4000);
      }
    };
    el.addEventListener('pointermove', move);
    el.addEventListener('pointerup', up, { once: true });
    el.addEventListener('pointercancel', up, { once: true });
  };
}

/* ---- 折行：与后端 segment.wrap_text 同一套规则，保证预览和成片一致 ---- */
const CJK_RE = /[\u2E80-\u9FFF\uF900-\uFAFF\uFF00-\uFFEF\u3000-\u303F]/;
const isCjkChar = (ch) => CJK_RE.test(ch);
const WRAP_PUNCT = '。！？!?…，,、；;：:';

function dispLen(text) {
  let n = 0;
  for (const ch of String(text || '')) {
    if (ch === '\n' || ch === '\r' || ch === '\t') continue;
    n += isCjkChar(ch) ? 1 : 0.55;
  }
  return n;
}

function widthUntil(text, limit) {
  let acc = 0;
  for (let i = 0; i < text.length; i += 1) {
    acc += isCjkChar(text[i]) ? 1 : 0.55;
    if (acc > limit) return i;
  }
  return text.length;
}

function splitEven(text, maxLines) {
  const target = dispLen(text) / Math.max(1, maxLines);
  const lines = [];
  let rest = text;
  while (rest && lines.length < maxLines - 1) {
    let pos = 1;
    let acc = 0;
    for (let i = 0; i < rest.length; i += 1) {
      acc += isCjkChar(rest[i]) ? 1 : 0.55;
      pos = i + 1;
      if (acc >= target) break;
    }
    if (pos > 1 && pos < rest.length && rest[pos - 1] !== ' ' && rest[pos] !== ' ') {
      const from = Math.max(1, pos - Math.max(3, Math.floor(rest.length / 8)));
      const sp = rest.lastIndexOf(' ', pos - 1);
      if (sp >= from) pos = sp;
    }
    const cut = rest.slice(0, pos).trim();
    rest = rest.slice(pos).trim();
    if (!cut) break;
    lines.push(cut);
  }
  if (rest) lines.push(rest);
  return lines;
}

function wrapPreview(text, maxWidth, maxLines) {
  const t = String(text || '').replace(/\s+/g, ' ').trim();
  if (!t) return '';
  if (dispLen(t) <= maxWidth || maxLines <= 1) return t;
  if (dispLen(t) > maxWidth * maxLines) return splitEven(t, maxLines).join('\n');
  const soft = maxWidth * 1.08;
  const lines = [];
  let rest = t;
  while (rest) {
    const left = maxLines - lines.length;
    if (dispLen(rest) <= maxWidth || left <= 1) {
      lines.push(rest.trim());
      break;
    }
    let best = -1;
    let bestScore = -1e9;
    let acc = 0;
    for (let i = 0; i < rest.length; i += 1) {
      acc += isCjkChar(rest[i]) ? 1 : 0.55;
      if (acc > soft || i + 1 >= rest.length) break;
      const tail = rest.slice(i + 1).trim();
      if (!tail || dispLen(tail) > soft * (left - 1)) continue;
      const ch = rest[i];
      let score = -Math.abs(acc / maxWidth - 0.92);
      if (WRAP_PUNCT.includes(ch)) score += 2;
      else if (ch === ' ') score += 1;
      if (score > bestScore) { bestScore = score; best = i + 1; }
    }
    if (best <= 0) {
      best = Math.max(1, widthUntil(rest, maxWidth));
      if (best >= rest.length) { lines.push(rest.trim()); break; }
    }
    const cut = rest.slice(0, best).trim();
    rest = rest.slice(best).trim();
    if (!cut) break;
    lines.push(cut);
  }
  return lines.join('\n');
}

/* 与后端 resolve_font_size 保持同一套规则 */
function previewFontPx(cfg, h, w) {  const base = Number(cfg.font_size || 52);
  const byH = base * h / 1080;
  if (cfg.auto_font === false) return byH;
  const maxChars = Number(cfg.max_chars || 18);
  const byW = (w * 0.88) / Math.max(4, maxChars);
  let s = Math.min(byH, byW);
  s = Math.max(s, h * 0.032, 15);
  s = Math.min(s, h * 0.085);
  return s;
}

/* 术语表：喂给语音识别热词 + 翻译术语对照 */
function openGlossary() {
  const d = state.data;
  if (!d) return;
  const p = d.project;
  const items = (d.glossary || []).map(g => ({ src: g.src || '', dst: g.dst || '' }));
  const root = $('#modalRoot');

  const rowHtml = (src, dst) => `
    <div class="flex glossary-row" style="gap:8px;margin-bottom:8px;align-items:center">
      <input class="input" data-src placeholder="原文 / 专有名词" value="${esc(src)}">
      <input class="input" data-dst placeholder="译文 / 固定译法" value="${esc(dst)}">
      <button class="btn sm danger" data-del type="button">删</button>
    </div>`;

  root.innerHTML = `
    <div class="modal-mask">
      <div class="modal" style="width:min(560px,94vw)">
        <div class="modal-head">
          <h3>术语表</h3>
          <p>人名、地名、专有名词的固定译法</p>
        </div>
        <div class="modal-body">
          <div class="gloss-tools">
            <button class="btn sm" id="glossImport">导入文件</button>
            <select class="input sm" id="glossMode" title="合并：同名原文更新译文；替换：清空现有再导入">
              <option value="merge">合并导入</option>
              <option value="replace">替换全部</option>
            </select>
            <input type="file" id="glossFile" class="hidden" accept=".csv,.tsv,.txt,text/csv,text/plain">
            <button class="btn sm" id="glossExport">导出 CSV</button>
            <span class="muted" style="font-size:11.5px">支持 CSV / 每行「原文=译文」</span>
          </div>
          <div id="glossRows">${items.length ? items.map(i => rowHtml(i.src, i.dst)).join('') : ''}</div>
          <button class="btn sm" id="glossAdd">＋ 加一行</button>
          <div class="hint" style="margin-top:8px">术语表会同时用于：语音识别的热词（点「重新生成」生效）和翻译的术语对照（点「重新翻译」生效）。</div>
        </div>
        <div class="modal-foot">
          <button class="btn" id="glossCancel">取消</button>
          <button class="btn primary" id="glossSave">保存</button>
        </div>
      </div>
    </div>`;

  const addRow = (src = '', dst = '') => {
    $('#glossRows').insertAdjacentHTML('beforeend', rowHtml(src, dst));
  };

  $('#glossAdd').onclick = () => addRow();
  $('#glossRows').addEventListener('click', (e) => {
    // data-del 是空值属性，dataset.del 拿到的是空字符串（falsy），
    // 以前写成 if (e.target.dataset.del) 就永远删不掉
    const btn = e.target.closest('[data-del]');
    if (!btn) return;
    const row = btn.closest('.glossary-row');
    if (row) row.remove();
  });
  $('#glossCancel').onclick = () => root.innerHTML = '';

  // 导入 / 导出（文件在浏览器端读成文本，服务端不用处理 multipart）
  const renderRows = (list) => {
    $('#glossRows').innerHTML = list.map(i => rowHtml(i.src || '', i.dst || '')).join('');
  };
  $('#glossImport').onclick = () => $('#glossFile').click();
  $('#glossFile').onchange = (e) => {
    const f = e.target.files && e.target.files[0];
    const input = e.target;
    if (!f) return;
    // 清空 value：否则同一个文件连续导入两次不会触发 change
    input.value = '';
    const reader = new FileReader();
    reader.onload = async () => {
      const mode = $('#glossMode').value;
      try {
        const r = await api(`/api/projects/${p.id}/glossary/import`, {
          method: 'POST',
          body: JSON.stringify({ text: String(reader.result || ''), mode, dry_run: true }),
        });
        renderRows(r.glossary || []);
        const extra = r.skipped ? `，${r.skipped} 行没看懂已跳过` : '';
        toast(`解析 ${r.parsed} 条${extra}；确认后点「保存」才会写入`, 5000);
      } catch (err) {
        toast(err.message, 5000);
      }
    };
    reader.readAsText(f, 'utf-8');
  };
  $('#glossExport').onclick = () => {
    window.location.href = mediaUrl(`/api/projects/${p.id}/glossary/export`);
  };

  $('#glossSave').onclick = async () => {
    const items = $$('#glossRows .glossary-row').map(r => ({
      src: r.querySelector('[data-src]').value.trim(),
      dst: r.querySelector('[data-dst]').value.trim(),
    })).filter(i => i.src);
    try {
      await api(`/api/projects/${p.id}/glossary`, { method: 'POST', body: JSON.stringify({ items }) });
      root.innerHTML = '';
      toast('术语表已保存');
      await reload();
    } catch (e) { toast(e.message, 4000); }
  };
}

function bindReview() {
  const p = state.data.project;
  if ($('#btnTimeline')) {
    $('#btnTimeline').onclick = () => {
      state.timelineOpen = !state.timelineOpen;
      $('#timelineCard').classList.toggle('hidden', !state.timelineOpen);
      document.querySelector('.review').classList.toggle('timeline-mode', state.timelineOpen);
      $('#btnTimeline').textContent = state.timelineOpen ? '关闭时间轴' : '时间轴';
      if (state.timelineOpen) renderTimeline();
    };
  }
  $$('#tabs .tab').forEach(t => t.onclick = () => {
    $$('#tabs .tab').forEach(x => x.classList.remove('active'));
    t.classList.add('active');
    state.filter = t.dataset.f;
    state.active = 0;
    renderRows();
  });

  $('#ovToggle').onchange = (e) => { state.overlay = e.target.checked; drawOverlay(); };
  $('#followToggle').onchange = (e) => { state.follow = e.target.checked; };

  const eraseToggle = $('#eraseToggle');
  // 擦除方式：快速 / 无痕 AI
  const eraseModeSel = $('#eraseModeSel');
  if (eraseModeSel) {
    eraseModeSel.value = ((p.layout || {}).erase_mode) || 'fast';
    eraseModeSel.onchange = async () => {
      const mode = eraseModeSel.value;
      try {
        await api(`/api/projects/${p.id}/layout`, {
          method: 'POST', body: JSON.stringify({ erase_mode: mode }),
        });
        const lay = state.data.project.layout || (state.data.project.layout = {});
        lay.erase_mode = mode;
        toast(mode === 'ai'
          ? '已切到无痕 AI：生成视频时逐帧修复（1080p 约 1.8 秒/帧，静止镜头会自动复用）'
          : '已切到快速擦除（周边插值，秒级）', 5000);
        checkLama();
      } catch (e) { toast(e.message, 4500); }
    };
  }

  // 无痕模型有没有下载
  const lamaHint = $('#lamaHint');
  const checkLama = async () => {
    if (state.view !== 'review' || !lamaHint || !eraseModeSel) return;
    const want = !!(eraseToggle && eraseToggle.checked) && eraseModeSel.value === 'ai';
    if (!want) { lamaHint.style.display = 'none'; return; }
    try {
      const st = await api('/api/inpaint');
      state.inpaint = st;
      const job = st.job || {};
      if (st.ready) { lamaHint.style.display = 'none'; return; }
      lamaHint.style.display = '';
      if (job.running) {
        $('#lamaProg').textContent = `下载中 ${Math.round((job.progress || 0) * 100)}% · ${job.message || ''}`;
        $('#btnLama').disabled = true;
        clearTimeout(state.lamaTimer);
        state.lamaTimer = setTimeout(checkLama, 1500);
      } else {
        $('#lamaProg').textContent = job.error ? `上次失败：${job.error}` : '';
        $('#btnLama').disabled = false;
      }
    } catch (e) { /* 忽略：只是提示 */ }
  };
  if ($('#btnLama')) {
    $('#btnLama').onclick = async () => {
      try {
        await api('/api/inpaint/download', { method: 'POST', body: '{}' });
        await checkLama();
      } catch (e) { toast(e.message, 4500); }
    };
  }

  if (eraseToggle) {
    eraseToggle.onchange = async () => {
      const want = eraseToggle.checked;
      try {
        await api(`/api/projects/${p.id}/layout`, {
          method: 'POST', body: JSON.stringify({ erase: want }),
        });
        const lay = state.data.project.layout || (state.data.project.layout = {});
        lay.erase = want;
        toast(want ? '已开启擦除：下次「生成视频」会先抹掉原字幕区域' : '已关闭擦除', 4500);
        if (eraseModeSel) eraseModeSel.style.display = want ? '' : 'none';
        drawOverlay();
        checkLama();
      } catch (e) {
        eraseToggle.checked = !want;
        toast(e.message, 4500);
      }
    };
  }
  clearTimeout(state.lamaTimer);
  state.lamaTimer = setTimeout(checkLama, 300);

  // 搜索 / 跳转
  const diffToggle = $('#diffToggle');
  if (diffToggle) diffToggle.onchange = (e) => { state.diff = e.target.checked; renderRows(); };
  if ($('#btnUndo')) $('#btnUndo').onclick = () => undoReview();
  if ($('#btnRedo')) $('#btnRedo').onclick = () => redoReview();
  updateHistoryButtons();
  if ($('#btnImportSrt')) $('#btnImportSrt').onclick = () => openImportSrtDialog();
  if ($('#btnSemantic')) $('#btnSemantic').onclick = () => openSemanticDialog();
  if ($('#btnAiReview')) $('#btnAiReview').onclick = () => openAIReviewDialog(false);
  if ($('#btnBatchFix')) $('#btnBatchFix').onclick = () => openAIReviewDialog(true);
  if ($('#btnReplace')) $('#btnReplace').onclick = () => {
    const menu = $('#polishMenu'); if (menu) menu.removeAttribute('open');
    openReplaceDialog();
  };

  const searchBox = $('#searchBox');
  if (searchBox) {
    searchBox.oninput = (e) => {
      state.query = e.target.value;
      // 每条字幕都是一个可编辑 DOM，逐键全表重建在长片上会卡
      clearTimeout(state.searchTimer);
      state.searchTimer = setTimeout(() => {
        state.active = 0;
        renderRows();
      }, 180);
    };
    searchBox.onkeydown = (e) => {
      if (e.key === 'Escape') {
        searchBox.value = '';
        state.query = '';
        clearTimeout(state.searchTimer);
        renderRows();
      }
    };
  }
  const jumpBox = $('#jumpBox');
  if (jumpBox) {
    jumpBox.onkeydown = (e) => {
      if (e.key !== 'Enter') return;
      const sec = parseTimeInput(e.target.value);
      if (sec == null) {
        return toast('格式：1:23:45（时:分:秒）/ 23:45 / 5025（秒）', 4000);
      }
      const v = $('#video');
      const dur = Number(state.data?.project?.duration || 0);
      if (v) {
        v.currentTime = dur > 0
          ? Math.min(sec, Math.max(0, dur - 0.1))
          : Math.max(0, sec);
      }
      e.preventDefault();
    };
  }

  const applyShift = (val, save = true) => {
    const pr = state.data.project;
    const lay = pr.layout || (pr.layout = {});
    lay.cn_shift = Math.max(-300, Math.min(600, val));
    if ($('#posVal')) $('#posVal').textContent = `${lay.cn_shift} px`;
    drawOverlay();
    if (!save) return;
    clearTimeout(applyShift._t);
    applyShift._t = setTimeout(async () => {
      try {
        await api(`/api/projects/${pr.id}/layout`, {
          method: 'POST', body: JSON.stringify({ cn_shift: lay.cn_shift }),
        });
      } catch (e) { /* 忽略 */ }
    }, 350);
  };
  const curShift = (state.data.project.layout && state.data.project.layout.cn_shift) || 0;
  $('#posRange').value = String(curShift);
  $('#posVal').textContent = `${curShift} px`;
  $('#posRange').oninput = (e) => applyShift(+e.target.value);
  $('#posReset').onclick = () => { $('#posRange').value = '0'; applyShift(0); };

  // 原字幕区域位置（只影响擦除范围/译文避让，不影响整片字幕位置）
  const curBand = Number(((state.data.project.layout || {}).band_shift) || 0);
  if ($('#bandVal')) $('#bandVal').textContent = `${curBand} px`;
  const applyBand = async (delta) => {
    const pr = state.data.project;
    const lay = pr.layout || (pr.layout = {});
    const cur = Number(lay.band_shift || 0);
    const h = Number(pr.height) || 720;
    const next = Math.max(-Math.round(h * 0.3), Math.min(Math.round(h * 0.3), cur + delta));
    lay.band_shift = next;
    if ($('#bandVal')) $('#bandVal').textContent = `${next} px`;
    try {
      const r = await api(`/api/projects/${pr.id}/layout`, {
        method: 'POST', body: JSON.stringify({ band_shift: next }),
      });
      // 后端返回的就是最新 layout，不用再拉整个项目（会带几百条字幕）
      if (r && r.layout) {
        lay.band_shift = r.layout.band_shift ?? next;
        pr.band_top = r.layout.band_top ?? pr.band_top;
        pr.band_bottom = r.layout.band_bottom ?? pr.band_bottom;
      }
      drawOverlay();
    } catch (e) { toast(e.message, 4000); }
  };
  const bandStep = () => Math.max(2, Math.round((Number(state.data.project.height) || 720) * 0.01));
  if ($('#bandUp')) $('#bandUp').onclick = () => applyBand(-bandStep());
  if ($('#bandDown')) $('#bandDown').onclick = () => applyBand(bandStep());
  if ($('#bandReset')) $('#bandReset').onclick = () => applyBand(-Number((state.data.project.layout || {}).band_shift || 0));

  if ($('#collBack')) {
    $('#collBack').onclick = (e) => {
      e.preventDefault();
      const cid = (state.data && state.data.collection || {}).id;
      if (cid) openCollection(cid);
    };
  }
  $('#btnApproveAll').onclick = async () => {
    // 只标记当前筛选/搜索出来的条目，避免在「异常」页签里误把全片通过
    const list = visibleSegs();
    const ids = list.map(s => s.id);
    if (!ids.length) return toast('当前列表里没有可标记的字幕');
    if (!confirm(`把当前列表里的 ${ids.length} 条标为「已通过」？\n（只影响当前筛选、搜索出来的条目）`)) return;
    pushHistory();
    const r = await api(`/api/projects/${p.id}/review`, {
      method: 'POST', body: JSON.stringify({ status: 'approved', ids }),
    });
    toast(`已通过 ${r.updated} 条` + (r.skipped ? `，跳过 ${r.skipped} 条空译文` : ''), 4000);
    await reload();
  };

  $('#btnAddCue').onclick = () => openCueEditor(null);

  $('#btnRegen').onclick = () => {
    const pr = state.data.project;
    const opt = pr.options || {};
    showNewDialog(pr.video_path, {
      projectId: pr.id,
      options: {
        src_lang: pr.src_lang || 'auto',
        dst_lang: pr.dst_lang || 'zh',
        use_embedded: opt.use_embedded || 'auto',
        erase: opt.erase, erase_mode: opt.erase_mode,
        bilingual: opt.bilingual !== false,
        translate: opt.translate || {},
        asr_prompt: opt.asr_prompt || '',
      },
    });
  };

  $('#btnPolishList').onclick = async () => {
    const menu = $('#polishMenu');
    if (menu) menu.removeAttribute('open');
    const segs = visibleSegs().filter(s => (s.final || '').trim() && s.status !== 'approved');
    const ids = segs.map(s => s.id);
    if (!ids.length) return toast('当前列表里没有需要润色的条目（已通过/空译文会跳过）');
    if (!confirm(`润色当前列表里的 ${ids.length} 条译文？（跳过「已通过」和空译文）`)) return;
    pushHistory();
    const btn = $('#btnPolishList');
    btn.disabled = true;
    try {
      const r = await api(`/api/projects/${p.id}/polish`, { method: 'POST', body: JSON.stringify({ ids }) });
      if (r.background) {
        state.data.project.status = 'running';
        state.data.project.stage = '润色';
        state.data.project.progress = 0.03;
        setView('job'); jobView(); startJobPoll(p.id);
      } else {
        toast(`润色完成：更新 ${r.updated || 0} 条`);
        await reload();
      }
    } catch (e) { toast(e.message, 4000); }
    finally { if (btn.isConnected) btn.disabled = false; }
  };

  $('#btnPolish').onclick = async () => {
    const segs = visibleSegs();
    if (!segs.length) return toast('没有可润色的字幕');
    if (state.active < 0 || state.active >= segs.length) return toast('先选中一条字幕');
    const cur = segs[state.active];
    if (!cur) return;
    pushHistory();
    try {
      await api(`/api/projects/${p.id}/polish`, { method: 'POST', body: JSON.stringify({ id: cur.id }) });
      toast('已润色');
      await reload();
    } catch (e) { toast(e.message, 4000); }
  };

  $('#btnRetrans').onclick = async () => {
    const segs = visibleSegs();
    const ids = segs.map(s => s.id);
    if (!ids.length) return toast('没有可重译的字幕');
    pushHistory();
    const btn = $('#btnRetrans');
    btn.disabled = true;
    btn.textContent = '翻译中…';
    try {
      const r = await api(`/api/projects/${p.id}/retranslate`, {
        method: 'POST', body: JSON.stringify({ ids }),
      });
      if (r.background) {
        // 大批量走后台任务，切到进度页轮询
        state.data.project.status = 'running';
        state.data.project.stage = '翻译';
        state.data.project.progress = 0.03;
        setView('job');
        jobView();
        startJobPoll(p.id);
        return;
      }
      toast(r.message || (`更新了 ${r.updated} 条` + (r.skipped ? `，跳过 ${r.skipped} 条（原文没变/已通过）` : '')));
      await reload();
    } catch (e) {
      toast(e.message);
    } finally {
      if (btn.isConnected) { btn.disabled = false; btn.textContent = '重新翻译'; }
    }
  };

  $('#btnDeleteProj').onclick = async () => {
    if (!confirm(`删除项目「${p.name}」？\n\n会一起删掉：字幕表、预览版、已生成的成片。\n这个操作不能撤销。`)) return;
    try {
      await api(`/api/projects/${p.id}`, { method: 'DELETE' });
      state.data = null;
      await loadProjects();
      setView('home');
      homeView();
      toast('项目已删除');
    } catch (e) { toast(e.message, 4000); }
  };

  $$('#exportMenu [data-export]').forEach(btn => btn.onclick = async () => {
    const menu = $('#exportMenu');
    if (menu) menu.removeAttribute('open');
    const kind = btn.dataset.export;
    btn.disabled = true;
    try {
      const body = kind === 'xlsx'
        ? { fmt: 'xlsx' }
        : { fmt: 'srt', bilingual: kind === 'srt-bi' };
      const r = await api(`/api/projects/${p.id}/export`, {
        method: 'POST', body: JSON.stringify(body),
      });
      toast('已导出：' + r.path, 5000);
    } catch (e) {
      toast(e.message, 4000);
    } finally {
      btn.disabled = false;
    }
  });

  $('#btnGlossary').onclick = () => openGlossary();
  if ($('#btnProjectMembers')) $('#btnProjectMembers').onclick = () => openProjectMembers(p.id);

  $('#btnRender').onclick = async () => {
    if (!confirm('开始渲染带字幕的视频？渲染时间大约是视频时长的 1/5 ~ 1/2。')) return;
    const btn = $('#btnRender');
    btn.disabled = true;
    try {
      await api(`/api/projects/${p.id}/render`, { method: 'POST', body: '{}' });
      toast('已开始渲染');
      setView('job');
      jobView();
      startJobPoll(p.id);
    } catch (e) {
      toast(e.message || '开始渲染失败', 5000);
    } finally {
      if (btn.isConnected) btn.disabled = false;
    }
  };

  $('#btnMux').onclick = async () => {
    if (!confirm('软字幕封装：不重编码，把字幕轨直接封进视频（输出 mkv，秒级、无损），播放器里可开关字幕。')) return;
    try {
      const r = await api(`/api/projects/${p.id}/mux`, { method: 'POST', body: '{}' });
      toast('已封装：' + r.out_path);
      await reload();
    } catch (e) { toast(e.message, 4000); }
  };

  $('#btnDub').onclick = () => dubDialog(p);

  if ($('#btnRetryRender')) {
    $('#btnRetryRender').onclick = () => {
      // 渲染类错误重试渲染；翻译/识别类错误应该走「重新生成」
      const err = (state.data.project && state.data.project.error) || '';
      if (/渲染|ffmpeg/i.test(err)) $('#btnRender').click();
      else $('#btnRegen').click();
    };
    $('#btnDismissErr').onclick = async () => {
      try { await api(`/api/projects/${p.id}/clear-error`, { method: 'POST', body: '{}' }); } catch (e) {}
      await reload();
    };
  }

  $('#btnPreview').onclick = () => {
    api(`/api/projects/${p.id}/open-folder`, { method: 'POST', body: '{}' }).catch(() => {});
  };

  document.onkeydown = async (e) => {
    if (state.view !== 'review') return;
    // 在输入框/可编辑区里打字时，快捷键全部让路（空格、回车、J/K 都不能抢）
    const el = e.target;
    const typing = !!(el && (el.isContentEditable ||
      /^(INPUT|TEXTAREA|SELECT)$/.test(el.tagName || '') ||
      (el.closest && el.closest('button,summary,a,[role="button"]'))));
    if (typing || state.editing) return;
    // 弹窗（字幕编辑、术语表）开着的时候也别抢键
    const mr = $('#modalRoot');
    if (mr && mr.children.length) return;
    if ((e.ctrlKey || e.metaKey) && (e.key === 'z' || e.key === 'Z')) {
      e.preventDefault();
      if (e.shiftKey) redoReview(); else undoReview();
      return;
    }
    if ((e.ctrlKey || e.metaKey) && (e.key === 'y' || e.key === 'Y')) {
      e.preventDefault();
      redoReview();
      return;
    }
    if (e.ctrlKey && e.key !== 'Enter') return;
    const segs = visibleSegs();
    if (!segs.length) return;
    const v = $('#video');
    if (e.key === ' ') {
      e.preventDefault();
      v.paused ? v.play() : v.pause();
    } else if (e.key === 'j' || e.key === 'ArrowDown') {
      e.preventDefault();
      state.active = Math.min(segs.length - 1, state.active + 1);
      highlight(); seekTo(segs[state.active]);
    } else if (e.key === 'k' || e.key === 'ArrowUp') {
      e.preventDefault();
      state.active = Math.max(0, state.active - 1);
      highlight(); seekTo(segs[state.active]);
    } else if (e.key === 'Enter' && !e.ctrlKey) {
      e.preventDefault();
      const s = segs[state.active];
      if (!s) return;
      pushHistory();
      await api(`/api/projects/${p.id}/segments`, {
        method: 'POST',
        body: JSON.stringify({ updates: [{ id: s.id, status: 'approved' }] }),
      });
      s.status = 'approved';
      // 在「异常/未审」页签里通过一条，它会从当前列表消失：索引不能直接 +1，
      // 否则会跳过下一条；在「全部」页签里则要前进一条。
      const nextList = visibleSegs();
      if (nextList.length !== segs.length) {
        state.active = Math.max(0, Math.min(state.active, nextList.length - 1));
      } else {
        state.active = Math.max(0, Math.min(state.active + 1, nextList.length - 1));
      }
      renderRows();
      if (nextList[state.active]) seekTo(nextList[state.active]);
      refreshStats();
    } else if (e.key === 'Enter' && e.ctrlKey) {
      e.preventDefault();
      const s = segs[state.active];
      if (!s) return;
      pushHistory();
      toast('重译中…');
      const r = await api(`/api/projects/${p.id}/retranslate`, {
        method: 'POST', body: JSON.stringify({ ids: [s.id] }),
      });
      await reload();
      toast(r.updated ? `已更新 ${r.updated} 条` : '这条没有改动，无需重译');
    }
  };
}

async function reload() {
  clearTimeout(state.pollTimer);
  if (!state.data || !state.data.project) return;
  const prev = visibleSegs()[state.active];
  if (prev) state.pendingActiveId = prev.id;
  const v = $('#video');
  state.keepPlay = v ? {
    t: Number(v.currentTime) || 0,
    paused: !!v.paused,
    y: window.scrollY || 0,
  } : null;
  const data = await api('/api/projects/' + state.data.project.id);
  state.data = data;
  reviewView();
}

/* 手动加一条 / 改一条字幕（语音识别漏句时用） */
function openCueEditor(seg) {
  const d = state.data;
  if (!d) return;
  const p = d.project;
  const v = $('#video');
  const cur = v ? v.currentTime : 0;
  const isNew = !seg;
  const s = seg || {
    start_ms: Math.round(cur * 1000),
    end_ms: Math.round((cur + 2.5) * 1000),
    source: '',
    final: '',
  };
  const st = splitTime(s.start_ms), en = splitTime(s.end_ms);
  const curStyle = (s.style && typeof s.style === 'object') ? { ...s.style } : {};
  const trackSet = new Set(['A', 'B', 'C', 'D']);
  ((p.layout || {}).tracks || []).forEach(t => {
    t = String(t || '').trim();
    if (t) trackSet.add(t);
  });
  (state.data.segments || []).forEach(x => {
    const t = String(x.track || '').trim();
    if (t) trackSet.add(t);
  });
  if (s.track) trackSet.add(String(s.track));
  const trackOptions = ['<option value="">主轨</option>']
    .concat(Array.from(trackSet).sort().map(t =>
      `<option value="${esc(t)}" ${String(s.track || '') === t ? 'selected' : ''}>${esc(t)} 轨</option>`))
    .join('');
  const cfg = subtitleCfgFor(p);
  const pH = p.height || 1080, pW = p.width || 1920;
  const defSize = Math.round(previewFontPx(cfg, pH, pW));
  // 默认距底高度按成片实际规则算（含双语时给原文让出的那一行）
  const defMargin = Math.round(cnMarginPx(p, cfg, pH, pW));
  const timeRow = (pre, v) => `
    <div class="flex time-row">
      <input class="input time-in" id="${pre}H" type="number" min="0" value="${v.h}"><span class="muted">时</span>
      <input class="input time-in" id="${pre}M" type="number" min="0" max="59" value="${v.m}"><span class="muted">分</span>
      <input class="input time-in" id="${pre}S" type="number" min="0" max="59" step="0.1" value="${v.s}"><span class="muted">秒</span>
    </div>`;
  const root = $('#modalRoot');
  root.innerHTML = `
    <div class="modal-mask">
      <div class="modal" style="width:min(560px,94vw)">
        <button class="modal-x" id="cueX" title="关闭">×</button>
        <div class="modal-head" style="padding-right:52px">
          <h3>${isNew ? '添加一条字幕' : '修改字幕'}</h3>
          <p>语音识别漏掉的对白，可以在这里手动补上</p>
        </div>
        <div class="modal-body">
          <div class="field"><label>开始</label>${timeRow('st', st)}</div>
          <div class="field"><label>结束</label>${timeRow('en', en)}</div>
          <button class="btn sm" id="cueNow" style="justify-self:start">用当前播放位置（保留 2.5 秒）</button>
          <div class="field"><label>原文（可留空）</label>
            <input class="input" id="cueSrc" value="${esc(s.source || '')}" placeholder="例如：I'll be right back.">
          </div>
          <div class="field"><label>译文</label>
            <textarea class="input" id="cueText" rows="2" placeholder="中文译文">${esc(s.final || '')}</textarea>
          </div>
          <div class="field"><label>字幕轨道</label>
            <select class="input" id="cTrack">${trackOptions}</select>
            <div class="hint">多人同时说话时，给不同说话人分到不同轨道；时间轴会分行显示。</div>
          </div>
          <div class="style-box">
            <div class="style-title">这一条的样式（留空 = 跟随默认）</div>
            <div class="field"><label>字体</label>
              <input class="input" id="cFont" list="fontNames" value="${esc(curStyle.font || '')}"
                     placeholder="默认 ${esc(cfg.cn_font || 'Microsoft YaHei')}">
            </div>
            <div class="row2">
              <div class="field"><label>字号（px）</label>
                <input class="input" id="cSize" type="number" min="8" max="300"
                       value="${curStyle.size || ''}" placeholder="默认 ${defSize}">
              </div>
              <div class="field"><label>距底部（px）</label>
                <input class="input" id="cMargin" type="number" min="0" max="4000"
                       value="${curStyle.margin_v ?? ''}" placeholder="默认 ${defMargin}">
              </div>
            </div>
            <div class="row2">
              <div class="field"><label>颜色</label>
                <div class="flex">
                  <input type="color" id="cColor" value="${curStyle.color || '#FFFFFF'}"
                         style="width:44px;height:32px;padding:2px;border:1px solid var(--line-strong);border-radius:6px;background:#fff">
                  <label class="flex" style="font-size:12px">
                    <input type="checkbox" id="cColorOn" ${curStyle.color ? 'checked' : ''}> 自定义
                  </label>
                </div>
              </div>
              <div class="field"><label>描边粗细</label>
                <input class="input" id="cOutline" type="number" step="0.5" min="0" max="12"
                       value="${curStyle.outline ?? ''}" placeholder="默认">
              </div>
            </div>
            <div class="field"><label>加粗</label>
              <select class="input" id="cBold">
                <option value="" ${curStyle.bold === undefined ? 'selected' : ''}>跟随默认</option>
                <option value="1" ${curStyle.bold === true ? 'selected' : ''}>加粗</option>
                <option value="0" ${curStyle.bold === false ? 'selected' : ''}>不加粗</option>
              </select>
            </div>
            <div class="flex" style="margin-top:4px;flex-wrap:wrap;gap:6px">
              <button class="btn sm" id="cStyleReset">清空这一条</button>
              <button class="btn sm" id="cStylePosClear">清除拖拽位置</button>
              <button class="btn sm" id="cStyleAll">应用到全部</button>
              <button class="btn sm danger" id="cStyleClearAll">清除全部单条样式</button>
            </div>
            <div class="muted" style="font-size:11.5px">
              保存后这条按自定义样式渲染；「应用到全部」会把上面填的样式套到本项目所有字幕（覆盖已有的单条样式）。
            </div>
          </div>
        </div>
        <div class="modal-foot">
          ${isNew ? '' : '<button class="btn danger" id="cueDel">删除这条</button>'}
          <div class="grow"></div>
          <button class="btn" id="cueCancel">取消</button>
          <button class="btn primary" id="cueSave">保存</button>
        </div>
      </div>
    </div>`;

  const readTime = (pre) => (
    (parseFloat($('#' + pre + 'H').value) || 0) * 3600 +
    (parseFloat($('#' + pre + 'M').value) || 0) * 60 +
    (parseFloat($('#' + pre + 'S').value) || 0)
  ) * 1000;

  const close = () => root.innerHTML = '';
  $('#cueCancel').onclick = close;
  $('#cueX').onclick = close;
  $('#cueNow').onclick = () => {
    const t = $('#video') ? $('#video').currentTime : 0;
    const a = splitTime(t * 1000), b = splitTime((t + 2.5) * 1000);
    $('#stH').value = a.h; $('#stM').value = a.m; $('#stS').value = a.s;
    $('#enH').value = b.h; $('#enM').value = b.m; $('#enS').value = b.s;
  };

  let saving = false;
  const save = async () => {
    if (saving) return;
    const start = Math.round(readTime('st'));
    const end = Math.round(readTime('en'));
    const payload = {
      start_ms: start, end_ms: end,
      source: $('#cueSrc').value.trim(),
      final: $('#cueText').value.trim(),
      track: ($('#cTrack') || {}).value || '',
      style: collectStyle(),
    };
    if (!isNew) payload.id = seg.id;
    if (!payload.final && !payload.source) return toast('至少填一个原文或译文');
    if (end <= start) return toast('结束时间要晚于开始时间');
    if (!isNew) pushHistory();
    saving = true;
    const saveBtn = $('#cueSave');
    if (saveBtn) saveBtn.disabled = true;
    try {
      await api(`/api/projects/${p.id}/segments/save`, {
        method: 'POST', body: JSON.stringify(payload),
      });
      close();
      await reload();
      toast(isNew ? '已添加' : '已保存');
    } catch (e) { toast(e.message, 4000); }
    finally {
      saving = false;
      if (saveBtn && saveBtn.isConnected) saveBtn.disabled = false;
    }
  };

  const collectStyle = () => {
    const st2 = { ...(curStyle || {}) };
    const f = $('#cFont').value.trim();
    if (f) st2.font = f; else delete st2.font;
    const size = parseFloat($('#cSize').value);
    if (!isNaN(size) && size > 0) st2.size = Math.round(size); else delete st2.size;
    const mv = parseFloat($('#cMargin').value);
    if (!isNaN(mv)) st2.margin_v = Math.round(mv); else delete st2.margin_v;
    if ($('#cColorOn').checked) st2.color = $('#cColor').value; else delete st2.color;
    const ol = parseFloat($('#cOutline').value);
    if (!isNaN(ol)) st2.outline = ol; else delete st2.outline;
    const boldVal = $('#cBold').value;
    if (boldVal === '1') st2.bold = true;
    else if (boldVal === '0') st2.bold = false;
    else delete st2.bold;
    return st2;
  };

  $('#cStyleReset').onclick = () => {
    $('#cFont').value = '';
    $('#cSize').value = '';
    $('#cMargin').value = '';
    $('#cOutline').value = '';
    $('#cBold').value = '';
    $('#cColorOn').checked = false;
    $('#cColor').value = '#FFFFFF';
    delete curStyle.pos_x;
    delete curStyle.pos_y;
    toast('已清空样式，保存后恢复默认');
  };
  $('#cStylePosClear').onclick = () => {
    delete curStyle.pos_x;
    delete curStyle.pos_y;
    toast('拖拽位置已清除，保存后恢复默认位置');
  };
  $('#cColorOn').onchange = () => { $('#cColor').disabled = !$('#cColorOn').checked; };
  $('#cColor').disabled = !$('#cColorOn').checked;

  $('#cStyleAll').onclick = async () => {
    const total = (state.data.segments || []).length;
    if (!confirm(`把当前填的样式应用到全部 ${total} 条字幕？\n这会把其他条目已有的单条样式覆盖掉。`)) return;
    try {
      const r = await api(`/api/projects/${p.id}/style-all`, {
        method: 'POST', body: JSON.stringify({ style: (() => {
          const st = collectStyle();
          delete st.pos_x;
          delete st.pos_y;
          return st;
        })() }),
      });
      close();
      await reload();
      toast(`已应用到全部 ${r.count} 条`);
    } catch (e) { toast(e.message, 4000); }
  };

  $('#cStyleClearAll').onclick = async () => {
    if (!confirm('清除本项目所有条目的单条样式？会全部回到全局默认。')) return;
    try {
      const r = await api(`/api/projects/${p.id}/style-all`, {
        method: 'POST', body: JSON.stringify({ style: {} }),
      });
      close();
      await reload();
      toast(`已清除 ${r.count} 条的单条样式`);
    } catch (e) { toast(e.message, 4000); }
  };

  $('#cueSave').onclick = save;
  $('#cueText').onkeydown = (e) => {
    if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) {
      e.preventDefault();
      e.stopPropagation();      // 别让审核页的 Ctrl+Enter「重译当前条」跟着触发
      save();
    }
  };

  if (!isNew) {
    $('#cueDel').onclick = async () => {
      if (!confirm('删除这条字幕？')) return;
      // 先留一份快照，删完可以一键撤销
      const snapshot = {
        start_ms: seg.start_ms, end_ms: seg.end_ms,
        source: seg.source || '', final: seg.final || '',
        style: (seg.style && typeof seg.style === 'object') ? seg.style : {},
      };
      try {
        await api(`/api/projects/${p.id}/segments/delete`, {
          method: 'POST', body: JSON.stringify({ id: seg.id }),
        });
      } catch (e) {
        return toast(e.message, 4000);
      }
      close();
      await reload();
      toastUndo('已删除这条字幕', async () => {
        try {
          await api(`/api/projects/${p.id}/segments/save`, {
            method: 'POST', body: JSON.stringify(snapshot),
          });
          await reload();
          toast('已恢复');
        } catch (e) { toast(e.message, 4000); }
      });
    };
  }
  setTimeout(() => $('#cueText').focus(), 50);
}

/* ---------------------------------------------------------------- 使用说明 */
function helpView() {
  stopJobPoll();
  state.view = 'help';
  syncAssistantVisibility();
  const h = state.health || {};
  main().innerHTML = `
  <div class="page" style="max-width:860px">
    <div class="card" style="padding:28px 32px">
      <h2 style="margin:0 0 4px;font-size:20px">字幕工坊 · 使用说明</h2>
      <p class="muted" style="margin:0 0 22px;font-size:12.5px">
        当前环境：ffmpeg ${h.ffmpeg ? '就绪' : '缺失'} · 显卡加速 ${h.cuda ? '可用' : '不可用（走 CPU）'}
      </p>
      <p style="margin:0 0 18px"><button class="btn primary" data-demo-open>▶ 观看真实界面导览</button>
        <span class="muted" style="margin-left:8px;font-size:11.5px">从新建项目到实时字幕、审核、分轨和导出</span></p>

      <div class="help">
        <h3>0. 第一次使用：先做这 5 步</h3>
        <ol>
          <li><b>确认模型和显卡</b>：首页「第一次使用」卡片点「按电脑推荐」，
            可选质量优先 / 轻量本机 / 只做实时字幕 / 只做视频翻译；
            也可以进 设置 → 视频项目配置 → 语音识别 手动改。</li>
          <li><b>配置翻译</b>：设置 → 视频项目配置 → 翻译服务。
            先用免费接口或本地 Ollama；要稳定/更好质量，填 DeepSeek/OpenAI/Ollama。</li>
          <li><b>设置字幕样式</b>：设置 → 视频项目配置 → 字幕样式。
            字体可用下拉框选，也可直接输入；颜色可输入 #RRGGBB，也可用调色板。</li>
          <li><b>做第一条视频</b>：首页「＋ 新建项目」选视频 → 选语言/模式 → 点「添加视频」。
            添加后不会自动开始；在项目里点视频，进入视频详情，再点「开始处理」。</li>
          <li><b>实时字幕单独配置</b>：设置 → 实时字幕配置，再点左侧「🎧 实时字幕」。
            实时字幕和视频项目是两套独立配置，不要把两边的参数混在一起。</li>
        </ol>
        <p class="muted">首页也有「第一次使用」引导卡片，可以直接点进对应设置。</p>
        <p class="muted"><b>实时字幕也有提示词和 Skill：</b>设置 → 实时字幕配置 →
          识别提示词 / Skill、翻译提示词 / Skill。直播风格、游戏术语、角色名可以写在这里；
          Skill 可在「管理 Skill…」里新建，类型选「识别」或「翻译」；
          不想自己写，可直接用「直播风格模板」填入。</p>
        <p class="flex" style="gap:8px;flex-wrap:wrap">
          <button class="btn sm help-jump" data-scope="project" data-focus="secAsr">打开语音识别设置</button>
          <button class="btn sm help-jump" data-scope="project" data-focus="secTranslate">打开翻译设置</button>
          <button class="btn sm help-jump" data-scope="project" data-focus="secSubtitle">打开字幕样式</button>
          <button class="btn sm help-jump" data-scope="live" data-focus="liveSecAsr">打开实时字幕设置</button>
        </p>

        <h3>1. 做一条视频字幕</h3>
        <ol>
          <li>点左上「＋ 新建项目」，选视频（可以点选、拖进来，或直接粘贴路径）。</li>
          <li>选原语言、目标语言、翻译方式，点「添加视频」。添加后是待处理状态，不会自动开始。</li>
          <li>回到项目页，点视频标题或「详情」，进入视频详情页。</li>
          <li>点「开始处理」。处理中会显示进度和「取消处理」。</li>
          <li>处理完成后，详情页会出现「打开字幕 / 审核」，点进去改字幕。</li>
          <li>审核页确认后点「生成视频」，输出带字幕的 mp4。</li>
        </ol>
        <p class="muted">待处理或正在处理的视频没有「字幕」按钮，必须先完成处理；这是为了避免误点后直接进入空字幕页。</p>
        <p class="muted">只想转录、不想翻译？在新建对话框里选「<b>转录（只识别，不翻译）</b>」，识别结果直接当字幕用。</p>
        <p><b>批量处理</b>：选文件时可以 Ctrl / Shift 多选，也可以把多个文件一起拖进来，
          或在「粘贴路径」里一行贴一个。之后会弹出批量设置，一次套用到所有文件；同样需要回项目点视频开始。</p>

        <h3>2. 处理队列</h3>
        <p>首页上方会显示「处理队列」：谁在跑、谁在排队、排第几个。默认 2 个并行，其余按顺序等待，可以随时：</p>
        <ul>
          <li><b>暂停队列</b>：正在跑的会做完，排队的不会开始。</li>
          <li><b>置顶 / 上移</b>：把着急的先跑。</li>
          <li><b>取消</b>：排队的直接移除；正在跑的会中断（已经识别出的部分会保留）。</li>
        </ul>
        <p class="muted">并行数量在「设置 → 并行处理」里改；每个任务都会各自加载一份语音模型，内存小就设 1。</p>

        <h3>3. 审核页怎么用</h3>
        <ul>
          <li><b>需复核</b>：顶部「需复核」页签集中显示低置信、语速过快、过长、未翻译的条目；低置信来自识别结果，改文本后会重新计算。</li>
          <li><b>批量纠错</b>：对当前筛选或整个项目做 AI 校对；先出 diff，勾选后才写入，可撤销。</li>
          <li><b>改译文</b>：直接点译文就能编辑，失焦自动保存。</li>
          <li><b>改原文</b>：译文上方那行灰色小字（语音识别结果）也能点开改。识别听错导致译错时，先改原文，再按
            <span class="kbd">Ctrl</span>+<span class="kbd">Enter</span> 只重译这一条。</li>
          <li><b>补漏句</b>：点「＋ 添加字幕」，时间用<b>时 / 分 / 秒</b>三个框填，或点「用当前播放位置」自动填（保留 2.5 秒）。</li>
          <li><b>改时间 / 删这条</b>：点某条左侧的时间码，弹出的编辑框里都能改。误删了可以点提示里的「撤销」恢复。</li>
          <li><b>找一条字幕</b>：右上角搜索框按原文/译文过滤；旁边的「跳到 时:分:秒」输入时间回车即可定位，
            支持 <code>1:23:45</code> / <code>23:45</code> / <code>5025</code>（秒）。
            勾上「跟随播放」，播放时表格会自动滚到当前这句。</li>
          <li><b>批量</b>：「全部通过」只标记当前筛选/搜索出来的条目；「重新翻译」也是只重译筛出来的条目（条数多时会转到进度页后台跑）。</li>
          <li><b>润色</b>：「润色」按钮润色当前这一条；右边 <b>▾</b> 里是「润色当前列表（N 条）」，
            按当前筛选/搜索一次润色多条（跳过已通过和空译文）。需要先在设置里配好大模型接口。</li>
          <li><b>导出</b>：右上「导出」菜单里可选 SRT（中英对照 / 仅译文）和 Excel 翻译表；「生成视频」烧录成 mp4。</li>
          <li><b>术语表</b>：工具栏「术语表」可以逐条维护，也能<b>导入文件</b>（CSV，或每行「原文=译文」）和<b>导出 CSV</b>，方便跨项目复用。</li>
          <li><b>时间轴</b>：默认不显示；点工具栏「时间轴」才展开，展开后右侧字幕列表隐藏。
            点字幕块打开单条编辑；拖整块改时间，拖两端改入点/出点；顶部可缩放/适应全片。</li>
          <li><b>多轨</b>：时间轴按轨道分行；「+ 轨道」加空轨，「自动分轨」按时间重叠
            自动分到不同轨，「按说话人分轨」按 speaker 信息把每个说话人放到自己的轨道；
            单条编辑里可手动切轨。两条字幕可以同一时间在不同轨同时显示。
            轨道最多 8 条；说话人分离超过 6 个说话人时不会自动建几十条轨道。</li>
          <li><b>AI 助手</b>：只有进入单个视频的审核页才出现；首页、项目页、设置页不显示。</li>
          <li><b>调整位置</b>：播放器下方「字幕位置」滑块整体上下移（整片生效，旁边「复位」归零）。</li>
          <li><b>删除项目</b>：审核页「其他功能 ▾」菜单最下面的「删除项目」，会连字幕表和成片一起删，不可撤销。</li>
          <li>需复核条目会自动标色：<span class="chip warn">识别不确定</span> <span class="chip warn">语速过快</span> <span class="chip warn">过长</span> <span class="chip warn">未翻译</span>；改过文本后标记会自动重算。</li>
        </ul>

        <h3>4. 字幕样式（字体 / 字号 / 颜色 / 位置）</h3>
        <p>样式按四级继承，优先级从低到高：<b>全局默认 → 项目默认 → 单个视频 → 单条字幕</b>。
          空值表示跟随上一级。</p>
        <p><b>全局</b>：设置 → 字幕样式，可设中文字体、西文字体、字号、底部边距、每行字数、
          颜色、描边、加粗和原字幕间距。</p>
        <p><b>项目 / 视频</b>：项目设置、视频设置里的「字幕样式」可以单独覆盖字号、字体、颜色、
          描边、位置、加粗、每行字数和字号模式。</p>
        <p><b>单条</b>：点时间轴字幕块或时间码打开编辑框，底部「这一条的样式」可单独设字体、
          字号、颜色、描边、加粗、距底高度；设过样式的条目右侧显示
          <span class="chip style">样式</span>。</p>
        <p><b>原文/译文两套字体</b>：保留原文或开双语时，原文有独立的字体、字号比例、颜色、
          描边设置（全局/项目/视频三级）；译文继续用中文字体/西文字体那套，两边互不覆盖。
          时间轴字幕块不显示时间，点开单条编辑才显示入点/出点/时长。</p>
        <ul>
          <li><b>应用到全部</b>：把当前编辑框里的样式套到本项目所有字幕（会覆盖其他条目的单条样式，有确认提示）。</li>
          <li><b>清除全部单条样式</b>：一键回到默认继承。</li>
        </ul>

        <h3>5. 视频本来就有外文字幕</h3>
        <p>软件会自动分辨三种情况：</p>
        <ul>
          <li><b>内嵌文字字幕轨</b>（mkv/mp4 里的软字幕）：直接读取，不做语音识别；原字幕烧在底部，中文压在上面。</li>
          <li><b>字幕烧死在画面里</b>：抽帧分析出原字幕的高度，中文自动让到它上方，不会重叠。检测不准时，用播放器下方的「字幕位置」滑块微调。</li>
          <li><b>没有字幕</b>：走语音识别，中文贴底；开双语时原文在中文下方。</li>
        </ul>
        <p class="muted">图形字幕（PGS / VobSub，蓝光原盘那种）是图片不是文字，无法提取，会自动改用语音识别。</p>
        <p><b>擦除原字幕</b>：新建时选「画面硬字幕」，下面就会出现「擦除原字幕，中文改贴底」勾选项（默认勾上）；
          已经建好的项目也可以在播放器下方随时开关。生成视频时会先把原字幕那条区域抹平，再把中文烧回底部。</p>
        <p><b>两种擦除方式</b>：<br>
          · <b>快速</b>：周边像素插值，秒级。纯色 / 暗背景几乎像素级一致，渐变也基本看不出，复杂运动背景会有横向拖影。<br>
          · <b>无痕 AI（LaMa）</b>：生成式修复，复杂背景也干净，但很慢（1080p 约 1.8 秒/帧，静止镜头会自动复用上一帧）。
            需要先下载模型（约 208MB），审核页勾上「无痕 AI」会出现下载按钮，设置页也有。
 有 NVIDIA 显卡的话，设置里再下「GPU 加速包」（约 1.6GB），装完重启能快约 9 倍。</p>
        <p class="muted">没检测到字幕区域时不会擦，项目信息里会标「擦除未生效」。</p>

        <h3>6. 语音检测（静音过滤）——什么时候会坑你</h3>
        <p>识别前，软件会先用一个 VAD 模型判断「哪些片段是人在说话」，只把这些片段送去转写。这样能省时间，也能避免把纯音乐识别成乱码。</p>
        <p><b>但它对「音乐/环境声很重」的片子不友好</b>：配乐一响，VAD 可能把对白也判成噪声。表现就是——<b>很多话没被识别到，字幕只出现在开头几段</b>。</p>
        <p>现在的处理方式是<b>自动判断</b>：先跑一遍 VAD，如果它认为「语音」占比低于 28%，就说明这片的配乐干扰太大，软件会自动<b>关掉过滤</b>，让整条音轨都过一遍模型。</p>
        <ul>
          <li>设置里可以改成「始终开启」或「关闭」。</li>
          <li>关掉过滤的代价是<b>变慢</b>：整片都要算，19 分钟的片子大约 7 分钟出字幕（开着约 2 分钟）。</li>
          <li>影视片、MV、演唱会、游戏实况，建议直接固定成「关闭」。</li>
        </ul>

        <h3>7. 识别模型</h3>
        <p>设置 → 语音识别 → 模型管理，所有模型放在同一个列表里：</p>
        <ul>
          <li><b>SenseVoice</b>：中/日/韩/粤，当前单版本；</li>
          <li><b>FireRedASR2</b>：中/英/粤及 20+ 中文方言，质量优先时的首选单版本；</li>
          <li><b>Dolphin</b>：多语种/方言，当前单版本；</li>
          <li><b>标点模型 / 说话人分离模型</b>：辅助模型，各一个版本；</li>
          <li><b>Whisper</b>：多语言、多版本，列表里只占一行，点「查看版本」再展开
            tiny / base / small / medium / large-v3 / large-v3-turbo 分别下载。</li>
        </ul>
        <p class="muted">除 Whisper 外，其余识别模型目前都只有一个版本，所以不展开版本列表；
          以后增加新版本会继续放在同一个模型行下。下载时可继续使用软件。</p>
        <p><b>自动 + 质量优先</b>会按视频语言挑已安装的最佳模型：</p>
        <ul>
          <li>中/英/粤/中文方言 → FireRedASR2；</li>
          <li>日/韩/泰/越/印尼/阿/印地/土耳其 → Whisper large-v3；</li>
          <li>东方小语种在 Whisper large-v3 未安装时回退 Dolphin；</li>
          <li>语言没判出来时用 Whisper large-v3，避免把非中英素材交给 FireRed。</li>
        </ul>
        <p class="muted">目前未内置 Qwen3-ASR；公开基准里它在日/韩等语种略强，但会显著增加安装包和显存，
          暂不默认引入。手动选具体引擎时仍以你的选择为准。</p>

        <h3>8. 翻译</h3>
        <p><b>可选服务</b>（设置 → 翻译服务）：</p>
        <ul>
          <li><b>免费公共接口（MyMemory）</b>：不用配置，有每日额度，长片可能少量空译文，质量一般。</li>
          <li><b>大模型 API（推荐）</b>：接口地址 + 模型名 + Key；DeepSeek 示例
            <code>https://api.deepseek.com/v1</code> + <code>deepseek-chat</code>，
            也支持 OpenAI、硅基流动、LM Studio、vLLM 等兼容服务。</li>
          <li><b>本地 Ollama</b>：装好 Ollama 并 pull 一个模型（如 <code>qwen2.5:7b</code>），
            地址 <code>http://127.0.0.1:11434/v1</code>，完全离线。</li>
          <li><b>豆包 / 火山方舟</b>：地址 <code>https://ark.cn-beijing.volces.com/api/v3</code>，
            模型填方舟接入点 ID（ep-...）。</li>
          <li><b>通义千问 / DashScope</b>：<code>https://dashscope.aliyuncs.com/compatible-mode/v1</code>，
            模型 <code>qwen-plus</code> / <code>qwen-max</code>。</li>
          <li><b>Google Gemini</b>：<code>https://generativelanguage.googleapis.com/v1beta/openai/</code>，
            模型如 <code>gemini-2.0-flash</code>。</li>
          <li><b>DeepLX</b>：自建服务，默认 <code>http://127.0.0.1:1188/translate</code>，无需 Key。</li>
        </ul>
        <p><b>云厂商机翻</b>（填自己的 Key，按量计费，多数有免费额度）：</p>
        <ul>
          <li><b>百度翻译</b>：开放平台 → 管理控制台 → 通用翻译，填 AppID + 密钥；</li>
          <li><b>有道翻译</b>：有道智云 → 文本翻译应用，填 AppKey + AppSecret；</li>
          <li><b>腾讯云翻译</b>：访问管理 → API 密钥，填 SecretId + SecretKey（地域默认 ap-guangzhou）；</li>
          <li><b>阿里云翻译</b>：访问控制 → AccessKey，填 AccessKeyId + AccessKeySecret；</li>
          <li><b>讯飞翻译</b>：讯飞开放平台 → 机器翻译，填 APPID + APIKey + APISecret；</li>
          <li><b>Azure 翻译</b>：翻译资源，填 Key + 区域（如 eastasia）；</li>
          <li><b>Google 翻译</b>：Google Cloud 启用 Translation API，填 API 密钥；</li>
          <li><b>DeepL</b>：DeepL API Key，免费版 Key 以 <code>:fx</code> 结尾自动走 api-free。</li>
        </ul>
        <p class="muted">云厂商是逐句机翻，不支持翻译提示词 / Skill / 术语表 / 回译自检；
          要这些能力请用大模型接口。填完可点「测试翻译接口」验证 Key。</p>
        <p><b>翻译提示词</b>：设置里有一段「翻译要求」，可以写给 AI 的额外指令，例如
          <i>「这是一部医疗剧，术语要专业」「译文口语化，不要太书面」「人名保留英文」</i>。
          留空就让模型按默认规则翻译。提示词会加到每次翻译请求里，优先级最高。</p>
        <p><b>只想重译、不想重新识别</b>：点「重新生成」，勾「保留现有原文，只重新翻译」——字幕条数、时间轴、你改过的原文都不动，
          只把译文重算一遍，几十秒就能出结果。还可以选是否连「已通过」的条目一起覆盖。</p>

        <h3>9. 快捷键（审核页）</h3>
        <p><span class="kbd">空格</span> 播放/暂停 ·
           <span class="kbd">J</span> / <span class="kbd">K</span> 下一条 / 上一条 ·
           <span class="kbd">Enter</span> 通过并跳下一条 ·
           <span class="kbd">Ctrl</span>+<span class="kbd">Enter</span> 重译当前条 ·
           <span class="kbd">Esc</span> 关闭弹窗</p>
        <p class="muted">光标在输入框 / 编辑框里时快捷键不生效（可以直接打空格和回车）；弹窗打开时也一样。</p>

        <h3>10. 成片、下载与导出</h3>
        <ul>
          <li><b>生成视频（硬字幕）</b>：把字幕烧进画面，输出 mp4（H.264 + AAC），兼容性最好、字幕关不掉；
            会重编码，耗时约为片长的 1/5 ~ 1/2，有显卡更快；进度是真实进度。</li>
          <li><b>软字幕封装</b>：不重编码，把字幕作为独立轨封进 mkv（秒级、无损，播放器里可开关），内容是中英对照。</li>
          <li><b>AI 配音</b>：用本地模型把每条译文合成中文语音、替换原音轨（保留画面），输出独立的
            <code>.dub.mp4</code>。音色和语速在设置 → 配音里调，可先「试听音色」。</li>
          <li><b>预览版</b>：浏览器解不了的容器 / 编码会自动转一份 480p H.264，只用于审核页播放，
            成片仍按原画质处理。</li>
          <li><b>下载</b>：播放器下方会按你实际生成的产物，分别列出「硬字幕成片 / 软字幕封装 / 配音版」，
            各点各的、支持断点续传，不会互相覆盖。</li>
          <li><b>导出</b>：「导出」菜单里有 SRT（中英对照）/ SRT（仅译文）/ 翻译表 Excel。
            SRT 带 BOM（记事本 / Excel 打开中文不乱码），Excel 里时间是数值列，可排序求和。</li>
          <li>文件都在 <code>data\\projects\\项目ID\\</code>，文件名是
            <code>原名.目标语言.mp4</code> / <code>.soft.mkv</code> / <code>.dub.mp4</code>；
            再次「生成视频」会覆盖同名成片。</li>
        </ul>

        <h3>11. 文件、清理与隐私</h3>
        <ul>
          <li>所有项目在 <code>data\\projects\\项目ID\\</code>，翻译表在 <code>data\\substudio.db</code>。</li>
          <li>视频只在本机处理；只有「翻译」这一步会把字幕文本发给你选的服务。</li>
          <li><b>删项目</b>：首页卡片右上角的 ×，或审核页工具栏的「删除项目」。会连同字幕表、预览版、成片一起删。</li>
          <li><b>清理垃圾</b>：设置页「清理垃圾文件」——删掉已废弃的上传副本和没有项目记录的残留目录，会先告诉你能释放多少。</li>
          <li>退出：左下角「⏻ 退出」。只关窗口的话后台还在跑。</li>
        </ul>

        <h3>12. 常见问题</h3>
        <ul>
          <li><b>点了按钮没反应</b>：底部会弹出错误提示，把它发我。</li>
          <li><b>双击没反应 / 浏览器没弹出</b>：看 <code>data\\logs\\app.log</code> 末尾的端口，手动打开；
            日志里写「已有实例」说明程序已经在跑。</li>
          <li><b>队列里的项目重启后不见了</b>：队列只存在内存里，重启后排队中的会显示「已中断」，
            重新点「重新生成」即可（已经识别出来的部分可能还能复用）。</li>
          <li><b>处理中返回项目没反应</b>：旧版进度页轮询会覆盖新页面；现在离开进度页会停止旧轮询，
            可以直接返回项目、切到别的项目或首页。</li>
          <li><b>设了访问密码后本机也要登录</b>：密码是全局的，本机 127.0.0.1 同样生效；
            忘了密码就删掉 <code>data\\settings.json</code> 里的 "password" 再启动。</li>
          <li><b>有字幕但画面是黑的</b>：这个格式浏览器解不了（mkv/avi/ts、mpeg4、HEVC 等），软件会自动转一份
            H.264 预览版，画面上会显示「正在生成预览版… 已等待 N 秒」。只影响预览，成片不受影响；失败时可以点「重试」。</li>
          <li><b>识别漏句</b>：先看第 6 节，把语音检测设成「关闭」重跑；仍然漏就手动补（第 3 节）。</li>
          <li><b>译文是空的</b>：免费接口被限流，换大模型 API 或对空条目点「重新翻译」。</li>
          <li><b>内嵌字幕项目报「无法确定原语言」</b>：内嵌字幕不走语音识别，语言没法自动判断；
            重新生成时把「原语言」选成具体语言。</li>
          <li><b>两个人说话被合到一条</b>：已按语音识别的分段边界强制切分；仍有个别合并时，用时间轴拆成两条并分到 A/B 轨。</li>
        </ul>

        <h3>13. AI 助手</h3>
        <ul>
          <li><b>入口</b>：只有进入单个视频的审核页后，左下才出现「🤖 AI 助手」；
            首页、项目页、设置页不显示。</li>
          <li><b>独立配置</b>：AI 助手和翻译服务分开配置。AI 面板齿轮或设置页
            「AI 助手接口…」可选 OpenAI 兼容 / Ollama / 豆包 / 千问 / Gemini，
            填地址、模型、Key、超时；留空则跟随翻译服务。</li>
          <li><b>能做什么</b>：解释异常、检查译文、给逐条修改建议（勾选后应用）、
            总结整段字幕、结合关键帧看画面总结 / 分析当前画面。</li>
          <li><b>画面理解</b>：设置 → 视频画面理解 开启后才会抽关键帧；
            只上传少量关键帧，不上传整段视频。</li>
        </ul>

        <h3>14. 单机版说明：没有登录和账号系统</h3>
        <ul>
          <li><b>本版本是单人单机版</b>：打开即用，没有登录页、没有账号密码、没有用户管理、没有项目成员/邀请。</li>
          <li>所有项目、模型、字幕和成片都保存在本机；只有你主动使用在线翻译或画面理解时才会联网。</li>
          <li>实时字幕在「设置 → 实时字幕配置」里单独设置，和视频项目配置互不影响。</li>
          <li>实时字幕支持识别提示词 / 识别 Skill、翻译提示词 / 翻译 Skill：
            直播风格、游戏术语、角色名可以写在这里；免费接口和云厂商逐句机翻通常不认提示词。</li>
          <li>屏幕字幕窗只显示当前一句；历史字幕保留在主界面，可点「导出历史字幕」导出 SRT。</li>
          <li>备份：先退出软件，再复制整个 data 文件夹；不要和其他版本的数据目录混用。</li>
        </ul>
      </div>
    </div>
  </div>`;
}

/* ---------------------------------------------------------------- 设置 */
async function openProjectMembers(pid) {
  const root = $('#modalRoot');
  try {
    const r = await api(`/api/projects/${pid}/members`);
    const canManage = !!r.can_manage;
    const roleOpts = (sel) => [['pm', '项目负责人'], ['translator', '翻译'],
      ['proofreader', '校对'], ['reviewer', '审片'], ['viewer', '查看者']]
      .map(([k, v]) => `<option value="${k}" ${k === sel ? 'selected' : ''}>${v}</option>`).join('');
    root.innerHTML = `
      <div class="modal-mask">
        <div class="modal" style="width:min(680px,96vw)">
          <div class="modal-head"><h3>项目成员</h3><p>只能邀请已存在的固定账号；不能在这里新建账号</p></div>
          <div class="modal-body">
            <div class="team-list">
              ${(r.members || []).map(m => `<div class="pack-row">
                ${pictureHtml(m.name || m.username, m.avatar)}
                <div class="pack-main"><div class="pack-name">${esc(m.name || m.username)}
                  <span class="muted">@${esc(m.username)}</span></div></div>
                <span class="chip">${esc(({pm:'项目负责人',translator:'翻译',proofreader:'校对',reviewer:'审片',viewer:'查看者'})[m.role] || m.role)}</span>
                ${canManage ? `<button class="btn sm ghost" data-rm="${esc(m.user_id)}">移除</button>` : ''}
              </div>`).join('') || '<div class="muted">还没有成员</div>'}
            </div>
            ${canManage ? `<div class="section-title" style="margin-top:10px">邀请已存在账号</div>
              <div class="flex">
                <input class="input" id="pmUser" placeholder="用户名（如 user001）" style="width:200px">
                <select class="input" id="pmRole" style="width:150px">${roleOpts('translator')}</select>
                <button class="btn" id="pmAdd">加入项目</button>
              </div>
              <div class="hint">这 500 个账号是固定的；账号不存在时不会自动创建。</div>` : ''}
          </div>
          <div class="modal-foot"><button class="btn" id="pmClose">关闭</button></div>
        </div>
      </div>`;
    $('#pmClose').onclick = () => { root.innerHTML = ''; };
    if (canManage) {
      $('#pmAdd').onclick = async () => {
        try {
          await api(`/api/projects/${pid}/members`, {
            method: 'POST', body: JSON.stringify({
              username: $('#pmUser').value.trim(), role: $('#pmRole').value,
            }),
          });
          openProjectMembers(pid);
        } catch (e) { toast(e.message, 4000); }
      };
      $$('[data-rm]').forEach(b => b.onclick = async () => {
        try {
          await api(`/api/projects/${pid}/members`, {
            method: 'POST', body: JSON.stringify({ remove: true, user_id: b.dataset.rm }),
          });
          openProjectMembers(pid);
        } catch (e) { toast(e.message, 4000); }
      });
    }
  } catch (e) { toast(e.message || '无法读取项目成员', 4000); }
}

async function openTeamMembers() {
  const root = $('#modalRoot');
  try {
    const r = await api('/api/team/members');
    const roles = r.roles || [];
    const isOwner = (state.teamStatus && state.teamStatus.user || {}).role === 'owner';
    const isAdmin = !!((state.teamStatus && state.teamStatus.user || {}).is_admin);
    const roleOpts = (sel) => roles.filter(x => x.key !== 'owner' || sel === 'owner')
      .map(x => `<option value="${x.key}" ${x.key === sel ? 'selected' : ''}>${esc(x.label)}</option>`).join('');
    root.innerHTML = `
      <div class="modal-mask">
        <div class="modal" style="width:min(680px,96vw)">
          <div class="modal-head"><h3>用户管理</h3><p>账号是固定的 500 个；这里管理角色和密码，项目邀请由项目 PM 负责</p></div>
          <div class="modal-body">
            <div class="team-list">
              ${(r.members || []).map(m => `<div class="pack-row">
                ${pictureHtml(m.name || m.username, m.avatar)}
                <div class="pack-main"><div class="pack-name">${esc(m.name)} ${m.role === 'owner' ? '（拥有者）' : ''}</div>
                  <div class="pack-sub">@${esc(m.username || '')} · ${esc(m.email || '')}</div></div>
                ${m.role === 'owner' ? '<span class="chip ok">Owner</span>' :
                  (isOwner ? `<select class="input" data-role="${esc(m.id)}" style="width:120px">${roleOpts(m.role)}</select>
                   <button class="btn sm" data-pw="${esc(m.id)}" data-user="${esc(m.username || '')}">重置密码</button>`
                   : (isAdmin ? `<span class="chip">${esc(({admin:'管理员',user:'用户',pm:'项目负责人',translator:'翻译',proofreader:'校对',reviewer:'审片',viewer:'查看者'})[m.role] || m.role)}</span>
                     ${m.role === 'user' ? `<button class="btn sm" data-pw="${esc(m.id)}" data-user="${esc(m.username || '')}">重置密码</button>` : ''}`
                     : `<span class="chip">${esc(({admin:'管理员',user:'用户',pm:'项目负责人',translator:'翻译',proofreader:'校对',reviewer:'审片',viewer:'查看者'})[m.role] || m.role)}</span>`))}
              </div>`).join('')}
            </div>
            <div class="hint" style="margin-top:10px">共 ${(r.members || []).length} 个固定账号，不能在这里新增；邀请成员请使用项目内的「项目成员」。
              密码只保存哈希，任何管理员都看不到原密码；重置会生成临时密码。</div>
          </div>
          <div class="modal-foot"><button class="btn" id="teamClose">关闭</button></div>
        </div>
      </div>`;
    $('#teamClose').onclick = () => { root.innerHTML = ''; };
    $$('[data-role]').forEach(sel => {
      sel.onchange = async () => {
        try {
          await api('/api/team/member/' + sel.dataset.role, {
            method: 'POST', body: JSON.stringify({ role: sel.value }),
          });
          toast('角色已更新');
        } catch (e) { toast(e.message, 4000); }
      };
    });
    $$('[data-pw]').forEach(btn => {
      btn.onclick = async () => {
        if (!confirm(`重置 ${btn.dataset.user} 的密码？该账号所有设备会被登出。`)) return;
        try {
          await ensureTeamServer();
          const r = await api('/api/team/member/' + btn.dataset.pw + '/password', {
            method: 'POST', body: '{}',
          });
          showTempPassword(btn.dataset.user, r.password);
        } catch (e) { toast(e.message, 4000); }
      };
    });
    $$('[data-del]').forEach(btn => {
      btn.onclick = async () => {
        if (!confirm('确定移除这个成员吗？')) return;
        try {
          await api('/api/team/member/' + btn.dataset.del, {
            method: 'POST', body: JSON.stringify({ delete: true }),
          });
          openTeamMembers();
        } catch (e) { toast(e.message, 4000); }
      };
    });
  } catch (e) {
    toast(e.message || '无法读取成员', 4000);
  }
}

/* ---------------------------------------------------------------- 实时字幕（单机版） */
const LIVE_LANGS = [
  ['auto', '自动识别'], ['zh', '中文'], ['en', '英语'], ['ja', '日语'],
  ['ko', '韩语'], ['fr', '法语'], ['de', '德语'], ['es', '西班牙语'],
  ['ru', '俄语'], ['pt', '葡萄牙语'], ['it', '意大利语'], ['ar', '阿拉伯语'],
  ['th', '泰语'], ['vi', '越南语'],
];
const LIVE_TARGET_LANGS = [
  ['zh-CN', '简体中文'], ['zh-TW', '繁体中文'], ['en', '英语'], ['ja', '日语'],
  ['ko', '韩语'], ['fr', '法语'], ['de', '德语'], ['es', '西班牙语'],
  ['ru', '俄语'], ['pt', '葡萄牙语'], ['it', '意大利语'], ['ar', '阿拉伯语'],
  ['th', '泰语'], ['vi', '越南语'],
];
function liveLangOptions(sel, allowAuto) {
  const list = allowAuto ? LIVE_LANGS : LIVE_TARGET_LANGS;
  if (!allowAuto && sel === 'zh') sel = 'zh-CN';
  return list.map(x => `<option value="${x[0]}" ${x[0] === sel ? 'selected' : ''}>${esc(x[1])}</option>`).join('');
}
function liveCaptionHtml(c, big) {
  const orig = c.original ? `<div class="live-orig" style="${liveFontStyle('src', big)}">${esc(c.original)}</div>` : '';
  const trans = c.translated ? `<div class="live-trans" style="${liveFontStyle('dst', big)}">${esc(c.translated)}</div>` : '';
  return `<div class="live-caption ${big ? 'big' : ''}" data-cid="${esc(c.id)}">${orig}${trans}</div>`;
}
function liveSetStatus(st) {
  state.live = state.live || {};
  const s = state.live;
  const info = st || {};
  s.running = !!info.running;
  s.status = info.status || 'idle';
  s.mode = info.mode || s.mode || 'translate';
  s.message = info.message || '';
  s.error = info.error || '';
  const box = $('#liveStatus');
  if (box) {
    const color = s.error ? 'var(--danger)' : (s.running ? 'var(--ok)' : 'var(--muted)');
    box.innerHTML = `<span style="color:${color}">●</span> ${esc(s.message || '未开始')}`
      + (info.asr_device ? ` <span class="muted">· ${esc(info.asr_device.toUpperCase())}</span>` : '')
      + (s.error ? ` <span style="color:var(--danger)">${esc(s.error)}</span>` : '');
  }
  const start = $('#liveStart'), stop = $('#liveStop');
  if (start) start.disabled = s.running;
  if (stop) stop.disabled = !s.running;
  const pill = $('#liveStatusPill');
  if (pill) {
    pill.textContent = s.running ? (s.mode === 'transcribe' ? '转录中' : 'LIVE') : (s.error ? '异常' : '待机');
    pill.className = 'live-pill ' + (s.running ? 'on' : (s.error ? 'err' : ''));
  }
  const now = $('#liveNow');
  if (now && s.running && !s.error && !(s.lastId || 0)) {
    now.innerHTML = '<div class="live-empty"><div class="live-empty-icon">🎧</div><div>正在监听…</div><small>识别到对白后会显示在这里。</small></div>';
  }
}
function liveAppend(caps) {
  const s = state.live || {};
  const box = $('#liveCaptions');
  const now = $('#liveNow');
  (caps || []).forEach(c => {
    s.lastId = Math.max(s.lastId || 0, Number(c.id) || 0);
    if (box) box.insertAdjacentHTML('beforeend', liveCaptionHtml(c, false));
    if (now) now.innerHTML = liveCaptionHtml(c, true);
  });
  if (box) {
    while (box.children.length > 80) box.removeChild(box.firstElementChild);
    box.scrollTop = box.scrollHeight;
  }
}
async function livePoll() {
  const s = state.live || {};
  try {
    const d = await api('/api/live/state?after=' + (s.lastId || 0));
    liveSetStatus(d);
    liveAppend(d.captions || []);
    if (!d.running) {
      if (s.timer) { clearInterval(s.timer); s.timer = null; }
    }
  } catch (e) {
    liveSetStatus({ running: false, message: '无法获取实时字幕', error: e.message });
    if (s.timer) { clearInterval(s.timer); s.timer = null; }
  }
}
function liveStartPolling() {
  const s = state.live = state.live || {};
  if (s.timer) clearInterval(s.timer);
  s.timer = setInterval(livePoll, 700);
  livePoll();
}
async function liveView() {
  stopJobPoll();
  state.view = 'live';
  state.live = { lastId: 0, timer: null };
  try { state.settings = await api('/api/settings'); } catch (e) {}
  const old = state.liveSettings || {};
  const captureMode = old.capture_mode === 'microphone' ? 'microphone' : 'system';
  let devices = [];
  try { devices = (await api('/api/live/devices?mode=' + captureMode)).devices || []; }
  catch (e) { toast(e.message, 5000); }
  const liveSub = (((state.settings || {}).live || {}).subtitle || {});
  const bilingualDefault = old.bilingual !== undefined ? old.bilingual : (liveSub.bilingual !== false);
  main().innerHTML = `
    <div class="page live-page">
      <div class="page-head live-head">
        <div><h1>实时字幕</h1>
          <div class="muted">捕获电脑播放的声音，或切换成麦克风：直播、视频、会议、口述都能用。翻译模式会翻译；转录模式只转写，可选双语。</div>
        </div>
        <div class="flex">
          <button class="btn" id="livePromptCfg">提示词 / Skill</button>
          <button class="btn" id="liveExport">导出历史字幕</button>
          <button class="btn" id="liveOverlayOpen">打开字幕窗口</button>
        </div>
      </div>
      <div class="live-layout">
        <aside class="card live-panel">
          <div class="section-title">捕获设置</div>
          <div class="field live-field">
            <label>音频来源</label>
            <select class="input" id="liveCaptureMode">
              <option value="system" ${captureMode === 'system' ? 'selected' : ''}>系统声音（扬声器 / 耳机）</option>
              <option value="microphone" ${captureMode === 'microphone' ? 'selected' : ''}>麦克风（说话人 / 耳机麦克风）</option>
            </select>
            <div class="hint">系统声音适合看视频/直播；麦克风适合会议、口述、自己说话。</div>
          </div>
          <div class="field live-field">
            <div class="flex" style="align-items:center">
              <label id="liveDeviceLabel">系统声音来源</label>
              <button class="btn sm ghost" id="liveRefreshDevices" style="margin-left:auto">刷新设备</button>
            </div>
            <select class="input" id="liveDevice">
              ${devices.map((d, i) => `<option value="${d.index}" ${d.default ? 'selected' : ''}>${esc(d.name)}${d.default ? '（默认）' : ''}</option>`).join('')}
            </select>
            <div class="hint" id="liveDeviceHint">这里列的是“播放设备回环”：扬声器、耳机、蓝牙耳机、HDMI 都可能出现；不是麦克风。</div>
          </div>
          <div class="field live-field"><label>模式</label>
            <select class="input" id="liveMode">
              <option value="translate" ${old.mode !== 'transcribe' ? 'selected' : ''}>翻译模式（源语言 → 目标语言）</option>
              <option value="transcribe" ${old.mode === 'transcribe' ? 'selected' : ''}>转录模式（只转写）</option>
            </select>
          </div>
          <div class="live-lang-row">
            <div class="field live-field"><label>源语言</label>
              <select class="input" id="liveSource">${liveLangOptions(old.source_lang || 'auto', true)}</select>
            </div>
            <div class="field live-field" id="liveTargetWrap"><label id="liveTargetLabel">目标语言</label>
              <select class="input" id="liveTarget">${liveLangOptions(old.target_lang || 'zh-CN', false)}</select>
            </div>
          </div>
          <label class="live-check" id="liveBilingualWrap"><input type="checkbox" id="liveBilingual" ${bilingualDefault ? 'checked' : ''}>
            <span>显示双语<small>原文 + 译文</small></span></label>
          <div class="live-actions">
            <button class="btn primary block" id="liveStart">开始实时字幕</button>
            <button class="btn block" id="liveStop" disabled>停止</button>
            <button class="btn ghost block" id="liveClear">清空画面</button>
          </div>
          <div class="live-status" id="liveStatus">未开始</div>
        </aside>
        <section class="card live-stage">
          <div class="live-stage-head">
            <span>实时画面</span>
            <span class="live-stage-hint">字幕会在这里同步出现</span>
            <span class="live-pill" id="liveStatusPill">待机</span>
          </div>
          <div id="liveNow" class="live-now">
            <div class="live-empty"><div class="live-empty-icon">🎧</div><div>等待播放声音…</div>
              <small>开始后，电脑里正在播放的对白会自动出现在这里。</small></div>
          </div>
          <div class="live-history-label">历史字幕</div>
          <div id="liveCaptions" class="live-captions live-history"></div>
        </section>
      </div>
    </div>`;
  const renderLiveDevices = (list) => {
    const sel = $('#liveDevice');
    if (!sel) return;
    const old = sel.value;
    sel.innerHTML = (list || []).map(x =>
      `<option value="${x.index}" ${x.default ? 'selected' : ''}>${esc(x.name)}${x.default ? '（默认）' : ''}</option>`).join('');
    if (old && (list || []).some(x => String(x.index) === old)) sel.value = old;
    const mic = $('#liveCaptureMode').value === 'microphone';
    const label = $('#liveDeviceLabel');
    const hint = $('#liveDeviceHint');
    if (label) label.textContent = mic ? '麦克风设备' : '系统声音来源';
    if (hint) hint.textContent = mic
      ? '这里列的是麦克风/耳机麦克风输入；不是系统播放声音。'
      : '这里列的是“播放设备回环”：扬声器、耳机、蓝牙耳机、HDMI 都可能出现；不是麦克风。';
  };
  const loadLiveDevices = async (mode, quiet) => {
    try {
      const d = await api('/api/live/devices?mode=' + encodeURIComponent(mode));
      const list = d.devices || [];
      renderLiveDevices(list);
      if (!quiet) toast(list.length
        ? `已刷新，检测到 ${list.length} 个${mode === 'microphone' ? '麦克风' : '回环'}设备`
        : `没有检测到${mode === 'microphone' ? '麦克风' : '播放设备回环'}`, 4000);
      return list;
    } catch (e) { toast(e.message, 5000); return []; }
  };
  if ($('#liveCaptureMode')) $('#liveCaptureMode').onchange = () => {
    loadLiveDevices($('#liveCaptureMode').value, false);
  };
  if ($('#liveRefreshDevices')) $('#liveRefreshDevices').onclick = () => {
    loadLiveDevices($('#liveCaptureMode').value, false);
  };
  $('#liveStart').onclick = async () => {
    try {
      const body = {
        device_index: Number($('#liveDevice').value),
        capture_mode: $('#liveCaptureMode').value,
        mode: $('#liveMode').value,
        source_lang: $('#liveSource').value,
        target_lang: $('#liveTarget').value,
        bilingual: $('#liveMode').value === 'translate' ? $('#liveBilingual').checked : false,
      };
      state.liveSettings = body;
      state.live.mode = body.mode;
      $('#liveCaptions').innerHTML = '';
      $('#liveNow').innerHTML = '<div class="live-empty"><div class="live-empty-icon">🎧</div><div>正在准备…</div><small>首次开始需要加载识别模型。</small></div>';
      state.live.lastId = 0;
      const st = await api('/api/live/start', { method: 'POST', body: JSON.stringify(body) });
      liveSetStatus(st);
      liveStartPolling();
    } catch (e) {
      $('#liveNow').innerHTML = '<div class="live-empty"><div class="live-empty-icon">🎧</div><div>等待播放声音…</div><small>开始后，电脑里正在播放的对白会自动出现在这里。</small></div>';
      toast(e.message, 5000);
    }
  };
  $('#liveStop').onclick = async () => {
    try { liveSetStatus(await api('/api/live/stop', { method: 'POST', body: '{}' })); }
    catch (e) { toast(e.message, 4000); }
    if (state.live.timer) { clearInterval(state.live.timer); state.live.timer = null; }
  };
  $('#liveClear').onclick = () => {
    $('#liveCaptions').innerHTML = '';
    $('#liveNow').innerHTML = '<div class="live-empty"><div class="live-empty-icon">🎧</div><div>等待播放声音…</div><small>开始后，电脑里正在播放的对白会自动出现在这里。</small></div>';
  };
  $('#livePromptCfg').onclick = () => openSettingsView('live', 'liveSecAsrPrompt');
  $('#liveOverlayOpen').onclick = async () => {
    try {
      await api('/api/live/overlay', { method: 'POST', body: '{}' });
      toast('已打开屏幕字幕窗口');
    } catch (e) { toast(e.message, 4000); }
  };
  $('#liveExport').onclick = async () => {
    try {
      const r = await fetch('/api/live/export?format=srt');
      if (!r.ok) throw new Error('导出失败');
      const blob = await r.blob();
      const a = document.createElement('a');
      a.href = URL.createObjectURL(blob);
      a.download = 'live-subtitles.srt';
      document.body.appendChild(a); a.click(); a.remove();
      setTimeout(() => URL.revokeObjectURL(a.href), 3000);
      toast('已导出历史字幕');
    } catch (e) { toast(e.message, 4000); }
  };
  const syncLiveTarget = () => {
    const transcribe = $('#liveMode').value === 'transcribe';
    const bilingual = $('#liveBilingual').checked;
    const wrap = $('#liveTargetWrap');
    const biwrap = $('#liveBilingualWrap');
    if (biwrap) biwrap.classList.toggle('hidden', transcribe);
    if (wrap) wrap.classList.toggle('hidden', transcribe);
    if ($('#liveTargetLabel')) $('#liveTargetLabel').textContent = '目标语言';
  };
  $('#liveMode').onchange = syncLiveTarget;
  $('#liveBilingual').onchange = syncLiveTarget;
  syncLiveTarget();
  liveStartPolling();
}
function liveOverlayView() {
  document.body.classList.add('live-overlay-page');
  document.body.innerHTML = '<div id="liveOverlay" class="live-overlay"><div class="live-overlay-head">实时字幕</div><div id="liveOverlayBody" class="live-overlay-body"><div class="live-overlay-empty">等待声音…</div></div></div>';
  state.live = { lastId: 0, timer: null };
  api('/api/settings').then(s => { state.settings = s; }).catch(() => {});
  const poll = async () => {
    try {
      const d = await api('/api/live/state?after=' + (state.live.lastId || 0));
      const body = $('#liveOverlayBody');
      if (!body) return;
      (d.captions || []).forEach(c => {
        state.live.lastId = Math.max(state.live.lastId, Number(c.id) || 0);
        body.insertAdjacentHTML('beforeend', liveCaptionHtml(c, true));
      });
      while (body.children.length > 6) body.removeChild(body.firstElementChild);
      body.scrollTop = body.scrollHeight;
      if (!d.running && !d.captions?.length) {
        body.innerHTML = '<div class="live-overlay-empty">等待开始实时字幕…</div>';
      }
    } catch (e) {}
  };
  state.live.timer = setInterval(poll, 700);
  poll();
}

const FALLBACK_FONTS = ['Microsoft YaHei', 'Microsoft JhengHei', 'SimHei', 'SimSun',
  'KaiTi', 'FangSong', 'DengXian', 'Arial', 'Segoe UI', 'Tahoma', 'Verdana',
  'Times New Roman', 'Georgia', 'Consolas'];

function fontCombo(id, value, placeholder) {
  const fonts = (state.fonts && state.fonts.length) ? state.fonts : FALLBACK_FONTS;
  const cur = String(value || '');
  return `<div class="font-combo" data-font-root="${id}">
    <input class="input" id="${id}" list="fontNames" value="${esc(cur)}" placeholder="${esc(placeholder || '可输入或选择字体')}">
    <button class="input font-pick font-toggle" type="button" data-font-toggle="${id}" title="从系统字体中选择">
      <span class="font-toggle-label" style="font-family:'${esc(cur || 'Microsoft YaHei')}'">${esc(cur || '选择字体…')}</span>
      <span class="font-caret">▾</span>
    </button>
    <div class="font-menu hidden" data-font-menu="${id}">
      ${fonts.map(f => `<button type="button" class="font-option" data-font-value="${esc(f)}" style="font-family:'${esc(f)}'">${esc(f)}</button>`).join('')}
    </div>
  </div>`;
}

function colorCombo(id, value, placeholder) {
  const cur = String(value || '#FFFFFF');
  return `<div class="color-combo">
    <input class="input" id="${id}" value="${esc(cur)}" placeholder="${esc(placeholder || '#FFFFFF')}">
    <input type="color" class="color-pick" data-color-for="${id}" value="${esc(cur)}" title="打开调色板">
  </div>`;
}

function bindFontColorCombos(root) {
  const box = root || document;
  box.querySelectorAll('[data-font-toggle]').forEach(btn => {
    const id = btn.dataset.fontToggle;
    const inp = document.getElementById(id);
    const menu = box.querySelector(`[data-font-menu="${id}"]`);
    if (!inp || !menu) return;
    const label = btn.querySelector('.font-toggle-label');
    const syncLabel = () => {
      const v = inp.value.trim();
      if (label) {
        label.textContent = v || '选择字体…';
        label.style.fontFamily = `'${v || 'Microsoft YaHei'}'`;
      }
    };
    btn.onclick = (e) => {
      e.stopPropagation();
      document.querySelectorAll('.font-menu').forEach(m => {
        if (m !== menu) m.classList.add('hidden');
      });
      menu.classList.toggle('hidden');
    };
    menu.querySelectorAll('[data-font-value]').forEach(opt => {
      opt.onclick = (e) => {
        e.stopPropagation();
        inp.value = opt.dataset.fontValue || '';
        inp.dispatchEvent(new Event('input', { bubbles: true }));
        menu.classList.add('hidden');
        syncLabel();
      };
    });
    inp.addEventListener('input', syncLabel);
    syncLabel();
  });
  if (!window.__fontMenuOutsideBound) {
    window.__fontMenuOutsideBound = true;
    document.addEventListener('click', (e) => {
      if (e.target.closest && e.target.closest('.font-combo')) return;
      document.querySelectorAll('.font-menu').forEach(m => m.classList.add('hidden'));
    });
  }
  box.querySelectorAll('[data-color-for]').forEach(pick => {
    const inp = document.getElementById(pick.dataset.colorFor);
    if (!inp) return;
    pick.oninput = () => {
      inp.value = pick.value;
      inp.dispatchEvent(new Event('input', { bubbles: true }));
    };
    inp.addEventListener('input', () => {
      const v = String(inp.value || '').trim();
      if (/^#[0-9a-fA-F]{6}$/.test(v)) pick.value = v;
    });
  });
}

function settingsScopeTabs(scope) {
  return `<div class="settings-scope">
    <button class="scope-card ${scope === 'live' ? 'active' : ''}" data-scope="live">
      <span class="scope-icon">🎧</span><b>实时字幕配置</b>
      <small>实时识别 / 实时翻译 / 字幕字体</small>
    </button>
    <button class="scope-card ${scope === 'project' ? 'active' : ''}" data-scope="project">
      <span class="scope-icon">🎬</span><b>视频项目配置</b>
      <small>项目识别 / 项目翻译 / 导出</small>
    </button>
  </div>`;
}

const LIVE_ASR_ENGINES = [
  ['auto', '自动（按源语言/质量选择）'],
  ['whisper', 'Whisper（推荐，支持 GPU）'],
  ['sensevoice', 'SenseVoice（中文/英/日/韩/粤）'],
  ['fireredasr2', 'FireRedASR2（中/英，最准，CPU）'],
  ['dolphin', 'Dolphin（多语种/方言，CPU）'],
  ['moss', 'MOSS（内置运行时，下载模型后使用）'],
  ['external', '外部 ASR（自定义 runner）'],
];
const LIVE_WHISPER_MODELS = [
  ['large-v3-turbo', 'Whisper large-v3-turbo（推荐）'],
  ['large-v3', 'Whisper large-v3（最准，较慢）'],
  ['medium', 'Whisper medium'],
  ['small', 'Whisper small'],
  ['base', 'Whisper base'],
  ['tiny', 'Whisper tiny'],
];
const LIVE_TRANSLATORS = [
  ['auto', '自动（有 Key 用大模型 / 本机 Ollama / 免费接口）'],
  ['mymemory', '免费公共接口（MyMemory / Google / Bing）'],
  ['google_free', 'Google 免费（无需 Key）'],
  ['microsoft_free', '微软免费（无需 Key）'],
  ['deepseek', 'DeepSeek（OpenAI 兼容）'],
  ['openai', 'OpenAI 兼容接口'],
  ['ollama', '本地 Ollama'],
  ['doubao', '豆包'],
  ['qwen', '通义千问'],
  ['gemini', 'Gemini'],
  ['baidu', '百度翻译'],
  ['tencent', '腾讯云翻译'],
  ['aliyun', '阿里云翻译'],
  ['deepl', 'DeepL'],
  ['azure', 'Azure 翻译'],
  ['external', '外部翻译模型（自定义 runner）'],
];
const LIVE_STYLE_PRESETS = {
  game: {
    label: '游戏直播',
    asr: '游戏直播。角色名、技能名、装备名、地图名按术语表；保留英文原名，不要音译。',
    tr: '这是游戏直播。译文口语化、短句、有节奏；角色名和技能名保留英文原名或术语表译名；不要书面腔，不要漏掉技能和装备信息。',
  },
  esports: {
    label: '赛事解说',
    asr: '赛事解说。选手 ID、战队名、英雄/地图/装备名保留英文；语速快，注意数字和比分。',
    tr: '这是赛事解说。译文简洁、有节奏，适合快速阅读；选手 ID、战队名、英雄/地图名保留英文；比分、时间、经济差必须准确。',
  },
  commerce: {
    label: '带货直播',
    asr: '带货直播。商品名、价格、数量、优惠、尺码、颜色要准确；保留品牌名。',
    tr: '这是带货直播。译文口语化、有促单节奏；价格、数量、优惠、尺码、颜色必须准确；品牌名保留英文；不要夸张或添加原文没有的承诺。',
  },
  meeting: {
    label: '会议 / 课程',
    asr: '会议或课程。专业术语、数字、结论要准确；人名和公司名保留原文。',
    tr: '这是会议/课程。译文准确、清楚，长句拆短；专业术语统一；数字、结论、行动项不能漏；不要口语化过度。',
  },
  chat: {
    label: '聊天 / 娱乐',
    asr: '聊天直播。保留语气词、笑声和口头禅；人名和梗尽量保留。',
    tr: '这是聊天/娱乐直播。译文口语化、轻松，保留语气和梗；不要过度正式；不要解释原文没有的内容。',
  },
};
function liveFontStyle(kind, big) {
  const sub = ((state.settings || {}).live || {}).subtitle || {};
  const isSrc = kind === 'src';
  const font = isSrc ? (sub.src_font || 'Microsoft YaHei') : (sub.dst_font || 'Microsoft YaHei');
  let size = Number(isSrc ? (sub.src_size || 20) : (sub.dst_size || 38));
  if (!Number.isFinite(size) || size < 8) size = isSrc ? 20 : 38;
  if (big) size = Math.round(size * 1.0);
  const color = (isSrc ? sub.src_color : sub.dst_color) || (isSrc ? '#B9C5DB' : '#FFFFFF');
  const outline = Number(isSrc ? sub.src_outline : sub.dst_outline) || 0;
  const bold = !!(isSrc ? sub.src_bold : sub.dst_bold);
  const italic = !!(isSrc ? sub.src_italic : sub.dst_italic);
  const shadow = outline > 0 ? `text-shadow:0 0 ${outline}px rgba(0,0,0,.95);` : '';
  return `font-family:${esc(font)};font-size:${size}px;color:${esc(color)};${shadow}font-weight:${bold ? 700 : 500};font-style:${italic ? 'italic' : 'normal'};line-height:1.32;`;
}
function liveProviderNote(provider) {
  switch (provider) {
    case 'auto': return '自动：有 API Key 优先大模型；否则本机 Ollama；最后免费接口。';
    case 'mymemory': return '免费公共接口：逐句机翻，可能限流/漏条；不认提示词和 Skill；只发送字幕文字。';
    case 'google_free': return 'Google 免费网页接口：无需 Key；国内网络可能需要代理，失败会自动回退微软。';
    case 'microsoft_free': return '微软免费翻译：无需 Key；通常国内可直连，失败会回退 Google。';
    case 'ollama': return '本地 Ollama：不联网，占内存；提示词和 Skill 生效。';
    case 'baidu':
    case 'tencent':
    case 'aliyun':
    case 'deepl':
    case 'azure': return '云翻译：逐句机翻，通常不认提示词和 Skill；只发送字幕文字，按服务商计费。';
    case 'openai':
    case 'deepseek':
    case 'doubao':
    case 'qwen':
    case 'gemini': return '大模型接口：提示词和 Skill 生效；只发送字幕文字，按服务商计费。';
    case 'external': return '外部翻译模型：调用你配置的 runner；不下载模型，延迟取决于你的实现。';
    default: return '';
  }
}
function liveSettingsView() {
  stopJobPoll();
  state.settingsScope = 'live';
  const s = state.settings || {};
  const live = s.live || {};
  const a = live.asr || {};
  const tr = live.translate || {};
  const sub = live.subtitle || {};
  const engine = a.engine || 'whisper';
  const model = a.model || 'large-v3-turbo';
  const device = a.device || 'auto';
  const provider = tr.provider || 'mymemory';
  const page = `
    <div class="page" style="max-width:920px">
      ${settingsScopeTabs('live')}
      <div class="card live-settings-card">
        <div class="settings-section-head">
          <div><h2>实时字幕配置</h2><div class="muted">这里的识别、翻译和字体只影响实时字幕，不会改动视频项目设置。</div></div>
          <button class="btn primary" id="liveCfgSave">保存实时配置</button>
        </div>

        <div class="settings-subhead" id="liveSecAsr">语音识别</div>
        <div class="row2">
          <div class="field"><label>识别方式</label>
            <select class="input" id="liveCfgEngine">${LIVE_ASR_ENGINES.map(([v,n]) => `<option value="${v}" ${v===engine?'selected':''}>${n}</option>`).join('')}</select>
            <div class="hint">自动：源语言中文/英文 → FireRedASR2（最准），其他语言 → Dolphin；
              源语言“自动”时 → Whisper 多语言。中文要最准请把源语言选“中文”。</div>
          </div>
          <div class="field"><label>Whisper 模型</label>
            <select class="input" id="liveCfgModel">${LIVE_WHISPER_MODELS.map(([v,n]) => `<option value="${v}" ${v===model?'selected':''}>${n}</option>`).join('')}</select>
          </div>
        </div>
        <div class="row2">
          <div class="field"><label>Whisper 设备</label>
            <select class="input" id="liveCfgDevice">
              <option value="auto" ${device==='auto'?'selected':''}>自动（优先 GPU）</option>
              <option value="cuda" ${device==='cuda'?'selected':''}>GPU / CUDA</option>
              <option value="cpu" ${device==='cpu'?'selected':''}>CPU</option>
            </select>
          </div>
          <div class="field"><label>每段最长（秒）</label>
            <input class="input" id="liveCfgSegment" type="number" min="2" max="10" step="0.5" value="${Number(a.segment_secs || 3)}">
            <div class="hint">越大越准、延迟越高；中文高质量可调到 5–6 秒。</div>
          </div>
        </div>

        <div class="field" id="liveMossCfg" style="${['moss','external'].includes(a.engine) ? '' : 'display:none'}">
          <div class="card" style="padding:10px 12px;background:#f8fbff">
            <b style="font-size:12px">MOSS / 外部 ASR（实时，MOSS 不推荐）</b>
            <div class="hint" style="margin:4px 0 8px">内置 MOSS 下载模型后可直接用，路径可留空。
              实时场景每个片段都会启动一次 runner，MOSS 延迟会很高，建议只在整段视频里用。</div>
            <div class="row2">
              <div class="field" style="margin-top:0"><label>Python</label>
                <input class="input" id="liveCfgMossPython" value="${esc(a.moss_python || '')}" placeholder="D:\\moss-env\\python.exe"></div>
              <div class="field" style="margin-top:0"><label>runner 脚本</label>
                <input class="input" id="liveCfgMossRunner" value="${esc(a.moss_runner || '')}" placeholder="D:\\moss\\run_moss.py"></div>
            </div>
            <div class="row2">
              <div class="field" style="margin-top:6px"><label>模型目录 / ID</label>
                <input class="input" id="liveCfgMossModel" value="${esc(a.moss_model || '')}" placeholder="可选"></div>
              <div class="field" style="margin-top:6px"><label>设备</label>
                <select class="input" id="liveCfgMossDevice">
                  <option value="auto" ${(a.moss_device || 'auto') === 'auto' ? 'selected' : ''}>自动</option>
                  <option value="cuda" ${a.moss_device === 'cuda' ? 'selected' : ''}>CUDA</option>
                  <option value="cpu" ${a.moss_device === 'cpu' ? 'selected' : ''}>CPU</option>
                </select></div>
            </div>
          </div>
        </div>

        <div class="settings-subhead" id="liveSecAsrPrompt">识别提示词 / Skill</div>
        <div class="field">
          <label>识别提示词</label>
          <textarea class="input" id="liveCfgAsrPrompt" rows="3"
            placeholder="例如：这是游戏直播，保留游戏角色名和技能名；术语按术语表。">${esc(a.prompt || '')}</textarea>
          <div class="hint">Whisper 会把它作为 initial_prompt；FireRed/SenseVoice 可能忽略。
            Skill 内容会追加在提示词后面。</div>
        </div>
        <div class="field">
          <label>识别 Skill</label>
          <div class="flex" style="gap:8px;align-items:center">
            <select class="input" id="liveCfgAsrSkill" style="flex:1">${skillOptions(a.skill || '', false, 'asr')}</select>
            <button class="btn sm" id="liveManageSkills">管理 Skill…</button>
          </div>
          <div class="hint">只显示类型为「识别」的 Skill。</div>
        </div>

        <div class="settings-subhead" id="liveSecTranslate">实时翻译</div>
        <div class="row2">
          <div class="field"><label>翻译方式</label>
            <select class="input" id="liveCfgProvider">${LIVE_TRANSLATORS.map(([v,n]) => `<option value="${v}" ${v===provider?'selected':''}>${n}</option>`).join('')}</select>
            <div class="hint">免费接口需要联网；DeepSeek/OpenAI 需要 Key；Ollama 可本地离线。</div>
            <div class="hint" id="liveProviderNote">${esc(liveProviderNote(provider))}</div>
          </div>
          <div class="field"><label>模型名</label>
            <input class="input" id="liveCfgModelName" value="${esc(tr.model || '')}" placeholder="deepseek-chat / qwen2.5:7b">
          </div>
        </div>
        <div class="row2">
          <div class="field"><label>接口地址</label>
            <input class="input" id="liveCfgBase" value="${esc(tr.base_url || '')}" placeholder="https://api.deepseek.com/v1">
          </div>
          <div class="field"><label>API Key</label>
            <input class="input" id="liveCfgKey" type="password" value="${esc(tr.api_key || '')}" placeholder="本地 Ollama 可留空">
          </div>
        </div>

        <div class="field" id="liveExternalTrCfg" style="${provider === 'external' ? '' : 'display:none'}">
          <div class="card" style="padding:10px 12px;background:#f8fbff">
            <b style="font-size:12px">外部翻译模型（实时）</b>
            <div class="hint" style="margin:4px 0 8px">不会下载模型；每个实时片段会调用一次 runner，延迟会更高。</div>
            <div class="row2">
              <div class="field" style="margin-top:0"><label>Python</label>
                <input class="input" id="liveCfgExtPython" value="${esc(tr.external_python || '')}" placeholder="D:\\moss-env\\python.exe"></div>
              <div class="field" style="margin-top:0"><label>runner 脚本</label>
                <input class="input" id="liveCfgExtRunner" value="${esc(tr.external_runner || '')}" placeholder="D:\\models\\run_translate.py"></div>
            </div>
            <div class="field" style="margin-top:6px"><label>模型目录 / ID</label>
              <input class="input" id="liveCfgExtModel" value="${esc(tr.external_model || '')}" placeholder="可选"></div>
          </div>
        </div>

        <div class="settings-subhead" id="liveSecTrPrompt">翻译提示词 / Skill</div>
        <div class="field">
          <label>翻译提示词</label>
          <textarea class="input" id="liveCfgTrPrompt" rows="3"
            placeholder="例如：这是游戏直播，译文口语化、短句；角色名保留英文；不要书面腔。">${esc(tr.prompt || '')}</textarea>
          <div class="hint">大模型 / Ollama 生效；免费公共接口和云厂商逐句机翻通常不认提示词。
            Skill 内容会追加在提示词后面。</div>
        </div>
        <div class="field">
          <label>翻译 Skill</label>
          <select class="input" id="liveCfgTrSkill">${skillOptions(tr.skill || '', false)}</select>
          <div class="hint">只显示类型为「翻译」的 Skill；可在上方「管理 Skill…」里新建。</div>
        </div>

        <div class="settings-subhead" id="liveSecStyle">直播风格模板</div>
        <div class="row2">
          <div class="field"><label>直播类型</label>
            <select class="input" id="liveCfgPreset">
              <option value="">自定义 / 不改提示词</option>
              ${Object.entries(LIVE_STYLE_PRESETS).map(([k, v]) => `<option value="${k}">${v.label}</option>`).join('')}
            </select>
          </div>
          <div class="field"><label>一键填入</label>
            <div class="flex" style="gap:8px;flex-wrap:wrap">
              <button class="btn sm" id="liveApplyPreset">填入翻译提示词</button>
              <button class="btn sm" id="liveApplyPresetBoth">识别 + 翻译都填</button>
            </div>
          </div>
        </div>
        <div class="hint">模板只是把文字填进提示词，不会覆盖 Skill；已有提示词时会先确认。</div>

        <div class="settings-subhead" id="liveSecSubtitle">双语字幕样式</div>
        <div class="row2">
          <div class="field"><label>原文 / 转录字体</label>
            ${fontCombo('liveCfgSrcFont', sub.src_font || 'Microsoft YaHei', '原文/转录字体')}
          </div>
          <div class="field"><label>译文 / 翻译字体</label>
            ${fontCombo('liveCfgDstFont', sub.dst_font || 'Microsoft YaHei', '译文/翻译字体')}
          </div>
        </div>
        <div class="row3">
          <div class="field"><label>原文字号</label><input class="input" id="liveCfgSrcSize" type="number" min="8" max="120" value="${Number(sub.src_size || 20)}"></div>
          <div class="field"><label>原文颜色</label>${colorCombo('liveCfgSrcColor', sub.src_color || '#B9C5DB')}</div>
          <div class="field"><label>原文描边</label><input class="input" id="liveCfgSrcOutline" type="number" min="0" max="8" value="${Number(sub.src_outline || 0)}"></div>
        </div>
        <div class="row3">
          <div class="field"><label>译文字号</label><input class="input" id="liveCfgDstSize" type="number" min="8" max="120" value="${Number(sub.dst_size || 38)}"></div>
          <div class="field"><label>译文颜色</label>${colorCombo('liveCfgDstColor', sub.dst_color || '#FFFFFF')}</div>
          <div class="field"><label>译文描边</label><input class="input" id="liveCfgDstOutline" type="number" min="0" max="8" value="${Number(sub.dst_outline || 0)}"></div>
        </div>
        <div class="flex" style="gap:18px;flex-wrap:wrap">
          <label class="flex" style="gap:7px"><input type="checkbox" id="liveCfgBilingual" ${sub.bilingual !== false ? 'checked' : ''}> 默认显示双语</label>
          <label class="flex" style="gap:7px"><input type="checkbox" id="liveCfgSrcBold" ${sub.src_bold ? 'checked' : ''}> 原文加粗</label>
          <label class="flex" style="gap:7px"><input type="checkbox" id="liveCfgDstBold" ${sub.dst_bold ? 'checked' : ''}> 译文加粗</label>
          <label class="flex" style="gap:7px"><input type="checkbox" id="liveCfgSrcItalic" ${sub.src_italic ? 'checked' : ''}> 原文斜体</label>
          <label class="flex" style="gap:7px"><input type="checkbox" id="liveCfgDstItalic" ${sub.dst_italic ? 'checked' : ''}> 译文斜体</label>
        </div>
        <div class="settings-subhead">屏幕字幕窗口</div>
        <div class="row3">
          <div class="field"><label>窗口位置</label>
            <select class="input" id="liveCfgOverlayPos">
              <option value="bottom" ${(sub.overlay_position || 'bottom') === 'bottom' ? 'selected' : ''}>屏幕底部</option>
              <option value="top" ${sub.overlay_position === 'top' ? 'selected' : ''}>屏幕顶部</option>
            </select>
          </div>
          <div class="field"><label>背景不透明度（0–1，0 = 只显示文字）</label>
            <input class="input" id="liveCfgOpacity" type="number" min="0" max="1" step="0.05" value="${Number(sub.overlay_opacity ?? 0.82)}">
          </div>
          <div class="field"><label>对齐</label>
            <select class="input" id="liveCfgAlign">
              <option value="center" ${(sub.overlay_align || 'center') === 'center' ? 'selected' : ''}>居中</option>
              <option value="left" ${sub.overlay_align === 'left' ? 'selected' : ''}>左对齐</option>
              <option value="right" ${sub.overlay_align === 'right' ? 'selected' : ''}>右对齐</option>
            </select>
          </div>
        </div>
        <div class="row2">
          <div class="field"><label>行间距（px）</label>
            <input class="input" id="liveCfgLineGap" type="number" min="0" max="40" value="${Number(sub.line_gap || 6)}">
          </div>
        </div>
        <div class="live-preview" style="margin-top:16px">
          <div class="live-preview-label">样式预览</div>
          <div class="live-preview-line"><span id="livePreviewSrc">原文示例 Original text</span></div>
          <div class="live-preview-line"><span id="livePreviewDst">译文示例 繁體中文</span></div>
        </div>
        <div class="hint" style="margin-top:10px">实时字幕的识别和翻译配置独立于视频项目；视频项目继续使用「视频项目配置」里的设置。</div>
      </div>
    </div>`;
  main().innerHTML = page;
  bindFontColorCombos();
  scrollSettingsFocus();
  $$('.scope-card').forEach(btn => {
    btn.onclick = () => { state.settingsScope = btn.dataset.scope; settingsView(); };
  });
  if ($('#liveManageSkills')) $('#liveManageSkills').onclick = async () => {
    await loadSkills();
    skillsDialog();
  };
  const syncProviderNote = () => {
    const note = $('#liveProviderNote');
    if (note) note.textContent = liveProviderNote($('#liveCfgProvider').value);
    const ext = $('#liveExternalTrCfg');
    if (ext) ext.style.display = $('#liveCfgProvider').value === 'external' ? '' : 'none';
  };
  if ($('#liveCfgProvider')) $('#liveCfgProvider').onchange = syncProviderNote;
  const syncLiveAsrCfg = () => {
    const box = $('#liveMossCfg');
    if (box) box.style.display = ['moss', 'external'].includes($('#liveCfgEngine').value) ? '' : 'none';
  };
  if ($('#liveCfgEngine')) $('#liveCfgEngine').onchange = syncLiveAsrCfg;
  syncLiveAsrCfg();
  syncProviderNote();
  const applyPreset = (both) => {
    const key = $('#liveCfgPreset').value;
    const p = LIVE_STYLE_PRESETS[key];
    if (!p) return toast('请先选择直播类型');
    const trEl = $('#liveCfgTrPrompt');
    const asrEl = $('#liveCfgAsrPrompt');
    if ((trEl.value.trim() || (both && asrEl.value.trim())) &&
        !confirm('会覆盖当前的提示词，继续吗？')) return;
    trEl.value = p.tr;
    trEl.dispatchEvent(new Event('input', { bubbles: true }));
    if (both) {
      asrEl.value = p.asr;
      asrEl.dispatchEvent(new Event('input', { bubbles: true }));
    }
    toast(both ? '已填入识别和翻译提示词' : '已填入翻译提示词');
  };
  if ($('#liveApplyPreset')) $('#liveApplyPreset').onclick = () => applyPreset(false);
  if ($('#liveApplyPresetBoth')) $('#liveApplyPresetBoth').onclick = () => applyPreset(true);
  const bindPreview = () => {
    const sublive = ((state.settings || {}).live || {}).subtitle || {};
    // 临时把当前表单值映射给预览
    const vals = {
      src_font: $('#liveCfgSrcFont').value, src_size: +$('#liveCfgSrcSize').value || 20,
      src_color: $('#liveCfgSrcColor').value, src_outline: +$('#liveCfgSrcOutline').value || 0,
      src_bold: $('#liveCfgSrcBold').checked,
      src_italic: $('#liveCfgSrcItalic').checked,
      dst_font: $('#liveCfgDstFont').value, dst_size: +$('#liveCfgDstSize').value || 38,
      dst_color: $('#liveCfgDstColor').value, dst_outline: +$('#liveCfgDstOutline').value || 0,
      dst_bold: $('#liveCfgDstBold').checked,
      dst_italic: $('#liveCfgDstItalic').checked,
    };
    const old = state.settings.live = state.settings.live || {};
    state.settings.live.subtitle = vals;
    $('#livePreviewSrc').style.cssText = liveFontStyle('src', false);
    $('#livePreviewDst').style.cssText = liveFontStyle('dst', false);
    state.settings.live.subtitle = Object.assign({}, sublive, vals);
  };
  ['liveCfgSrcFont','liveCfgSrcSize','liveCfgSrcColor','liveCfgSrcOutline','liveCfgSrcBold','liveCfgSrcItalic',
   'liveCfgDstFont','liveCfgDstSize','liveCfgDstColor','liveCfgDstOutline','liveCfgDstBold','liveCfgDstItalic',
   'liveCfgEngine'].forEach(id => {
    const el = $('#' + id); if (el) el.oninput = bindPreview;
    if (el) el.onchange = bindPreview;
  });
  bindPreview();
  const providerDefaults = {
    ollama: ['http://127.0.0.1:11434/v1', 'qwen2.5:7b'],
    deepseek: ['https://api.deepseek.com/v1', 'deepseek-chat'],
    openai: ['https://api.openai.com/v1', 'gpt-4o-mini'],
    doubao: ['https://ark.cn-beijing.volces.com/api/v3', ''],
    qwen: ['https://dashscope.aliyuncs.com/compatible-mode/v1', 'qwen-plus'],
    gemini: ['https://generativelanguage.googleapis.com/v1beta/openai/', 'gemini-2.0-flash'],
  };
  $('#liveCfgProvider').onchange = () => {
    const p = $('#liveCfgProvider').value;
    const def = providerDefaults[p];
    if (def) {
      $('#liveCfgBase').value = def[0];
      if (def[1]) $('#liveCfgModelName').value = def[1];
    }
    syncProviderNote();
  };
  // liveCfgEngine 的 onchange 在预览绑定循环里被赋成 bindPreview，
  // 这里补回 MOSS/外部 ASR 配置区切换，避免两个 onchange 互相覆盖。
  if ($('#liveCfgEngine')) {
    const _prevEngineChange = $('#liveCfgEngine').onchange;
    $('#liveCfgEngine').onchange = () => {
      syncLiveAsrCfg();
      if (_prevEngineChange) _prevEngineChange();
    };
  }
  $('#liveCfgSave').onclick = async () => {
    try {
      const asr = {
        engine: $('#liveCfgEngine').value,
        model: $('#liveCfgModel').value,
        device: $('#liveCfgDevice').value,
        compute_type: 'auto',
        segment_secs: Math.max(2, Math.min(10, +$('#liveCfgSegment').value || 3)),
        prompt: $('#liveCfgAsrPrompt').value.trim(),
        skill: $('#liveCfgAsrSkill').value || '',
        moss_python: (($('#liveCfgMossPython') || {}).value || '').trim(),
        moss_runner: (($('#liveCfgMossRunner') || {}).value || '').trim(),
        moss_model: (($('#liveCfgMossModel') || {}).value || '').trim(),
        moss_device: (($('#liveCfgMossDevice') || {}).value || 'auto'),
      };
      const tr = {
        provider: $('#liveCfgProvider').value,
        base_url: $('#liveCfgBase').value.trim(),
        api_key: $('#liveCfgKey').value,
        model: $('#liveCfgModelName').value.trim(),
        prompt: $('#liveCfgTrPrompt').value.trim(),
        skill: $('#liveCfgTrSkill').value || '',
        external_python: (($('#liveCfgExtPython') || {}).value || '').trim(),
        external_runner: (($('#liveCfgExtRunner') || {}).value || '').trim(),
        external_model: (($('#liveCfgExtModel') || {}).value || '').trim(),
      };
      const subtitle = {
        bilingual: $('#liveCfgBilingual').checked,
        src_font: $('#liveCfgSrcFont').value.trim() || 'Microsoft YaHei',
        src_size: +$('#liveCfgSrcSize').value || 20,
        src_color: $('#liveCfgSrcColor').value,
        src_outline: +$('#liveCfgSrcOutline').value || 0,
        src_bold: $('#liveCfgSrcBold').checked,
        src_italic: $('#liveCfgSrcItalic').checked,
        dst_font: $('#liveCfgDstFont').value.trim() || 'Microsoft YaHei',
        dst_size: +$('#liveCfgDstSize').value || 38,
        dst_color: $('#liveCfgDstColor').value,
        dst_outline: +$('#liveCfgDstOutline').value || 0,
        dst_bold: $('#liveCfgDstBold').checked,
        dst_italic: $('#liveCfgDstItalic').checked,
        overlay_position: $('#liveCfgOverlayPos').value,
        overlay_opacity: Math.max(0, Math.min(1, +$('#liveCfgOpacity').value || 0)),
        overlay_align: $('#liveCfgAlign').value,
        line_gap: Math.max(0, Math.min(40, +$('#liveCfgLineGap').value || 0)),
      };
      const r = await api('/api/settings', { method: 'POST', body: JSON.stringify({ live: { asr, translate: tr, subtitle } }) });
      state.settings = r.settings || r || state.settings;
      toast('实时字幕配置已保存');
      liveSettingsView();
    } catch (e) { toast(e.message, 5000); }
  };
}

function settingsView() {
  stopJobPoll();
  if ((state.settingsScope || 'project') === 'live') {
    liveSettingsView();
    return;
  }
  const s = state.settings || {};
  const tr = s.translate || {}, asr = s.asr || {}, sub = s.subtitle || {}, vis = s.vision || {};
  clearInterval(state.ttsTimer);
  state.ttsTimer = null;
  const QUALITY_MAP = { fast: 'small', standard: 'large-v3-turbo', high: 'large-v3' };
  const qsel = Object.keys(QUALITY_MAP).find(k => QUALITY_MAP[k] === asr.model) || 'custom';
  main().innerHTML = `
    <div class="page" style="max-width:760px">
      ${settingsScopeTabs('project')}
      <div class="card" style="padding:26px 28px">
        <div class="section-title" id="secTranslate">翻译服务</div>
        <div class="form" style="margin-top:14px">
          <div class="field">
            <label>服务类型</label>
            <select class="input" id="sProvider">
              <option value="auto">自动（有 Key 用大模型 / 本机 Ollama / 免费接口）</option>
              <option value="openai">大模型接口（DeepSeek / 硅基流动 / OpenAI 兼容）</option>
              <option value="ollama">本地 Ollama</option>
              <option value="mymemory">免费公共接口（MyMemory，无需 Key）</option>
              <option value="google_free">Google 免费（无需 Key，失败回退微软）</option>
              <option value="microsoft_free">微软免费（无需 Key，国内可直连）</option>
              <option value="baidu">百度翻译（AppID + 密钥）</option>
              <option value="youdao">有道翻译（AppKey + AppSecret）</option>
              <option value="tencent">腾讯云翻译（SecretId + SecretKey）</option>
              <option value="aliyun">阿里云翻译（AccessKey）</option>
              <option value="xfyun">讯飞翻译（APPID + APIKey + APISecret）</option>
              <option value="azure">Azure 翻译（Key + Region）</option>
              <option value="google">Google Cloud 翻译（API Key）</option>
              <option value="deepl">DeepL（API Key，免费版以 :fx 结尾）</option>
              <option value="doubao">豆包 / 火山方舟（模型填 Endpoint ID）</option>
              <option value="qwen">通义千问 / DashScope（OpenAI 兼容）</option>
              <option value="gemini">Google Gemini（OpenAI 兼容）</option>
              <option value="deeplx">DeepLX（自建服务，无需 Key）</option>
              <option value="external">外部翻译模型（自定义 runner，不安装）</option>
            </select>
            <div class="hint">推荐 DeepSeek：字幕翻译质量好，价格极低。</div>
            <div class="hint hidden" id="freeWarn" style="color:#b7791f">
              免费接口是逐句机翻：不认翻译提示词、Skill、术语表，也不支持回译自检和润色。
              识别提示词不受影响（那是语音识别那边的事）。
            </div>
            <div class="hint hidden" id="cloudWarn" style="color:#b7791f">
              云厂商机翻逐句翻译，不支持翻译提示词 / Skill / 术语表 / 回译自检；
              需要这些能力请改用大模型接口（DeepSeek / Ollama）。
            </div>
          </div>
          <div class="row2" id="setBaseModel">
            <div class="field"><label>接口地址</label>
              <input class="input" id="sBase" placeholder="https://api.deepseek.com/v1" value="${esc(tr.base_url || '')}">
            </div>
            <div class="field"><label>模型名</label>
              <input class="input" id="sModel" placeholder="deepseek-chat" value="${esc(tr.model || '')}">
            </div>
          </div>
          <div class="field" id="setKeyField"><label>API Key / 密钥</label>
            <input class="input" id="sKey" type="password" placeholder="sk-..." value="${esc(tr.api_key || '')}">
            <div class="hint">只保存在本机 data/settings.json，不会上传。</div>
          </div>
          <div class="field" id="externalTrCfg" style="display:none">
            <div class="card" style="padding:12px 14px;background:#f8fbff">
              <b style="font-size:12.5px">外部翻译模型（只留接口，不安装）</b>
              <div class="hint" style="margin:5px 0 10px">软件不会下载翻译模型。填写你自己的 runner；
                runner 读取 input JSON，输出 translations JSON。</div>
              <div class="row2">
                <div class="field" style="margin-top:0"><label>翻译 Python（可留空）</label>
                  <input class="input" id="sExtPython" value="${esc(tr.external_python || '')}" placeholder="D:\\moss-env\\python.exe"></div>
                <div class="field" style="margin-top:0"><label>runner 脚本</label>
                  <input class="input" id="sExtRunner" value="${esc(tr.external_runner || '')}" placeholder="D:\\models\\run_translate.py"></div>
              </div>
              <div class="field" style="margin-top:8px"><label>模型目录 / ID</label>
                <input class="input" id="sExtModel" value="${esc(tr.external_model || '')}" placeholder="可选，原样传给 --model"></div>
            </div>
          </div>
          <div class="row2 cred" data-cred="baidu">
            <div class="field"><label>百度 AppID</label>
              <input class="input" id="sBdAppId" placeholder="百度翻译开放平台 → 管理控制台" value="${esc(tr.baidu_app_id || '')}"></div>
            <div class="field"><label>百度密钥</label>
              <input class="input" id="sBdSecret" type="password" value="${esc(tr.baidu_secret || '')}"></div>
          </div>
          <div class="row2 cred" data-cred="youdao">
            <div class="field"><label>有道 AppKey</label>
              <input class="input" id="sYdAppKey" placeholder="有道智云 → 文本翻译应用" value="${esc(tr.youdao_app_key || '')}"></div>
            <div class="field"><label>有道 AppSecret</label>
              <input class="input" id="sYdAppSecret" type="password" value="${esc(tr.youdao_app_secret || '')}"></div>
          </div>
          <div class="row2 cred" data-cred="tencent">
            <div class="field"><label>腾讯云 SecretId</label>
              <input class="input" id="sTcSecretId" value="${esc(tr.tencent_secret_id || '')}"></div>
            <div class="field"><label>腾讯云 SecretKey</label>
              <input class="input" id="sTcSecretKey" type="password" value="${esc(tr.tencent_secret_key || '')}"></div>
          </div>
          <div class="field cred" data-cred="tencent"><label>腾讯云地域</label>
            <input class="input" id="sTcRegion" placeholder="ap-guangzhou（默认）" value="${esc(tr.tencent_region || '')}"></div>
          <div class="row2 cred" data-cred="aliyun">
            <div class="field"><label>阿里云 AccessKeyId</label>
              <input class="input" id="sAliAccessId" value="${esc(tr.aliyun_access_key_id || '')}"></div>
            <div class="field"><label>阿里云 AccessKeySecret</label>
              <input class="input" id="sAliAccessSecret" type="password" value="${esc(tr.aliyun_access_key_secret || '')}"></div>
          </div>
          <div class="row2 cred" data-cred="xfyun">
            <div class="field"><label>讯飞 APPID</label>
              <input class="input" id="sXfAppId" value="${esc(tr.xfyun_app_id || '')}"></div>
            <div class="field"><label>讯飞 APIKey</label>
              <input class="input" id="sXfApiKey" value="${esc(tr.xfyun_api_key || '')}"></div>
          </div>
          <div class="field cred" data-cred="xfyun"><label>讯飞 APISecret</label>
            <input class="input" id="sXfApiSecret" type="password" value="${esc(tr.xfyun_api_secret || '')}"></div>
          <div class="field cred" data-cred="azure"><label>Azure 区域</label>
            <input class="input" id="sAzRegion" placeholder="eastasia" value="${esc(tr.azure_region || '')}"></div>
          <div class="flex cred" data-cred="mymemory google_free microsoft_free auto openai ollama baidu youdao tencent aliyun xfyun azure google deepl doubao qwen gemini deeplx" style="margin-top:2px">
            <button class="btn sm" id="sTestTr">测试翻译接口</button>
            <button class="btn sm" id="sAiCfg">AI 助手接口…</button>
            <span class="muted" id="trTestInfo" style="font-size:11.5px"></span>
          </div>
          <div class="field" id="setPromptField">
            <label>翻译要求 / 提示词（可留空）</label>
            <textarea class="input" id="sPrompt" rows="3"
              placeholder="例如：这是医疗剧，术语要专业；译文口语化，不要太书面；人名保留英文。">${esc(tr.prompt || '')}</textarea>
            <div class="hint">会附加到每次翻译请求里，优先级最高；留空则由模型按默认规则翻译。</div>
          </div>
          <div class="field">
            <label class="flex" style="font-size:13px">
              <input type="checkbox" id="sMemory" ${tr.use_memory ? 'checked' : ''}>
              翻译记忆（保存人工修改，后续自动复用）
            </label>
            <div class="hint">开启后，审核页手动改过的译文会被记住；之后翻译遇到完全相同的原文会直接复用，跨项目也生效。默认关闭。</div>
          </div>
          <div class="field" id="setPolishField">
            <label class="flex" style="font-size:13px">
              <input type="checkbox" id="sPolish" ${tr.polish ? 'checked' : ''}>
              翻译后润色（LLM 再过一遍，译文更自然）
            </label>
            <div class="hint">只对 OpenAI/Ollama 大模型接口生效；免费接口不支持。会让翻译变慢，但口语化、连贯性更好。</div>
          </div>
          <div class="field" id="setCheckField" style="margin-top:10px">
            <label>回译自检</label>
            <select class="input" id="sCheck">
              <option value="auto" ${(tr.backcheck || 'auto') === 'auto' ? 'selected' : ''}>自动（本地 Ollama 开，云端接口关）</option>
              <option value="on" ${tr.backcheck === 'on' ? 'selected' : ''}>始终开启（多花一倍 token）</option>
              <option value="off" ${tr.backcheck === 'off' ? 'selected' : ''}>始终关闭</option>
            </select>
            <div class="hint">翻完把译文再译回原文语言、和原句比对，偏差大的条目自动重译。
              本地模型不花钱，建议开；云端接口会多一倍 token 费用。</div>
          </div>
          <div class="field" id="setSkillField" style="margin-top:10px">
            <label>翻译 Skill</label>
            <div class="flex">
              <button class="btn" id="btnSkills">管理翻译 Skill…</button>
            </div>
            <div class="hint">可复用的翻译风格/纪律（短剧口语化、纪录片严谨…）。
              项目默认设置和单个视频设置里都能选。</div>
          </div>
          <div class="field" id="setConcField" style="margin-top:10px">
            <label>翻译并发</label>
            <select class="input" id="sConc">
              <option value="1" ${(tr.concurrency || 2) === 1 ? 'selected' : ''}>1 路（最稳，慢）</option>
              <option value="2" ${(tr.concurrency || 2) === 2 ? 'selected' : ''}>2 路（推荐，约快一倍）</option>
              <option value="3" ${(tr.concurrency || 2) === 3 ? 'selected' : ''}>3 路</option>
              <option value="4" ${(tr.concurrency || 2) === 4 ? 'selected' : ''}>4 路（最快，可能触发接口限流）</option>
            </select>
            <div class="hint">同时发几个翻译请求。只对 OpenAI/Ollama 大模型接口生效；报「限流」时调回 2 路。</div>
          </div>
          <div class="flex" style="margin-top:2px">
            <button class="btn sm" id="sClearMemory">清除翻译记忆</button>
          </div>
        </div>

        <div class="section-title" id="secAsr" style="margin-top:26px">语音识别</div>
        <div class="form" style="margin-top:14px">
          <div class="field">
            <label>识别引擎</label>
            <select class="input" id="sEngine">
              <option value="auto" ${(asr.engine || 'auto') === 'auto' ? 'selected' : ''}>自动（按视频语言和硬件选择，推荐）</option>
              <option value="whisper" ${asr.engine === 'whisper' ? 'selected' : ''}>Whisper（通用，多语言）</option>
              <option value="sensevoice" ${asr.engine === 'sensevoice' ? 'selected' : ''}>SenseVoice（中文更准，中英日韩粤）</option>
              <option value="fireredasr2" ${asr.engine === 'fireredasr2' ? 'selected' : ''}>FireRedASR2（中/英/粤，质量最好，约 1.2GB）</option>
              <option value="dolphin" ${asr.engine === 'dolphin' ? 'selected' : ''}>Dolphin（多语种/方言，约 100MB）</option>
              <option value="moss" ${asr.engine === 'moss' ? 'selected' : ''}>MOSS（内置运行时，下载模型后使用）</option>
              <option value="external" ${asr.engine === 'external' ? 'selected' : ''}>外部 ASR（自定义 runner，不下载）</option>
            </select>
            <div class="hint">自动：先快速检测视频语言，再按硬件挑最合适的模型
              （有显卡用 Whisper turbo；没显卡时中文用 SenseVoice，质量优先可上 FireRedASR2）。
              FireRedASR2 目前只有 CPU 版（sherpa 官方 2.x 未提供 CUDA 构建），约 1~2 倍速；
 Dolphin 面向多语种/方言，英文很弱；这两个引擎的标点由标点模型（281MB）补上。</div>
          </div>
          <div class="field" id="mossCfg" style="${['moss','external'].includes(asr.engine) ? '' : 'display:none'}">
            <div class="card" style="padding:12px 14px;background:#f8fbff">
              <b style="font-size:12.5px">MOSS / 外部 ASR 引擎</b>
              <div class="hint" style="margin:4px 0 8px">内置 MOSS：先在模型管理点「下载 MOSS」，下载完直接选 MOSS 即可；
                运行时已内置，下面的路径可以留空。只有接自己的外部 runner 时才需要填写。</div>
              <div class="hint" style="margin:5px 0 10px">本软件不会下载 MOSS。你自己准备一个
                runner 脚本；脚本接收 WAV，输出约定的 JSON（segments/start/end/text/speaker/words）。</div>
              <div class="row2">
                <div class="field" style="margin-top:0"><label>MOSS Python（可留空）</label>
                  <input class="input" id="sMossPython" value="${esc(asr.moss_python || '')}" placeholder="D:\\moss-env\\python.exe"></div>
                <div class="field" style="margin-top:0"><label>runner 脚本</label>
                  <input class="input" id="sMossRunner" value="${esc(asr.moss_runner || '')}" placeholder="D:\\moss\\run_moss.py"></div>
              </div>
              <div class="row2">
                <div class="field" style="margin-top:8px"><label>模型目录 / ID</label>
                  <input class="input" id="sMossModel" value="${esc(asr.moss_model || '')}" placeholder="D:\\models\\MOSS-Transcribe-Diarize"></div>
                <div class="field" style="margin-top:8px"><label>设备</label>
                  <select class="input" id="sMossDevice">
                    <option value="auto" ${(asr.moss_device || 'auto') === 'auto' ? 'selected' : ''}>自动</option>
                    <option value="cuda" ${asr.moss_device === 'cuda' ? 'selected' : ''}>CUDA / GPU</option>
                    <option value="cpu" ${asr.moss_device === 'cpu' ? 'selected' : ''}>CPU</option>
                  </select></div>
              </div>
              <div class="hint" style="margin-top:8px">配置好后选择「MOSS」作为识别引擎即可；不需要重启。</div>
            </div>
          </div>
          <div class="field">
            <label>自动策略</label>
            <select class="input" id="sAutoMode">
              <option value="speed" ${(asr.auto_mode || 'speed') === 'speed' ? 'selected' : ''}>速度优先（有显卡用 Whisper；无显卡中文用 SenseVoice）</option>
              <option value="quality" ${asr.auto_mode === 'quality' ? 'selected' : ''}>质量优先（按语言选最佳模型，更准但慢）</option>
            </select>
            <div class="hint">只对「自动」引擎生效；选具体引擎时以你的选择为准。
              质量优先会按语言挑：中/英/粤 → FireRedASR2（已安装时），日/韩/泰/越/阿/印地等
              → Whisper large-v3；未安装时自动回退到已下载的最佳模型。</div>
          </div>
          <div class="row2">
            <div class="field"><label>识别质量</label>
              <select class="input" id="sQuality">
                <option value="fast" ${qsel === 'fast' ? 'selected' : ''}>极速（small，约快 3 倍，准确率略低）</option>
                <option value="standard" ${qsel === 'standard' ? 'selected' : ''}>标准（large-v3-turbo，推荐）</option>
                <option value="high" ${qsel === 'high' ? 'selected' : ''}>高质量（large-v3，最准，需下载 3GB）</option>
                <option value="custom" ${qsel === 'custom' ? 'selected' : ''}>自定义（跟随下方模型）</option>
              </select>
              <div class="hint">换档会同时切换下方模型；有显卡时高质量档也很够用。</div>
            </div>
            <div class="field"><label>模型</label>
              <select class="input" id="sAsr">
                ${['tiny', 'base', 'small', 'medium', 'large-v3', 'large-v3-turbo'].map(k =>
                  `<option value="${k}" ${asr.model === k ? 'selected' : ''}>${k} — ${modelLabel(k)}</option>`).join('')}
              </select>
            </div>
          </div>
          <div class="row2">
            <div class="field"><label>运行设备</label>
              <select class="input" id="sDevice">
                <option value="auto" ${asr.device === 'auto' ? 'selected' : ''}>自动（优先显卡）</option>
                <option value="cuda" ${asr.device === 'cuda' ? 'selected' : ''}>显卡 (CUDA)</option>
                <option value="cpu" ${asr.device === 'cpu' ? 'selected' : ''}>CPU</option>
              </select>
            </div>
            <div class="field"><label>搜索宽度（beam）</label>
              <input class="input" id="sBeam" type="number" min="1" max="10" value="${asr.beam_size ?? 5}">
              <div class="hint">默认 5。难素材（口音、嘈杂、专有名词多）可以调到 8~10，更准但更慢。</div>
            </div>
          </div>
          <div class="field" style="margin-top:10px">
            <label>语音检测（静音过滤）</label>
            <select class="input" id="sVad">
              <option value="auto" ${asr.vad === 'auto' ? 'selected' : ''}>自动（音乐/环境声重时自动关闭）</option>
              <option value="on" ${asr.vad === 'on' ? 'selected' : ''}>始终开启（省时间，但配乐重会漏句）</option>
              <option value="off" ${asr.vad === 'off' ? 'selected' : ''}>始终关闭（影视/演唱会/MV 建议，最全但更慢）</option>
            </select>
            <div class="hint">识别前先判断哪些片段在说话。音乐、动作片、演唱会这类环境声重的片子建议选「始终关闭」，否则很多对白会被当成噪声漏掉。</div>
          </div>
          <div class="field" style="margin-top:10px">
            <label class="flex" style="font-size:13px">
              <input type="checkbox" id="sCorrect" ${asr.correct ? 'checked' : ''}>
              识别后 LLM 校对（纠正同音字/错别字）
            </label>
            <div class="hint">识别完成后用大模型过一遍原文，纠正明显的错别字和听错的词。只对 OpenAI/Ollama 接口生效，会让识别变慢。</div>
          </div>
          <div class="field" style="margin-top:10px">
            <label class="flex" style="font-size:13px">
              <input type="checkbox" id="sRecheck" ${asr.recheck === false ? '' : 'checked'}>
              低置信度片段自动复核（更准，稍慢）
            </label>
            <div class="hint">整片识别完后，把模型「没把握」的句子单独切出来重听一遍（更高的 beam），
              新结果明显更准才替换。20 分钟的片子大约多花几十秒。</div>
          </div>
          <div class="field" style="margin-top:10px">
            <label class="flex" style="font-size:13px">
              <input type="checkbox" id="sDiar" ${asr.diarize === false ? '' : 'checked'}>
              说话人识别（翻译更懂"谁在说话"）
            </label>
            <div class="hint">把不同人的对白分开，翻译时同一个人物的称呼、语气、他/她要保持一致。
              默认关闭；需要在模型管理里显式下载约 43MB 模型后开启，任务不会自动下载。20 分钟片子多花 10~30 秒。</div>
          </div>
          <div class="field" style="margin-top:10px">
            <label class="flex" style="font-size:13px">
              <input type="checkbox" id="sSemantic" ${asr.semantic ? 'checked' : ''}>
              AI 语义断句（按语义合并/拆分，只改断句不改字）
            </label>
            <div class="hint">用当前翻译服务的大模型重排断句：碎片合并、长句拆开、补标点。
              需要 OpenAI/Ollama/豆包/千问/Gemini 这类大模型，云端会多花一点 token；失败自动保留原断句。</div>
          </div>
          <div class="field" style="margin-top:10px">
            <label class="flex" style="font-size:13px">
              <input type="checkbox" id="sScene" ${asr.scenes === false ? '' : 'checked'}>
              镜头检测（同一场景对话更连贯）
            </label>
            <div class="hint">检测画面切换点，翻译时同一场景里的台词会更连贯、不串剧情。
              和语音识别同时进行，基本不额外等待。</div>
          </div>
          <div class="hint" id="modelHint"></div>
          <div class="flex" style="margin-top:2px">
<button class="btn sm" id="sDownloadModel">下载该模型</button>
            <button class="btn sm" id="sBasicModels">下载基础模型（语音+标点+说话人）</button>
          </div>
          <div class="field" style="margin-top:14px">
            <label>模型管理</label>
<div class="hint">安装包已自带 Whisper tiny，可直接试用；其他模型需先下载。先点「下载基础模型」：
              SenseVoice + 标点 + 说话人，约 550MB，能跑通中文/英文基本识别和分轨。
              其他更高级的 ASR、Whisper 版本和 GPU 加速包，按需点下载即可。</div>
            <div id="asrPacks" class="pack-list"></div>
          </div>
          <div class="hint" id="gpuInfo" style="margin-top:10px"></div>
        </div>

        <div class="section-title" style="margin-top:26px">并行处理</div>
        <div class="form" style="margin-top:14px">
          <div class="field">
            <label>同时处理几个项目</label>
            <select class="input" id="sParallel">
              <option value="1">1 个（最省内存）</option>
              <option value="2">2 个（推荐）</option>
              <option value="3">3 个（内存要够大）</option>
            </select>
            <div class="hint">每个任务会各自加载一份语音模型（turbo 约 1.5GB）。排队的项目会显示「排队中」，轮到时自动开始。改动重启后生效。</div>
          </div>
          <div class="field">
            <label class="flex" style="font-size:13px">
              <input type="checkbox" id="sTray" ${(s.app && s.app.tray) === false ? '' : 'checked'}>
              在系统托盘显示图标（关掉窗口后可从托盘重新打开）
            </label>
            <div class="hint">托盘单击图标打开界面，右键菜单也可以打开/退出；退出时如果还有任务在跑会先提示。</div>
          </div>
          <div class="field">
            <label class="flex" style="font-size:13px">
              <input type="checkbox" id="sStaged" ${(s.app && s.app.staged) === false ? '' : 'checked'}>
              分阶段流水线（识别和翻译重叠执行）
            </label>
            <div class="hint">识别完一个视频就先去识别下一个，已识别的同时开始翻译——
              批量处理时总耗时更短。关掉则每个视频「识别→翻译」各自跑完再下一个（更省内存）。</div>
          </div>
        </div>

        ${(state.teamStatus || {}).team_mode ? `
        <div class="section-title" style="margin-top:26px">团队协作</div>
        <div class="form" style="margin-top:14px">
          <div class="hint">所有账号都可以是项目成员：在自己的项目里点
            「其他功能 → 项目成员 / 邀请…」邀请固定账号；项目 PM 管理自己的项目。
            ${state.teamStatus.user ? `你是 <b>${esc(state.teamStatus.user.name)}</b>（${esc(state.teamStatus.user.role_label)}）。` : ''}
          </div>
          <div class="flex" style="flex-wrap:wrap">
            <button class="btn" id="teamLogout">退出登录</button>
          </div>
        </div>

        ${state.teamStatus.user && state.teamStatus.user.is_admin ? `
        <div class="section-title" style="margin-top:26px">用户管理</div>
        <div class="form" style="margin-top:14px">
          <div class="hint">这里管理账号、角色和密码，不是项目协作。项目成员由项目 PM 在自己的项目里邀请。</div>
          <div class="flex"><button class="btn" id="teamMembers">用户管理…</button></div>
        </div>` : ''}` : `
        <div class="section-title" style="margin-top:26px">单机版</div>
        <div class="form" style="margin-top:14px">
          <div class="hint">本版本不需要登录，也没有账号/用户管理；项目、模型和导出数据都保存在本机。</div>
        </div>`}

        <div class="section-title" style="margin-top:26px">访问与安全</div>
        <div class="form" style="margin-top:14px">
          <div class="row2">
            <div class="field">
              <label>监听地址</label>
              <input class="input" id="sHost" value="${esc((s.app && s.app.host) || '127.0.0.1')}" placeholder="127.0.0.1">
            </div>
            <div class="field">
              <label>端口</label>
              <input class="input" id="sPort" type="number" min="0" max="65535"
                     value="${Number((s.app && s.app.port) || 0)}" placeholder="0 = 自动">
            </div>
          </div>
          <div class="hint">单机版不需要登录，也没有账号保护，因此只允许监听本机 127.0.0.1。
            填 0.0.0.0 会在启动时被强制改回；需要局域网多用户请使用团队版。</div>
        </div>

        <div class="section-title" id="secSubtitle" style="margin-top:26px">字幕样式</div>
        <div class="form" style="margin-top:14px">
          <div class="row2">
            <div class="field"><label>中文字体</label>
              ${fontCombo('sCnFont', sub.cn_font || 'Microsoft YaHei', '中文字体')}
            </div>
            <div class="field"><label>西文字体</label>
              ${fontCombo('sLatinFont', sub.latin_font || 'Arial', '西文字体')}
            </div>
          </div>
          <div class="hint">直接输入字体名，或从下拉里选（列出的是系统已安装字体）。中文和西文可以分别设。</div>
          <div class="row2">
            <div class="field"><label>字号（1080p 基准）</label>
              <input class="input" id="sFont" type="number" min="8" max="240" value="${sub.font_size ?? 52}">
            </div>
            <div class="field"><label>底部边距</label>
              <input class="input" id="sMargin" type="number" min="0" max="400" value="${sub.bottom_margin ?? 40}">
            </div>
          </div>
          <div class="row2">
            <div class="field"><label>每行最大字符</label>
              <input class="input" id="sMaxChars" type="number" min="4" max="60" value="${sub.max_chars ?? 18}">
            </div>
            <div class="field"><label>与原字幕间距</label>
              <input class="input" id="sGap" type="number" min="0" max="300" value="${sub.band_gap ?? 16}">
            </div>
          </div>
          <label class="flex" style="font-size:13px">
            <input type="checkbox" id="sAutoFont" ${sub.auto_font === false ? '' : 'checked'}>
            按分辨率自动适配字号（推荐）
          </label>
          <div class="row2" style="margin-top:8px">
            <div class="field"><label>字幕颜色</label>
              <div class="flex">
                ${colorCombo('sColor', sub.color || '#FFFFFF')}
                <label class="flex" style="font-size:12px">
                  <input type="checkbox" id="sColorOn" ${sub.color ? 'checked' : ''}> 自定义
                </label>
              </div>
            </div>
            <div class="field"><label>描边粗细</label>
              <input class="input" id="sOutline" type="number" min="0" max="20" step="0.5" value="${sub.outline ?? 2}">
            </div>
          </div>
          <label class="flex" style="font-size:13px">
            <input type="checkbox" id="sBold" ${sub.bold ? 'checked' : ''}> 加粗
          </label>
          <div class="row2" style="margin-top:8px">
            <div class="field"><label>原文字体</label>
              ${fontCombo('sSrcFont', sub.src_font || '', '默认跟随西文字体')}
            </div>
            <div class="field"><label>原文字号比例</label>
              <input class="input" id="sSrcScale" type="number" min="0.5" max="1.5" step="0.01"
                     value="${sub.src_scale ?? 0.86}">
            </div>
          </div>
          <div class="row2">
            <div class="field"><label>原文颜色</label>
              <div class="flex">
                ${colorCombo('sSrcColor', sub.src_color || '#E6E6E6')}
                <label class="flex" style="font-size:12px">
                  <input type="checkbox" id="sSrcColorOn" ${sub.src_color ? 'checked' : ''}> 自定义
                </label>
              </div>
            </div>
            <div class="field"><label>原文描边</label>
              <input class="input" id="sSrcOutline" type="number" min="0" max="20" step="0.5"
                     value="${sub.src_outline ?? 2}">
            </div>
          </div>
          <div class="hint">原文字体和翻译字体是两套独立设置；只有保留原文/双语时才显示原文。</div>
        </div>

        <div class="section-title" style="margin-top:26px">视频画面理解</div>
        <div class="form" style="margin-top:14px">
          <label class="flex" style="font-size:13px">
            <input type="checkbox" id="sVisEnabled" ${vis.enabled ? 'checked' : ''}>
            启用关键帧画面理解（AI 助手可以看画面总结、分析当前画面）
          </label>
          <div class="hint">只抽取关键帧发给视觉模型，不上传整段视频；本地模型受显存限制，云端模型需要 API Key。</div>
          <div class="row2">
            <div class="field"><label>视觉服务</label>
              <select class="input" id="sVisProvider">
                <option value="ollama" ${(vis.provider || 'ollama') === 'ollama' ? 'selected' : ''}>本地 Ollama</option>
                <option value="openai" ${vis.provider === 'openai' ? 'selected' : ''}>OpenAI 兼容视觉接口</option>
              </select>
            </div>
            <div class="field"><label>视觉模型</label>
              <input class="input" id="sVisModel" value="${esc(vis.model || 'qwen2.5vl:3b')}"
                     placeholder="qwen2.5vl:3b">
            </div>
          </div>
          <div class="field"><label>接口地址</label>
            <input class="input" id="sVisBase" value="${esc(vis.base_url || 'http://127.0.0.1:11434')}"
                   placeholder="http://127.0.0.1:11434">
          </div>
          <div class="field"><label>API Key（Ollama 可留空）</label>
            <input class="input" id="sVisKey" type="password" value="${esc(vis.api_key || '')}">
          </div>
          <div class="row2">
            <div class="field"><label>最多关键帧</label>
              <input class="input" id="sVisFrames" type="number" min="2" max="64" value="${vis.max_frames ?? 16}">
            </div>
            <div class="field"><label>帧宽度（px）</label>
              <input class="input" id="sVisWidth" type="number" min="256" max="1600" value="${vis.frame_width ?? 768}">
            </div>
          </div>
          <div class="hint">项目/视频的翻译提示词和 Skill 会作为视频内容/风格背景一起送给画面理解模型。</div>
        </div>

        <div class="section-title" style="margin-top:26px">配音</div>
        <div class="form" style="margin-top:14px">
          <div class="row2">
            <div class="field">
              <label>配音引擎</label>
              <select class="input" id="sTtsKind">
                <option value="vits" ${(s.tts && s.tts.kind) !== 'zipvoice' ? 'selected' : ''}>VITS 中文（多音色，离线）</option>
                <option value="zipvoice" ${(s.tts && s.tts.kind) === 'zipvoice' ? 'selected' : ''}>ZipVoice 声音克隆（中/英）</option>
              </select>
            </div>
            <div class="field">
              <label>语速</label>
              <input class="input" id="sTtsSpeed" type="number" min="0.5" max="2" step="0.1" value="${(s.tts && s.tts.speed) || 1.0}">
            </div>
          </div>
          <div class="row2" id="ttsVitsRow">
            <div class="field">
              <label>音色编号（0-799）</label>
              <input class="input" id="sTtsSid" type="number" min="0" max="799" value="${(s.tts && s.tts.sid) || 0}">
            </div>
          </div>
          <div id="ttsZipRow" class="hidden">
            <div class="field">
              <label>参考音频（wav，10 秒左右最稳）</label>
              <input class="input" id="sTtsRef" placeholder="C:\Users\你\voice.wav" value="${esc((s.tts && s.tts.ref_audio) || '')}">
            </div>
            <div class="field">
              <label>参考音频里说的文字</label>
              <textarea class="input" id="sTtsRefText" rows="2" placeholder="这段录音对应的文字，越准克隆越像">${esc((s.tts && s.tts.ref_text) || '')}</textarea>
            </div>
          </div>
          <div class="flex" style="margin-top:2px;flex-wrap:wrap">
            <button class="btn sm" id="sTtsPreview">试听音色</button>
            <button class="btn sm" id="sTtsDownload">下载配音模型</button>
          </div>
          <div class="hint" id="ttsStatus">检查配音模型…</div>
          <div class="hint">VITS 用音色编号换人（0-799）；ZipVoice 用一段参考音频克隆音色，支持中/英。配音时语音比字幕长会自动提速对齐，不会截断。</div>
        </div>

        <div class="section-title" style="margin-top:26px">软件更新</div>
        <div class="form">
          <div class="field">
            <label>更新地址</label>
            <input class="input" id="sUpdateUrl" placeholder="https://你的服务器/update.json"
              value="${esc((s.app && s.app.update_url) || '')}">
            <div class="hint">填一个 update.json 地址，或 GitHub Releases API 地址。
              文件格式：{"version":"1.19.0","url":"安装包地址","sha256":"可选","notes":"说明"}。</div>
          </div>
          <div class="field">
            <label class="flex" style="font-size:13px">
              <input type="checkbox" id="sAutoUpdate" ${s.app && s.app.auto_check_update ? 'checked' : ''}>
              启动时检查更新
            </label>
          </div>
          <div class="flex" style="margin-top:2px;flex-wrap:wrap">
            <button class="btn sm" id="btnCheckUpdate">检查更新</button>
            <button class="btn sm hidden" id="btnDownloadUpdate">下载更新</button>
            <button class="btn sm hidden" id="btnInstallUpdate">安装并退出</button>
            <span class="muted" id="updInfo" style="font-size:12px"></span>
          </div>
        </div>

        <div class="section-title" style="margin-top:26px">AI 工具（MCP）</div>
        <div class="form">
          <div class="hint" id="mcpInfo">检查 MCP server…</div>
          <div class="flex" style="margin-top:6px;flex-wrap:wrap">
            <button class="btn sm" id="btnMcpCopy">复制 MCP 配置</button>
            <button class="btn sm" id="btnMcpRefresh">刷新</button>
          </div>
          <pre id="mcpJson" class="mono" style="font-size:11px;background:#f7f8fb;border:1px solid var(--line);border-radius:8px;padding:10px;overflow:auto;max-height:180px"></pre>
          <div class="hint">把上面的 JSON 填到 Cursor / Claude Code 的 MCP 配置里，AI 就能直接操作项目、字幕、翻译、导出。</div>
        </div>

        <div class="section-title" style="margin-top:26px">无痕擦除（AI）</div>
        <div class="form" style="margin-top:14px">
          <div class="hint" id="lamaStatus">检查中…</div>
          <div class="flex" style="margin-top:6px;gap:8px;flex-wrap:wrap">
            <button class="btn sm" id="sLama">下载模型（约 208MB）</button>
<button class="btn sm" id="sOrt">下载 GPU 加速包（约 1.6GB）</button>
          </div>
          <div class="hint" id="ortStatus"></div>
          <div class="hint">用 LaMa 生成式修复，把画面里的原字幕抹得更干净（复杂背景也不拖影）。
            有 NVIDIA 显卡时下 GPU 加速包，速度约快 9 倍（1080p 约 0.2 秒/帧）；
            没有显卡也能用，只是慢一些（约 1.8 秒/帧，静止镜头会自动复用上一帧）。</div>
        </div>

        <div class="flex" style="margin-top:26px;flex-wrap:wrap">
          <button class="btn primary" id="sSave">保存设置</button>
          <button class="btn" id="sData">打开数据目录</button>
          <button class="btn" id="sClean">清理垃圾文件</button>
          <button class="btn danger" id="sQuit">退出程序</button>
          <span class="muted" id="envInfo" style="font-size:12px"></span>
        </div>
        <div class="hint" style="margin-top:6px">点窗口右上角 X 可选择「退出字幕工坊」或「最小化到托盘」；有任务时会先提示任务数量。</div>
        <div class="hint" id="upInfo" style="margin-top:8px"></div>
      </div>
    </div>`;

  $('#sProvider').value = tr.provider || 'mymemory';
  $('#sParallel').value = String(s.app?.max_parallel || 2);
  // 输入框被清空/填 0 时给回默认值或钳到合法范围，别把 0 存进配置
  const numVal = (sel, dflt, min, max) => {
    const el = $(sel);
    if (!el) return dflt;
    let v = parseFloat(el.value);
    if (!Number.isFinite(v)) v = dflt;
    if (Number.isFinite(min)) v = Math.max(min, v);
    if (Number.isFinite(max)) v = Math.min(max, v);
    return v;
  };
  const val = (sel) => {
    const el = $(sel);
    return el ? String(el.value || '').trim() : '';
  };
  const collectTranslate = () => ({
    provider: $('#sProvider').value,
    base_url: $('#sBase').value.trim(),
    model: $('#sModel').value.trim(),
    api_key: $('#sKey').value,
    baidu_app_id: val('#sBdAppId'), baidu_secret: val('#sBdSecret'),
    youdao_app_key: val('#sYdAppKey'), youdao_app_secret: val('#sYdAppSecret'),
    tencent_secret_id: val('#sTcSecretId'), tencent_secret_key: val('#sTcSecretKey'),
    tencent_region: val('#sTcRegion'),
    aliyun_access_key_id: val('#sAliAccessId'), aliyun_access_key_secret: val('#sAliAccessSecret'),
    xfyun_app_id: val('#sXfAppId'), xfyun_api_key: val('#sXfApiKey'),
    xfyun_api_secret: val('#sXfApiSecret'),
    azure_region: val('#sAzRegion'),
    external_python: val('#sExtPython'),
    external_runner: val('#sExtRunner'),
    external_model: val('#sExtModel'),
    prompt: $('#sPrompt').value.trim(),
    use_memory: $('#sMemory').checked,
    polish: $('#sPolish').checked,
    concurrency: Math.min(4, Math.max(1, +($('#sConc') && $('#sConc').value) || 2)),
    backcheck: ($('#sCheck') && $('#sCheck').value) || 'auto',
  });
  const syncProvider = () => {
    const sel = $('#sProvider');
    if (!sel) return;
    const v = sel.value;
    const llm = ['openai', 'ollama', 'doubao', 'qwen', 'gemini', 'external'].includes(v);
    const external = v === 'external';
    // 只替换「空值 / 上一家的默认值」，用户自己填的地址和模型不动
    const DEFAULTS = {
      openai: { base: 'https://api.deepseek.com/v1', model: 'deepseek-chat' },
      ollama: { base: 'http://127.0.0.1:11434/v1', model: 'deepseek-r1:8b' },
      doubao: { base: 'https://ark.cn-beijing.volces.com/api/v3', model: 'ep-你的接入点ID' },
      qwen: { base: 'https://dashscope.aliyuncs.com/compatible-mode/v1', model: 'qwen-plus' },
      gemini: { base: 'https://generativelanguage.googleapis.com/v1beta/openai/', model: 'gemini-2.0-flash' },
      deeplx: { base: 'http://127.0.0.1:1188/translate', model: '' },
    };
    const def = DEFAULTS[v];
    if (def) {
      const knownBases = Object.values(DEFAULTS).map(x => x.base).filter(Boolean);
      const knownModels = Object.values(DEFAULTS).map(x => x.model).filter(Boolean);
      const curB = $('#sBase').value.trim();
      const curM = $('#sModel').value.trim();
      if (!curB || knownBases.includes(curB)) $('#sBase').value = def.base;
      if (def.model && (!curM || knownModels.includes(curM))) $('#sModel').value = def.model;
    }
    document.querySelectorAll('.cred').forEach(el => {
      const list = String(el.dataset.cred || '').split(/\s+/);
      el.classList.toggle('hidden', !list.includes(v));
    });
    if ($('#setKeyField')) {
      $('#setKeyField').classList.toggle(
        'hidden', !['openai', 'azure', 'google', 'deepl', 'xfyun',
                    'doubao', 'qwen', 'gemini'].includes(v));
    }
    if ($('#setBaseModel')) $('#setBaseModel').classList.toggle('hidden', !llm || external);
    const ext = $('#externalTrCfg');
    if (ext) ext.style.display = external ? '' : 'none';
    ['#setPromptField', '#setPolishField', '#setCheckField', '#setSkillField', '#setConcField']
      .forEach(sel2 => { const el = $(sel2); if (el) el.classList.toggle('hidden', !llm); });
    const w = $('#freeWarn');
    if (w) w.classList.toggle('hidden', !['mymemory', 'google_free', 'microsoft_free'].includes(v));
    const cw = $('#cloudWarn');
    if (cw) {
      cw.classList.toggle('hidden',
        !['baidu', 'tencent', 'aliyun', 'xfyun', 'azure', 'google', 'deepl'].includes(v));
    }
  };
  if ($('#sProvider')) { $('#sProvider').addEventListener('change', syncProvider); syncProvider(); }
  if ($('#sAiCfg')) $('#sAiCfg').onclick = () => openAssistantConfig();
  if ($('#sTestTr')) {
    $('#sTestTr').onclick = async () => {
      const btn = $('#sTestTr');
      const info = $('#trTestInfo');
      const providerSel = $('#sProvider');
      btn.disabled = true;
      if (providerSel) providerSel.disabled = true;
      if (info) info.textContent = '测试中…';
      try {
        const r = await api('/api/translate-test', {
          method: 'POST', body: JSON.stringify({ translate: collectTranslate() }),
        });
        if (info) info.textContent = '成功：' + String(r.text || '').slice(0, 40);
        toast('翻译接口可用');
      } catch (e) {
        if (info) info.textContent = '失败：' + e.message;
        toast(e.message, 6000);
      } finally {
        btn.disabled = false;
        if (providerSel) providerSel.disabled = false;
      }
    };
  }
  if ($('#btnSkills')) {
    $('#btnSkills').onclick = async () => { await loadSkills(); skillsDialog(); };
  }
  const updInfo = (t) => { const el = $('#updInfo'); if (el) el.textContent = t || ''; };
  const renderMcp = async () => {
    try {
      const d = await api('/api/mcp');
      if ($('#mcpInfo')) {
        $('#mcpInfo').textContent = d.exists
          ? `MCP server 已就绪：${d.path}`
          : `MCP server 还没打包：${d.path}（运行 build_mcp.py 或在安装包里使用）`;
      }
      if ($('#mcpJson')) $('#mcpJson').textContent = JSON.stringify(d.config || {}, null, 2);
      state.mcpConfig = d.config || null;
    } catch (e) { if ($('#mcpInfo')) $('#mcpInfo').textContent = '读取失败：' + e.message; }
  };
  if ($('#btnMcpRefresh')) $('#btnMcpRefresh').onclick = renderMcp;
  if ($('#btnMcpCopy')) $('#btnMcpCopy').onclick = async () => {
    const text = JSON.stringify(state.mcpConfig || {}, null, 2);
    try { await navigator.clipboard.writeText(text); toast('MCP 配置已复制'); }
    catch (e) { toast('复制失败，请手动选中下面的 JSON', 4000); }
  };
  renderMcp();
  if ($('#btnCheckUpdate')) {
    $('#btnCheckUpdate').onclick = async () => {
      updInfo('检查中…');
      try {
        const r = await api('/api/update/check', {
          method: 'POST',
          body: JSON.stringify({ url: $('#sUpdateUrl').value.trim() }),
        });
        state.updateInfo = r;
        if (!r.has_update) {
          updInfo(`已是最新版本（${r.current}）`);
          $('#btnDownloadUpdate').classList.add('hidden');
        } else {
          updInfo(`发现新版本 ${r.latest}（当前 ${r.current}）${r.notes ? '：' + String(r.notes).slice(0, 60) : ''}`);
          $('#btnDownloadUpdate').classList.remove('hidden');
          $('#btnDownloadUpdate').onclick = async () => {
            updInfo('开始下载…');
            $('#btnDownloadUpdate').disabled = true;
            try {
              await api('/api/update/download', {
                method: 'POST',
                body: JSON.stringify({ url: r.url, sha256: r.sha256 || '' }),
              });
              const timer = setInterval(async () => {
                if (!$('#updInfo')) { clearInterval(timer); return; }
                let st;
                try {
                  st = await api('/api/update');
                } catch (e) {
                  clearInterval(timer);
                  updInfo('读取更新状态失败：' + e.message);
                  $('#btnDownloadUpdate').disabled = false;
                  return;
                }
                const j = st.job || {};
                if (j.running) { updInfo(`下载中 ${Math.round((j.progress || 0) * 100)}%`); return; }
                clearInterval(timer);
                if (j.error) { updInfo('下载失败：' + j.error); $('#btnDownloadUpdate').disabled = false; return; }
                state.updatePath = j.path;
                updInfo('下载完成，可以安装');
                $('#btnInstallUpdate').classList.remove('hidden');
                $('#btnInstallUpdate').onclick = async () => {
                  try {
                    await api('/api/update/install', {
                      method: 'POST', body: JSON.stringify({ path: state.updatePath }),
                    });
                    updInfo('安装程序已启动，正在退出…');
                    await api('/api/quit', { method: 'POST', body: JSON.stringify({ force: true }) });
                    document.body.innerHTML = '<div style="padding:60px;text-align:center;font-family:sans-serif;color:#444">'
                      + '<h2>正在安装更新</h2><p>安装完成后重新打开字幕工坊即可。</p></div>';
                  } catch (e) { updInfo('安装失败：' + e.message); }
                };
              }, 1500);
            } catch (e) { updInfo('下载失败：' + e.message); $('#btnDownloadUpdate').disabled = false; }
          };
        }
      } catch (e) { updInfo(e.message); }
    };
  }
  if ($('#teamEnable')) $('#teamEnable').onclick = () => showTeamSetup();
  if ($('#teamMembers')) $('#teamMembers').onclick = () => openTeamMembers();
  if ($('#teamLogout')) $('#teamLogout').onclick = async () => {
    try { await api('/api/team/logout', { method: 'POST', body: '{}' }); } catch (e) {}
    clearAuthToken();
    location.href = '/';
  };
  bindFontColorCombos();
  scrollSettingsFocus();
  const syncMossCfg = () => {
    const box = $('#mossCfg');
    if (box) box.style.display = ['moss', 'external'].includes($('#sEngine').value) ? '' : 'none';
  };
  if ($('#sEngine')) $('#sEngine').onchange = syncMossCfg;
  syncMossCfg();
  $('#sSave').onclick = async () => {
    const btn = $('#sSave');
    btn.disabled = true;
    try {
      await api('/api/settings', {
      method: 'POST',
      body: JSON.stringify({
        translate: collectTranslate(),
        asr: { model: $('#sAsr').value,
               device: $('#sDevice').value, vad: $('#sVad').value,
               beam_size: Math.min(10, Math.max(1, +($('#sBeam') && $('#sBeam').value) || 5)),
               recheck: !!($('#sRecheck') && $('#sRecheck').checked),
               diarize: !!(document.querySelector('#sDiar') && document.querySelector('#sDiar').checked),
               scenes: !!(document.querySelector('#sScene') && document.querySelector('#sScene').checked),
               engine: $('#sEngine').value, auto_mode: $('#sAutoMode').value,
                moss_python: (($('#sMossPython') || {}).value || '').trim(),
                moss_runner: (($('#sMossRunner') || {}).value || '').trim(),
                moss_model: (($('#sMossModel') || {}).value || '').trim(),
                moss_device: (($('#sMossDevice') || {}).value || 'auto'),
                correct: $('#sCorrect').checked,
                semantic: !!($('#sSemantic') && $('#sSemantic').checked) },
        app: { max_parallel: +$('#sParallel').value,
               staged: !!($('#sStaged') && $('#sStaged').checked),
               tray: !!($('#sTray') && $('#sTray').checked),
               host: $('#sHost').value.trim() || '127.0.0.1',
               port: Number($('#sPort') && $('#sPort').value) || 0,
               password: ($('#sPassword') || {}).value || '',
               update_url: $('#sUpdateUrl').value.trim(),
               auto_check_update: !!(document.querySelector('#sAutoUpdate') && document.querySelector('#sAutoUpdate').checked) },
        subtitle: {
          font_size: numVal('#sFont', 52, 8, 240),
          bottom_margin: numVal('#sMargin', 40, 0, 400),
          max_chars: numVal('#sMaxChars', 18, 4, 60),
          band_gap: numVal('#sGap', 16, 0, 300),
          auto_font: $('#sAutoFont').checked,
          color: $('#sColorOn').checked ? $('#sColor').value : '',
          outline: numVal('#sOutline', 2, 0, 20),
          bold: $('#sBold').checked,
          src_font: $('#sSrcFont').value.trim(),
          src_color: $('#sSrcColorOn').checked ? $('#sSrcColor').value : '',
          src_scale: numVal('#sSrcScale', 0.86, 0.5, 1.5),
          src_outline: numVal('#sSrcOutline', 2, 0, 20),
          cn_font: $('#sCnFont').value.trim() || 'Microsoft YaHei',
          latin_font: $('#sLatinFont').value.trim() || 'Arial',
        },
        vision: {
          enabled: !!$('#sVisEnabled').checked,
          provider: $('#sVisProvider').value,
          base_url: $('#sVisBase').value.trim() || 'http://127.0.0.1:11434',
          api_key: $('#sVisKey').value,
          model: $('#sVisModel').value.trim() || 'qwen2.5vl:3b',
          max_frames: Math.max(2, Math.min(64, +($('#sVisFrames') && $('#sVisFrames').value) || 16)),
          frame_width: Math.max(256, Math.min(1600, +($('#sVisWidth') && $('#sVisWidth').value) || 768)),
        },
        tts: { sid: Math.max(0, Math.min(799, +$('#sTtsSid').value || 0)),
               speed: Math.max(0.5, Math.min(2, +$('#sTtsSpeed').value || 1.0)),
               kind: $('#sTtsKind').value,
               ref_audio: $('#sTtsRef').value.trim(),
               ref_text: $('#sTtsRefText').value.trim() },
      }),
      });
      state.settings = await api('/api/settings');
      toast('已保存');
      scheduleUpdateCheck();
    } catch (e) {
      toast(e.message || '保存失败', 5000);
    } finally {
      if (btn.isConnected) btn.disabled = false;
    }
  };
  $('#sClearMemory').onclick = async () => {
    if (!confirm('清除全部翻译记忆？清除后，之前保存的人工修正译文会被忘记，重新翻译时将重新调用模型。')) return;
    try {
      const r = await api('/api/memory-clear', { method: 'POST', body: '{}' });
      toast(`已清除 ${r.cleared} 条翻译记忆`);
    } catch (e) { toast(e.message, 4000); }
  };
  // 无痕擦除模型：状态 + 下载
  const refreshLama = async () => {
    const el = $('#lamaStatus');
    if (!el) return;
    try {
      const st = await api('/api/inpaint');
      const job = st.job || {};
      if (st.ready) {
        el.textContent = '模型已就绪（data\\models\\lama）。';
        $('#sLama').disabled = true;
        $('#sLama').textContent = '已下载';
        return;
      }
      if (job.running) {
        el.textContent = `下载中 ${Math.round((job.progress || 0) * 100)}% · ${job.message || ''}`;
        $('#sLama').disabled = true;
        setTimeout(refreshLama, 1500);
      } else {
        el.textContent = job.error ? `上次下载失败：${job.error}` : '尚未下载（约 208MB）。';
        $('#sLama').disabled = false;
        $('#sLama').textContent = '下载模型（约 208MB）';
      }
    } catch (e) { el.textContent = '无法获取模型状态'; }
  };
  if ($('#sLama')) {
    $('#sLama').onclick = async () => {
      try {
        await api('/api/inpaint/download', { method: 'POST', body: '{}' });
        refreshLama();
      } catch (e) { toast(e.message, 4500); }
    };
    refreshLama();
  }
  // GPU 加速包
  const refreshOrt = async () => {
    const el = $('#ortStatus');
    if (!el) return;
    try {
      const st = await api('/api/inpaint/pack');
      if (!st.gpu) {
        el.textContent = '没检测到 NVIDIA 显卡，保持 CPU 即可。';
        $('#sOrt').disabled = true;
        $('#sOrt').textContent = '无显卡';
        return;
      }
      if (st.running) {
        el.textContent = `下载中 ${Math.round((st.progress || 0) * 100)}% · ${st.message || ''}`;
        $('#sOrt').disabled = true;
        setTimeout(refreshOrt, 1500);
        return;
      }
      if (st.ready) {
        el.textContent = st.runtime
          ? 'GPU 加速包已就绪，无痕擦除会用显卡跑（重启软件后生效）。'
          : '加速包已装，但缺少 CUDA 运行库：请先点上面「下载加速包」，否则会退回 CPU。';
        $('#sOrt').disabled = true;
        $('#sOrt').textContent = '已安装';
        return;
      }
    el.textContent = st.error ? `上次失败：${st.error}` : '检测到 NVIDIA 显卡，可下载 GPU 加速包（约 1.6GB）。';
      $('#sOrt').disabled = false;
    $('#sOrt').textContent = '下载 GPU 加速包（约 1.6GB）';
    } catch (e) { el.textContent = '无法获取状态'; }
  };
  if ($('#sOrt')) {
    $('#sOrt').onclick = async () => {
      try {
        await api('/api/inpaint/pack/download', { method: 'POST', body: '{}' });
        refreshOrt();
      } catch (e) { toast(e.message, 4500); }
    };
    refreshOrt();
  }
  const ttsKind = () => $('#sTtsKind').value;
  const ttsSettings = () => ({
    kind: ttsKind(),
    sid: +$('#sTtsSid').value || 0,
    speed: +$('#sTtsSpeed').value || 1.0,
    ref_audio: $('#sTtsRef').value.trim(),
    ref_text: $('#sTtsRefText').value.trim(),
  });
  const syncTts = () => {
    const zip = ttsKind() === 'zipvoice';
    if ($('#ttsVitsRow')) $('#ttsVitsRow').classList.toggle('hidden', zip);
    if ($('#ttsZipRow')) $('#ttsZipRow').classList.toggle('hidden', !zip);
    if ($('#sTtsDownload')) $('#sTtsDownload').textContent =
      zip ? '下载声音克隆模型（约 156MB）' : '下载 VITS 配音模型（约 144MB）';
  };
  const refreshTts = async () => {
    const el = $('#ttsStatus');
    if (!el) { clearInterval(state.ttsTimer); state.ttsTimer = null; return; }
    try {
      const st = await api('/api/tts');
      const j = st.job || {};
      if (j.running) {
        el.textContent = `声音克隆模型下载中 ${Math.round((j.progress || 0) * 100)}% ${j.message || ''}`;
      } else if (st.vits_ready && st.zipvoice_ready) {
        el.textContent = '配音模型：VITS 已就绪 · ZipVoice 声音克隆已就绪';
        if ($('#sTtsDownload')) $('#sTtsDownload').classList.add('hidden');
      } else {
        el.textContent = `配音模型：VITS ${st.vits_ready ? '已就绪' : '未下载'} · ZipVoice ${st.zipvoice_ready ? '已就绪' : '未下载'}`;
        if ($('#sTtsDownload')) $('#sTtsDownload').classList.remove('hidden');
      }
    } catch (e) { /* 忽略 */ }
  };
  if ($('#sTtsKind')) {
    $('#sTtsKind').onchange = syncTts;
    syncTts(); refreshTts();
  }
  if ($('#sTtsDownload')) {
    $('#sTtsDownload').onclick = async () => {
      try {
        await api('/api/tts-download', { method: 'POST', body: JSON.stringify({ kind: ttsKind() }) });
        toast(ttsKind() === 'zipvoice' ? '开始下载声音克隆模型，可继续用软件' : '开始下载 VITS 配音模型，可继续用软件');
        clearInterval(state.ttsTimer);
        const timer = setInterval(async () => { await refreshTts(); }, 2500);
        state.ttsTimer = timer;
        setTimeout(() => clearInterval(timer), 3600000);
      } catch (e) { toast(e.message, 5000); }
    };
  }
  $('#sTtsPreview').onclick = async () => {
    const cfg = ttsSettings();
    const btn = $('#sTtsPreview');
    btn.disabled = true;
    const old = btn.textContent;
    btn.textContent = '生成中…';
    try {
      // 先保存配音设置，保证试听和实际配音用的是同一套音色/语速
      await api('/api/settings', { method: 'POST', body: JSON.stringify({ tts: cfg }) });
      const r = await api('/api/tts-preview', { method: 'POST', body: JSON.stringify(cfg) });
      new Audio(mediaUrl(r.url + '?t=' + Date.now())).play();
    } catch (e) { toast(e.message, 4000); }
    finally { btn.disabled = false; btn.textContent = old; }
  };
  const h = state.health || {};
  let readySet = new Set((h.models || []).filter(m => m.ready).map(m => m.key));
  const sizes = { tiny: 75, base: 145, small: 484, medium: 1530, 'large-v3': 3090, 'large-v3-turbo': 1620 };
  let polling = null;

  const updateHint = async () => {
    const k = $('#sAsr').value;
    const job = (state.modelJobs || {})[k];
    if (job && job.running) {
      $('#modelHint').textContent = `下载中 ${Math.round((job.progress || 0) * 100)}% · ${job.message || ''}`;
      $('#sDownloadModel').disabled = true;
      $('#sDownloadModel').textContent = '下载中…';
      return;
    }
    if (job && job.done) {
      readySet.add(k);
    }
    if (readySet.has(k)) {
    $('#modelHint').textContent = '所选 Whisper 模型已下载，可直接使用（非 Whisper 引擎看下方模型管理）。';
      $('#sDownloadModel').disabled = true;
      $('#sDownloadModel').textContent = '已下载';
    } else {
      $('#modelHint').textContent = `尚未下载（约 ${sizes[k] || '?'} MB），点右边按钮立即下载，或在下次处理视频时自动下载。`;
      $('#sDownloadModel').disabled = false;
      $('#sDownloadModel').textContent = '下载该模型';
    }
  };

  const pollJobs = () => {
    clearTimeout(polling);
    polling = setTimeout(async () => {
      try {
        const d = await api('/api/models');
        state.modelJobs = d.jobs || {};
        readySet = new Set((d.models || []).filter(m => m.ready).map(m => m.key));
        const running = Object.values(state.modelJobs).some(j => j.running);
        await updateHint();
        if (running) pollJobs();
      } catch (e) { /* ignore */ }
    }, 1200);
  };

  // 「识别质量」档位是快捷方式：改动时同步到底下「模型」下拉；反过来改模型也回填档位
  $('#sQuality').onchange = () => {
    const m = QUALITY_MAP[$('#sQuality').value];
    if (m) { $('#sAsr').value = m; updateHint(); }
  };
  $('#sAsr').onchange = () => {
    const m = $('#sAsr').value;
    const q = Object.keys(QUALITY_MAP).find(k => QUALITY_MAP[k] === m);
    $('#sQuality').value = q || 'custom';
    updateHint();
  };
  updateHint();
  api('/api/models').then(d => {
    state.modelJobs = d.jobs || {};
    readySet = new Set((d.models || []).filter(m => m.ready).map(m => m.key));
    updateHint();
    if (Object.values(state.modelJobs).some(j => j.running)) pollJobs();
  }).catch(() => {});

  async function renderAsrPacks() {
    const box = $('#asrPacks');
    if (!box) { clearInterval(state.packTimer); state.packTimer = null; return; }
    try {
      const m = await api('/api/models');
      const jobs = m.jobs || {};
      const rows = [];
      const chip = (key, ready) => {
        const j = jobs[key] || {};
        if (j.running) return `<span class="chip warn">下载中 ${Math.round((j.progress || 0) * 100)}%</span>`;
        if (j.paused) return '<span class="chip warn">已中断</span>';
        if (j.error) return '<span class="chip bad">失败</span>';
        return ready ? '<span class="chip ok">已安装</span>' : '<span class="chip">未安装</span>';
      };
      const packRow = (e) => {
        const j = jobs[e.key] || {};
        let btn = '';
        if (j.running) {
          btn = j.cancel_requested
            ? '<button class="btn sm" disabled>取消中…</button>'
            : `<button class="btn sm" data-pack-pause="${e.key}">中断下载</button>`;
        } else if (j.paused) {
          btn = `<button class="btn sm" data-pack="${e.key}">继续下载</button>
                 <button class="btn sm ghost" data-pack-cancel="${e.key}">取消并清理</button>`;
        } else if (e.ready) {
          btn = `<button class="btn sm ghost" data-pack-remove="${e.key}">卸载</button>`;
        } else {
          btn = `<button class="btn sm" data-pack="${e.key}">下载 ${e.mb} MB</button>`;
        }
        const msg = j.running && j.message ? `<div class="pack-msg">${esc(j.message)}</div>`
          : (j.paused ? '<div class="pack-msg">已中断，继续下载会从已下载部分接着下</div>'
            : (j.cancel_requested ? '<div class="pack-msg">已取消，下载内容已清理</div>'
              : (j.error ? `<div class="pack-msg bad">${esc(j.error)}</div>` : '')));
        return `<div class="pack-row"><div class="pack-main"><div class="pack-name">${esc(e.label)}</div>
          <div class="pack-sub">单版本 · 约 ${e.mb} MB</div>${msg}</div>${chip(e.key, e.ready)}${btn}</div>`;
      };
      const engines = m.engines || [];
      const auxKeys = new Set(['punct', 'diar']);
      const mainEngines = engines.filter(e => !auxKeys.has(e.key));
      const auxEngines = engines.filter(e => auxKeys.has(e.key));
      rows.push('<div class="pack-group-title">主力识别模型</div>');
      mainEngines.forEach(e => rows.push(packRow(e)));
      if (auxEngines.length) {
        rows.push('<div class="pack-group-title">辅助模型 · 标点 / 说话人</div>');
        auxEngines.forEach(e => rows.push(packRow(e)));
      }
      rows.push('<div class="pack-group-title">多语言模型 · Whisper（按版本）</div>');
      const wm = m.models || [];
      const wReady = wm.filter(x => x.ready).length;
      const wRunning = wm.some(x => (jobs[x.key] || {}).running);
      const wChip = wRunning
        ? '<span class="chip warn">下载中</span>'
        : (wReady === wm.length && wm.length
          ? '<span class="chip ok">全部已安装</span>'
          : `<span class="chip">${wReady}/${wm.length} 已安装</span>`);
      const wOpen = !!state.asrWhisperOpen;
      rows.push(`<div class="pack-row pack-model"><div class="pack-main"><div class="pack-name">Whisper（多语言，多版本）</div>
        <div class="pack-sub">现成版本 ${wReady}/${wm.length}；点右侧查看具体版本，按需下载</div></div>
        ${wChip}<button class="btn sm" data-whisper-toggle>${wOpen ? '收起版本' : '查看版本'}</button></div>`);
      rows.push(`<div class="pack-versions${wOpen ? '' : ' hidden'}" data-whisper-versions>
        ${wm.map(x => {
          const j = jobs[x.key] || {};
          let btn = '';
          if (j.running) {
            btn = j.cancel_requested
              ? '<button class="btn sm" disabled>取消中…</button>'
              : `<button class="btn sm" data-pack-pause="${x.key}">中断下载</button>`;
          } else if (j.paused) {
            btn = `<button class="btn sm" data-pack="${x.key}">继续下载</button>
                   <button class="btn sm ghost" data-pack-cancel="${x.key}">取消并清理</button>`;
          } else if (x.ready) {
            btn = `<button class="btn sm ghost" data-pack-remove="${x.key}">卸载</button>`;
          } else {
            btn = `<button class="btn sm" data-pack="${x.key}">下载 ${x.mb} MB</button>`;
          }
          return `<div class="pack-row"><div class="pack-main"><div class="pack-name">Whisper ${esc(x.label)}</div>
            <div class="pack-sub">${esc(x.key)} · 约 ${x.mb} MB</div></div>${chip(x.key, x.ready)}${btn}</div>`;
        }).join('')}
      </div>`);
      box.innerHTML = rows.join('');
      box.querySelectorAll('button[data-pack]').forEach(b => {
        b.onclick = async () => {
          b.disabled = true;
          b.textContent = '开始下载…';
          try {
            await api('/api/models/download', { method: 'POST', body: JSON.stringify({ key: b.dataset.pack }) });
            toast('已开始下载，下载时可继续使用软件');
            renderAsrPacks();
            clearInterval(state.packTimer);
            state.packTimer = setInterval(renderAsrPacks, 2500);
          } catch (e) { toast(e.message, 4000); b.disabled = false; }
        };
      });
      box.querySelectorAll('button[data-pack-pause]').forEach(b => {
        b.onclick = async () => {
          b.disabled = true;
          b.textContent = '中断中…';
          try {
            await api('/api/models/interrupt', { method: 'POST', body: JSON.stringify({ key: b.dataset.packPause }) });
            toast('已中断，可以继续下载');
            renderAsrPacks();
          } catch (e) { toast(e.message, 4000); b.disabled = false; }
        };
      });
      box.querySelectorAll('button[data-pack-cancel]').forEach(b => {
        b.onclick = async () => {
          const key = b.dataset.packCancel;
          if (!confirm('取消下载会删除已经下载的部分，确定取消吗？')) return;
          b.disabled = true;
          b.textContent = '清理中…';
          try {
            await api('/api/models/cancel', {
              method: 'POST',
              body: JSON.stringify({ key, cleanup: true }),
            });
            toast('已取消并清理下载内容');
            renderAsrPacks();
          } catch (e) { toast(e.message, 4000); b.disabled = false; }
        };
      });
      box.querySelectorAll('button[data-pack-remove]').forEach(b => {
        b.onclick = async () => {
          const key = b.dataset.packRemove;
          if (!confirm('卸载这个模型？以后要用需要重新下载。')) return;
          b.disabled = true;
          try {
            await api('/api/models/remove', { method: 'POST', body: JSON.stringify({ key }) });
            toast('已卸载');
            renderAsrPacks();
          } catch (e) { toast(e.message, 5000); b.disabled = false; }
        };
      });
      const wt = box.querySelector('[data-whisper-toggle]');
      if (wt) wt.onclick = () => {
        state.asrWhisperOpen = !state.asrWhisperOpen;
        renderAsrPacks();
      };
      if (Object.values(jobs).some(j => j.running)) {
        clearInterval(state.packTimer);
        state.packTimer = setInterval(renderAsrPacks, 2500);
      }
    } catch (e) { /* 忽略 */ }
  }
  renderAsrPacks();

  $('#sBasicModels').onclick = async () => {
    const keys = ['sensevoice', 'punct', 'diar'];
    const btn = $('#sBasicModels');
    btn.disabled = true;
    btn.textContent = '下载基础模型中…';
    try {
      for (const key of keys) {
        await api('/api/models/download', { method: 'POST', body: JSON.stringify({ key }) });
        state.modelJobs = { ...(state.modelJobs || {}), [key]: { running: true, progress: 0, message: '准备下载' } };
      }
      toast('基础模型已加入下载队列：SenseVoice + 标点 + 说话人', 5000);
      renderAsrPacks();
      pollJobs();
    } catch (e) {
      toast(e.message, 5000);
    } finally {
      btn.disabled = false;
      btn.textContent = '下载基础模型（语音+标点+说话人）';
    }
  };
  $('#sDownloadModel').onclick = async () => {
    const k = $('#sAsr').value;
    try {
      await api('/api/models/download', { method: 'POST', body: JSON.stringify({ key: k }) });
      state.modelJobs = { ...(state.modelJobs || {}), [k]: { running: true, progress: 0, message: '准备下载' } };
      updateHint();
      pollJobs();
    } catch (e) { toast(e.message); }
  };
  $('#envInfo').textContent = `ffmpeg: ${h.ffmpeg ? '就绪' : '缺失'} · 显卡: ${h.cuda ? '可用' : '不可用'}`;

  // ---- 显卡加速包 ----
  let gpuTimer = null;
  const renderGpu = (g) => {
    const el = $('#gpuInfo');
    if (!el) return;
    if (!g.gpu) {
      el.textContent = '未检测到 NVIDIA 显卡，将使用 CPU 识别（不影响使用，只是慢一些）。';
      return;
    }
    if (g.ready) {
      el.innerHTML = '✅ 已启用显卡加速（cuBLAS / cuDNN 就位）'
        + (g.error ? `<div class="hint" style="margin-top:4px;color:#8c2b2e">${esc(g.error)}<br>请完全退出软件，重新打开后再卸载；正在使用的 DLL 无法删除。</div>` : '')
        + ' <button class="btn sm ghost" id="gpuRemove" style="margin-left:6px">卸载加速包</button>';
      $('#gpuRemove').onclick = async () => {
        if (!confirm('卸载显卡加速包？卸载后会用 CPU 识别，速度明显变慢。')) return;
        try {
          const g2 = await api('/api/gpu-pack?action=remove');
          renderGpu(g2);
          if (g2.error) toast('部分文件正在使用，请完全退出软件后重试', 6000);
          else toast('已卸载显卡加速包');
        } catch (e) { toast(e.message, 5000); }
      };
      return;
    }
    if (g.running) {
      el.innerHTML = `${esc(g.message || '下载中')} ${Math.round((g.progress || 0) * 100)}%`
        + (g.cancel_requested
          ? ' <span class="muted">（正在取消…）</span>'
          : ' <button class="btn sm" id="gpuCancel" style="margin-left:6px">取消下载</button>')
        + ' <span class="muted">（约 1.8GB，可关掉这个页面，后台继续）</span>';
      if ($('#gpuCancel')) $('#gpuCancel').onclick = async () => {
        try {
          renderGpu(await api('/api/gpu-pack?action=cancel'));
          startGpuPoll();
        } catch (e) { toast(e.message, 4000); }
      };
      return;
    }
    el.innerHTML = (g.error ? `<span style="color:var(--red)">${esc(g.error)}</span><br>` : '')
      + '检测到 NVIDIA 显卡，但加速未启用（当前 CPU 识别，约慢 20 倍）'
        + ' <button class="btn sm" id="gpuBtn" style="margin-left:6px">下载加速包 1.8GB</button>';
    $('#gpuBtn').onclick = async () => {
      $('#gpuBtn').disabled = true;
      $('#gpuBtn').textContent = '开始下载…';
      try {
        renderGpu(await api('/api/gpu-pack?action=install'));
        startGpuPoll();
      } catch (e) { toast(e.message, 4000); renderGpu(await api('/api/gpu-pack')); }
    };
  };
  const startGpuPoll = () => {
    clearInterval(gpuTimer);
    gpuTimer = setInterval(async () => {
      if (!$('#gpuInfo')) { clearInterval(gpuTimer); return; }
      let g;
      try { g = await api('/api/gpu-pack'); } catch (e) { return; }
      renderGpu(g);
      if (!g.running) {
        clearInterval(gpuTimer);
        if (g.ready) toast('显卡加速已启用，重启软件后生效', 5000);
        else if (g.error) toast(g.error, 6000);
      }
    }, 1500);
  };
  api('/api/gpu-pack').then(g => { renderGpu(g); if (g.running) startGpuPoll(); }).catch(() => {});

  $('#sData').onclick = () => api('/api/open-data', { method: 'POST', body: '{}' }).catch(() => {});

  const fmtSize = (b) => (!b || b <= 0) ? '0 KB'
    : b >= 1024 ** 3 ? (b / 1024 ** 3).toFixed(2) + ' GB'
    : b >= 1024 ** 2 ? (b / 1024 ** 2).toFixed(1) + ' MB'
    : Math.max(1, Math.round(b / 1024)) + ' KB';
  const loadUpStats = async () => {
    try {
      const u = await api('/api/uploads-stats');
      $('#upInfo').textContent = `上传副本 ${fmtSize(u.bytes)}（${u.count} 个文件，其中 ${u.unused_count} 个已废弃）`
        + ` · 残留项目目录 ${u.orphan_count} 个（${fmtSize(u.orphan_bytes)}）`
        + ` · 可释放约 ${fmtSize(u.unused_bytes + u.orphan_bytes)}`;
    } catch (e) { $('#upInfo').textContent = ''; }
  };
  loadUpStats();

  $('#sClean').onclick = async () => {
    const btn = $('#sClean');
    btn.disabled = true;
    try {
      const d = await api('/api/cleanup-uploads', { method: 'POST', body: JSON.stringify({ dry_run: true }) });
      if (!d.count && !d.orphan_count) { toast('没有可清理的文件'); return; }
      if (!confirm(`将清理：\n· 已废弃的上传副本 ${d.count} 个\n· 残留的项目目录 ${d.orphan_count} 个\n\n`
        + `合计释放约 ${fmtSize(d.bytes + d.orphan_bytes)}。\n`
        + `不会动你的原始视频、正在使用的项目和已生成的成片。继续？`)) return;
      const r = await api('/api/cleanup-uploads', { method: 'POST', body: JSON.stringify({ dry_run: false }) });
      toast(`已清理 ${r.count} 个文件、${r.orphan_count} 个残留目录，释放 ${fmtSize(r.bytes)}`);
      await loadUpStats();
    } catch (e) {
      toast(e.message, 4000);
    } finally {
      if (btn.isConnected) btn.disabled = false;
    }
  };
  $('#sQuit').onclick = () => quitFlow();
}

function modelLabel(k) {
  return ({ tiny: '极快', base: '较快', small: '均衡', medium: '较准',
            'large-v3': '最准', 'large-v3-turbo': '大模型加速' })[k] || '';
}

/* ---------------------------------------------------------------- 启动 */
window.addEventListener('error', (e) => {
  try { toast('界面出错：' + (e.message || e.error || '未知错误'), 6000); } catch (_) {}
});
window.addEventListener('unhandledrejection', (e) => {
  const r = e.reason;
  const msg = (r && (r.message || r)) || '未知错误';
  try { toast('操作失败：' + msg, 6000); } catch (_) {}
});

/* ---------------------------------------------------------------- 翻译 Skill */
async function loadSkills() {
  try { state.skills = (await api('/api/skills')).skills || []; } catch (e) { state.skills = []; }
  return state.skills;
}

function exportSkills() {
  const data = (state.skills || []).map(s => ({ name: s.name, content: s.content, kind: s.kind || 'translate' }));
  if (!data.length) return toast('还没有 Skill 可以导出');
  const blob = new Blob([JSON.stringify(data, null, 2)], { type: 'application/json' });
  const a = document.createElement('a');
  a.href = URL.createObjectURL(blob);
  a.download = '字幕工坊-翻译Skill.json';
  document.body.appendChild(a);
  a.click();
  setTimeout(() => { URL.revokeObjectURL(a.href); a.remove(); }, 3000);
}

/* 支持三种格式：
   1) JSON 数组/对象：[{name, content}] 或 {"skills":[...]}
   2) Markdown：## 名称 + 下面若干行内容
   3) 纯文本：整个文件算一个 Skill，文件名当名称 */
function parseSkillsText(text, filename) {
  const raw = (text || '').trim();
  if (!raw) return [];
  try {
    const j = JSON.parse(raw);
    const arr = Array.isArray(j) ? j : (Array.isArray(j.skills) ? j.skills : [j]);
    const out = arr.map(x => ({
      name: String(x.name || x.title || '').trim(),
      content: String(x.content || x.prompt || '').trim(),
      kind: String(x.kind || '').toLowerCase() === 'asr' ? 'asr' : 'translate',
    })).filter(x => x.name && x.content);
    if (out.length) return out;
  } catch (e) { /* 不是 JSON，继续 */ }
  // 看起来像 JSON 但解析失败 / 没有有效条目：不要再当成纯文本吞下去
  if (raw.startsWith('{') || raw.startsWith('[')) return [];
  if (/^##\s+/m.test(raw)) {
    const blocks = raw.split(/^##\s+/m).filter(b => b.trim());
    const out = blocks.map(b => {
      const lines = b.split(/\r?\n/);
      return { name: lines[0].trim(), content: lines.slice(1).join('\n').trim() };
    }).filter(x => x.name && x.content);
    if (out.length) return out;
  }
  const name = (filename || '导入的 Skill').replace(/\.[^.]+$/, '').slice(0, 60);
  return [{ name, content: raw }];
}

function importSkillsDialog() {
  const root = $('#modalRoot');
  root.innerHTML = `
    <div class="modal-mask">
      <div class="modal" style="width:min(640px,94vw)">
        <div class="modal-head"><h3>导入翻译 Skill</h3>
          <p>支持 JSON 数组、Markdown（## 名称）、或纯文本（整个文件算一个）</p></div>
        <div class="modal-body">
          <div class="pick-drop" id="skDrop">
            <div style="font-size:26px;line-height:1">📄</div>
            <div style="margin-top:8px;font-weight:600">选择文件（.json / .txt / .md）</div>
            <div class="muted" style="font-size:12px;margin-top:4px">也可以直接把文件拖进来</div>
          </div>
          <input type="file" id="skFile" class="hidden" accept=".json,.txt,.md,.markdown,application/json,text/plain">
          <div class="field" style="margin-top:12px">
            <label>或者直接粘贴内容</label>
            <textarea class="input" id="skText" rows="5"
              placeholder="[{&quot;name&quot;:&quot;短剧口语化&quot;,&quot;content&quot;:&quot;译文口语化、用短句…&quot;}]"></textarea>
          </div>
          <div class="hint">同名 Skill 会更新内容，不会重复创建；一次最多导入 200 个。</div>
        </div>
        <div class="modal-foot">
          <button class="btn" id="skCancel">取消</button>
          <div class="grow"></div>
          <button class="btn primary" id="skOk">导入</button>
        </div>
      </div>
    </div>`;
  const close = () => { root.innerHTML = ''; skillsDialog(); };
  $('#skCancel').onclick = close;
  const doImport = async (text, filename) => {
    const items = parseSkillsText(text, filename);
    if (!items.length) return toast('没解析出 Skill，检查一下格式', 5000);
    try {
      const r = await api('/api/skills/import', { method: 'POST', body: JSON.stringify({ items }) });
      await loadSkills();
      root.innerHTML = '';
      skillsDialog();
      toast(`导入完成：新增 ${r.added} 个，更新 ${r.updated} 个`, 5000);
    } catch (e) { toast(e.message, 5000); }
  };
  const readFile = (file) => {
    const reader = new FileReader();
    reader.onload = () => doImport(String(reader.result || ''), file.name);
    reader.onerror = () => toast('读不了这个文件', 5000);
    reader.readAsText(file, 'utf-8');
  };
  $('#skDrop').onclick = () => $('#skFile').click();
  $('#skFile').onchange = (e) => {
    const f = (e.target.files || [])[0];
    if (f) readFile(f);
  };
  const dz = $('#skDrop');
  dz.ondragover = (e) => { e.preventDefault(); dz.classList.add('over'); };
  dz.ondragleave = () => dz.classList.remove('over');
  dz.ondrop = (e) => {
    e.preventDefault(); dz.classList.remove('over');
    const f = (e.dataTransfer.files || [])[0];
    if (f) readFile(f);
  };
  $('#skOk').onclick = () => {
    const text = $('#skText').value.trim();
    if (!text) return toast('先选文件或粘贴内容');
    doImport(text, '粘贴导入.txt');
  };
}

function skillsDialog() {
  const root = $('#modalRoot');
  const list = state.skills || [];
  const rows = list.map(sk => `
    <div class="skill-row" data-id="${sk.id}">
      <div class="skill-name">${esc(sk.name)}
        <span class="chip" style="margin-left:6px;font-size:10.5px">${sk.kind === 'asr' ? '识别' : '翻译'}</span></div>
      <div class="skill-body muted">${esc(sk.content)}</div>
      <div class="skill-acts">
        <button class="btn sm" data-act="edit">编辑</button>
        <button class="btn sm ghost" data-act="del" style="color:#d64545">删除</button>
      </div>
    </div>`).join('') || '<div class="muted" style="font-size:12px">还没有 Skill，先新建一个</div>';
  root.innerHTML = `
    <div class="modal-mask">
      <div class="modal" style="width:min(720px,94vw)">
        <div class="modal-head"><h3>翻译 Skill</h3>
          <p>可复用的翻译风格或纪律，项目/视频设置里可以直接选</p></div>
        <div class="modal-body">
          <div id="skillList">${rows}</div>
          <div class="field" style="margin-top:16px">
            <label id="skillFormTitle">新建 Skill</label>
            <div class="row2">
              <div class="field" style="margin-top:0"><label>名称</label>
                <input class="input" id="skillName" placeholder="例如：短剧口语化"></div>
              <div class="field" style="margin-top:0"><label>用途</label>
                <select class="input" id="skillKind">
                  <option value="translate">翻译 Skill</option>
                  <option value="asr">识别 Skill（语音识别提示词）</option>
                </select></div>
            </div>
            <textarea class="input" id="skillContent" rows="3" style="margin-top:8px"
              placeholder="内容，例如：译文口语化、用短句，不要书面语，保留语气词。"></textarea>
          </div>
        </div>
        <div class="modal-foot">
          <button class="btn ghost" id="skillImport">导入…</button>
          <button class="btn ghost" id="skillExport">导出</button>
          <div class="grow"></div>
          <button class="btn" id="skillClose">关闭</button>
          <button class="btn primary" id="skillSave">新建</button>
        </div>
      </div>
    </div>`;
  let editing = '';
  const reset = () => { editing = ''; $('#skillName').value = ''; $('#skillContent').value = ''; $('#skillFormTitle').textContent = '新建 Skill'; $('#skillSave').textContent = '新建'; };
  $('#skillClose').onclick = async () => {
    root.innerHTML = '';
    await loadSkills();
    refreshSkillSelects();
  };
  if ($('#skillExport')) $('#skillExport').onclick = exportSkills;
  if ($('#skillImport')) $('#skillImport').onclick = () => importSkillsDialog();
  $('#skillSave').onclick = async () => {
    const name = $('#skillName').value.trim();
    const content = $('#skillContent').value.trim();
    if (!name || !content) return toast('名称和内容都要填');
    try {
      const kind = $('#skillKind') ? $('#skillKind').value : 'translate';
      if (editing) {
        await api(`/api/skills/${editing}/update`, { method: 'POST', body: JSON.stringify({ name, content, kind }) });
      } else {
        await api('/api/skills', { method: 'POST', body: JSON.stringify({ name, content, kind }) });
      }
      await loadSkills();
      const scroll = root.scrollTop;
      skillsDialog();
      toast(editing ? '已保存' : '已新建');
    } catch (e) { toast(e.message, 5000); }
  };
  $$('#skillList .skill-row').forEach(row => {
    const id = row.dataset.id;
    const sk = list.find(x => x.id === id);
    row.querySelector('[data-act=edit]').onclick = () => {
      editing = id;
      $('#skillName').value = sk.name;
      $('#skillContent').value = sk.content;
      if ($('#skillKind')) $('#skillKind').value = sk.kind === 'asr' ? 'asr' : 'translate';
      $('#skillFormTitle').textContent = '编辑 Skill';
      $('#skillSave').textContent = '保存修改';
      $('#skillName').focus();
    };
    row.querySelector('[data-act=del]').onclick = async () => {
      if (!confirm(`删除 Skill「${sk.name}」？用到它的项目会退回默认提示词。`)) return;
      await api(`/api/skills/${id}/delete`, { method: 'POST', body: '{}' });
      await loadSkills();
      skillsDialog();
      toast('已删除');
    };
  });
}



/* ------------------------------------------------------------ 在线视频下载 */
function downloadView() {
  stopJobPoll();
  state.view = 'download';
  syncAssistantVisibility();
  const main = $('#main');
  main.innerHTML = `
    <div class="page-head" style="display:flex;align-items:center;gap:12px;margin-bottom:14px">
      <div>
        <h1 style="margin:0;font-size:22px">在线视频下载</h1>
        <div class="hint" style="margin-top:4px">粘贴 B 站 / YouTube 等链接，下载完可直接建项目做字幕。</div>
      </div>
      <div class="grow"></div>
      <button class="btn sm" id="dlBack">← 返回首页</button>
      <button class="btn sm" id="dlInstall">下载 / 更新 yt-dlp</button>
    </div>
    <div class="card" style="padding:20px 22px">
      <div class="field">
        <label>视频链接（一行一个）</label>
        <textarea class="input" id="dlUrls" rows="4"
          placeholder="https://www.bilibili.com/video/BV1xx411c7mD&#10;https://www.youtube.com/watch?v=..."></textarea>
      </div>
      <div class="row2">
        <div class="field"><label>清晰度</label>
          <select class="input" id="dlQuality">
            <option value="best">最佳（自动合并 mp4）</option>
            <option value="1080">1080p 以内</option>
            <option value="720">720p 以内</option>
            <option value="audio">仅音频</option>
          </select>
        </div>
        <div class="field"><label>下载后翻译成</label>
          <select class="input" id="dlDst">
            <option value="">不翻译（只识别）</option>
            <option value="zh">中文</option>
            <option value="en">英文</option>
            <option value="ja">日文</option>
            <option value="ko">韩文</option>
          </select>
        </div>
      </div>
      <div class="row2">
        <div class="field"><label>Cookie 文件（可选，通常不用填）</label>
          <input class="input" id="dlCookies" placeholder="例如 D:\\cookies\\bilibili.txt">
          <div class="hint">只有“登录才能看”的视频才需要。优先用右下角「浏览器 Cookie」直接读登录状态；
 要手动导出时，Netscape 格式的 cookies.txt 请参考项目 README 的「在线视频下载」说明。
            Cookie 等于登录凭证，只存本机、不要分享。</div>
        </div>
        <div class="field"><label class="flex" style="font-size:13px;margin-top:26px">
          <input type="checkbox" id="dlAuto" checked> 下载完自动创建项目</label>
          <label class="flex" style="font-size:13px;margin-top:8px">
            <input type="checkbox" id="dlSubs" checked> 有官方字幕就跳过识别（不翻译时）</label>
          <label class="flex" style="font-size:13px;margin-top:8px">
            <input type="checkbox" id="dlPlaylist"> 下载整个播放列表 / 多 P</label>
          <div class="row2" style="margin-top:8px">
            <div class="field"><label style="font-size:12px">下载引擎</label>
              <select class="input" id="dlEngine">
                <option value="auto">自动（推荐：小红书/快手走 lux，其余 yt-dlp）</option>
                <option value="lux">lux（抖音/小红书备用）</option>
              </select>
            </div>
            <div class="field"><label style="font-size:12px">浏览器 Cookie（免导出）</label>
              <select class="input" id="dlCookieBrowser">
                <option value="">不用</option>
                <option value="edge">Edge</option>
                <option value="chrome">Chrome</option>
                <option value="firefox">Firefox</option>
              </select>
            </div>
          </div>
          <div class="field" style="margin-top:8px"><label style="font-size:12px">官方字幕语言</label>
            <select class="input" id="dlSubLangs">
              <option value="auto">自动（中 / 英 / 日 / 韩）</option>
              <option value="zh">中文</option>
              <option value="en">英文</option>
              <option value="ja">日文</option>
              <option value="ko">韩文</option>
              <option value="all">全部语言</option>
            </select>
          </div>
        </div>
      </div>
      <div class="hint" id="dlStatus" style="margin-top:6px">检查 yt-dlp…</div>
      <div class="flex" style="margin-top:10px">
        <button class="btn primary" id="dlStart">开始下载</button>
        <span class="muted" id="dlMsg" style="font-size:12px"></span>
      </div>
    </div>
    <div class="section-title" style="margin-top:22px">下载任务</div>
    <div id="dlJobs" style="margin-top:10px"></div>
    <div class="hint" style="margin-top:16px;color:#8a6d3b">
      仅用于下载你有权使用的内容；下载平台视频可能受平台条款和版权限制，请自行确认授权。
    </div>`;

  const msg = (t) => { const el = $('#dlMsg'); if (el) el.textContent = t || ''; };
  $('#dlInstall').onclick = async () => {
    try {
      await api('/api/download/install', { method: 'POST', body: '{}' });
      msg('已开始下载 yt-dlp…');
      refreshDownload();
    } catch (e) { msg(e.message); }
  };
  $('#dlBack').onclick = () => { setView('home'); homeView(); };
  $('#dlStart').onclick = async () => {
    const urls = $('#dlUrls').value.split(/\r?\n/).map(x => x.trim()).filter(Boolean);
    if (!urls.length) { toast('先粘贴视频链接'); return; }
    const btn = $('#dlStart');
    btn.disabled = true;
    try {
      const r = await api('/api/download', {
        method: 'POST',
        body: JSON.stringify({
          urls, quality: $('#dlQuality').value, dst_lang: $('#dlDst').value,
          cookies: $('#dlCookies').value.trim(), auto_project: $('#dlAuto').checked,
          subs: $('#dlSubs').checked, playlist: $('#dlPlaylist').checked,
          sub_langs: $('#dlSubLangs').value, engine: $('#dlEngine').value,
          cookie_browser: $('#dlCookieBrowser').value,
        }),
      });
      $('#dlUrls').value = '';
      msg(r.ids && r.ids.length ? `已加入 ${r.ids.length} 个下载任务` : '没有有效链接');
      refreshDownload();
    } catch (e) { toast(e.message, 5000); }
    finally { btn.disabled = false; }
  };
  refreshDownload();
}

async function refreshDownload() {
  const box = $('#dlJobs');
  if (!box) { clearInterval(state.dlTimer); state.dlTimer = null; return; }
  let d;
  try { d = await api('/api/download'); } catch (e) { return; }
  const st = $('#dlStatus');
  const inst = d.install || {};
  if (st) {
    if (inst.running) {
      st.textContent = `正在下载 yt-dlp：${Math.round((inst.progress || 0) * 100)}% ${inst.message || ''}`;
    } else if (inst.error) {
      st.textContent = `yt-dlp 下载失败：${inst.error}`;
    } else if (d.ready) {
      st.textContent = `yt-dlp 已就绪（版本 ${d.version || '未知'}）`
        + (d.lux_ready ? ' · lux 已就绪（抖音/小红书）' : ' · 抖音/小红书首次使用时自动装 lux');
    } else {
      st.textContent = 'yt-dlp 未安装：第一次下载视频时会自动装，也可以点右上角手动下载。';
    }
  }
  const jobs = d.jobs || [];
  if (!jobs.length) {
    box.innerHTML = '<div class="hint">还没有下载任务。</div>';
  } else {
    box.innerHTML = jobs.map(j => {
      const pct = Math.round((j.progress || 0) * 100);
      const statusText = {
        queued: '排队中', downloading: '下载中', done: '已完成',
        failed: '失败', cancelled: '已取消',
      }[j.status] || j.status;
      const chip = j.status === 'done' ? 'ok' : j.status === 'failed' ? 'bad'
        : j.status === 'cancelled' ? '' : 'warn';
      const title = esc(j.title || j.url);
      let sub = j.status === 'downloading'
        ? `${esc(j.speed || '')} ${j.eta ? '· 剩余 ' + esc(j.eta) : ''}`
        : j.error ? `<span style="color:#d64545">${esc(j.error)}</span>`
        : esc(j.url);
      if (j.status === 'done' && j.subtitle_used) {
        sub += ` · <span style="color:#1a7f37">已用官方字幕（${j.subtitle_count || 0} 条，跳过识别）</span>`;
      } else if (j.status === 'done' && j.count > 1) {
        sub += ` · 共 ${j.count} 个视频`;
      }
      let btns = '';
      if (j.status === 'downloading' || j.status === 'queued') {
        btns += `<button class="btn sm" data-dlcancel="${j.id}">取消</button>`;
      } else if (j.status === 'failed' || j.status === 'cancelled') {
        btns += `<button class="btn sm" data-dlretry="${j.id}">重试</button>`;
      } else if (j.status === 'done' && j.collection_id) {
        btns += `<button class="btn sm" data-dlopen="${j.collection_id}">打开项目</button>`;
      }
      return `<div class="card" style="padding:12px 14px;margin-bottom:8px">
        <div class="flex" style="gap:8px;align-items:center">
          <div style="min-width:0;flex:1">
            <div style="font-weight:600;font-size:13.5px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${title}</div>
            <div class="hint" style="margin:2px 0 0">${sub}</div>
          </div>
          <span class="chip ${chip}">${statusText}</span>${btns}
        </div>
        <div class="bar" style="margin-top:8px"><i style="width:${pct}%"></i></div>
        <div class="hint" style="margin-top:3px">${pct}%</div>
      </div>`;
    }).join('');
    box.querySelectorAll('[data-dlcancel]').forEach(b => {
      b.onclick = async () => {
        try { await api('/api/download/cancel', { method: 'POST', body: JSON.stringify({ id: b.dataset.dlcancel }) }); }
        catch (e) { toast(e.message); }
        refreshDownload();
      };
    });
    box.querySelectorAll('[data-dlretry]').forEach(b => {
      b.onclick = async () => {
        try { await api('/api/download/retry', { method: 'POST', body: JSON.stringify({ id: b.dataset.dlretry }) }); }
        catch (e) { toast(e.message); }
        refreshDownload();
      };
    });
    box.querySelectorAll('[data-dlopen]').forEach(b => {
      b.onclick = async () => {
        await loadProjects();
        openCollection(b.dataset.dlopen);
      };
    });
  }
  const active = jobs.some(j => j.status === 'queued' || j.status === 'downloading');
  if (active || inst.running) {
    clearInterval(state.dlTimer);
    state.dlTimer = setInterval(refreshDownload, 1200);
  } else {
    clearInterval(state.dlTimer);
    state.dlTimer = null;
  }
}


/* ------------------------------------------------------------ AI 助手抽屉 */
function toggleAssistant(force) {
  if (state.view !== 'review' && force !== false) return;
  const el = $('#aiPanel');
  if (!el) return;
  const show = force === undefined ? el.classList.contains('hidden') : !!force;
  el.classList.toggle('hidden', !show);
  if (show) renderAssistant();
}

function openAssistantConfig() {
  const root = $('#modalRoot');
  if (!root) return;
  const a = (state.settings && state.settings.assistant) || {};
  const cur = String(a.provider || '');
  const defaults = {
    ollama: { base_url: 'http://127.0.0.1:11434/v1', model: 'qwen2.5:7b' },
    openai: { base_url: 'https://api.deepseek.com/v1', model: 'deepseek-chat' },
    doubao: { base_url: 'https://ark.cn-beijing.volces.com/api/v3', model: '' },
    qwen: { base_url: 'https://dashscope.aliyuncs.com/compatible-mode/v1', model: 'qwen-plus' },
    gemini: { base_url: 'https://generativelanguage.googleapis.com/v1beta/openai/', model: 'gemini-2.0-flash' },
  };
  root.innerHTML = `
    <div class="modal-mask">
      <div class="modal" style="width:min(620px,94vw)">
        <div class="modal-head"><h3>AI 助手接口</h3>
          <p>只影响 AI 助手，不影响翻译服务；留空则跟随翻译服务</p></div>
        <div class="modal-body">
          <div class="field"><label>接口类型</label>
            <select class="input" id="aiCfgProvider">
              <option value="" ${cur === '' ? 'selected' : ''}>跟随 AI 助手默认（推荐）/ 翻译服务</option>
              <option value="ollama" ${cur === 'ollama' ? 'selected' : ''}>本地 Ollama</option>
              <option value="openai" ${cur === 'openai' ? 'selected' : ''}>OpenAI 兼容 / DeepSeek / 硅基流动</option>
              <option value="doubao" ${cur === 'doubao' ? 'selected' : ''}>豆包 / 火山方舟</option>
              <option value="qwen" ${cur === 'qwen' ? 'selected' : ''}>通义千问 / DashScope</option>
              <option value="gemini" ${cur === 'gemini' ? 'selected' : ''}>Google Gemini</option>
            </select>
            <div class="hint">Ollama 需要保持运行；云端接口需要填 API Key。
              “跟随”会优先用这里的地址/模型；助手文字对话和“测试连接”用同一套配置。
              看画面总结使用单独的“画面理解”设置。</div>
          </div>
          <div class="row2">
            <div class="field"><label>接口地址</label>
              <input class="input" id="aiCfgBase" placeholder="http://127.0.0.1:11434/v1" value="${esc(a.base_url || '')}"></div>
            <div class="field"><label>模型名</label>
              <input class="input" id="aiCfgModel" placeholder="qwen2.5:7b" value="${esc(a.model || '')}"></div>
          </div>
          <div class="field"><label>API Key（Ollama 可留空）</label>
            <input class="input" id="aiCfgKey" type="password" placeholder="sk-..." value="${esc(a.api_key || '')}">
            <div class="hint">只保存在本机 data/settings.json，不会上传。</div>
          </div>
          <div class="row2">
            <div class="field"><label>超时（秒）</label>
              <input class="input" id="aiCfgTimeout" type="number" min="5" max="600" value="${Number(a.timeout || 300)}"></div>
            <div class="field"><label>回答随机性（temperature）</label>
              <input class="input" id="aiCfgTemp" type="number" min="0" max="2" step="0.1" value="${Number(a.temperature ?? 0.2)}">
              <div class="hint">0 = 更固定、严谨；0.2 适合检查字幕；0.7 以上更发散。不是“温度”，是回答的随机程度，建议保持 0.2。</div>
            </div>
          </div>
          <div class="hint" id="aiCfgInfo">保存后，AI 助手会使用这里的接口；翻译服务仍按「设置 → 翻译服务」走。</div>
        </div>
        <div class="modal-foot">
          <button class="btn" id="aiCfgCancel">取消</button>
          <button class="btn" id="aiCfgTest">测试连接</button>
          <button class="btn primary" id="aiCfgSave">保存</button>
        </div>
      </div>
    </div>`;
  const cfg = () => ({
    provider: $('#aiCfgProvider').value,
    base_url: $('#aiCfgBase').value.trim(),
    model: $('#aiCfgModel').value.trim(),
    api_key: $('#aiCfgKey').value,
    timeout: Number($('#aiCfgTimeout').value || 300),
    temperature: Number($('#aiCfgTemp').value || 0.2),
  });
  const sync = () => {
    const follow = !$('#aiCfgProvider').value;
    for (const id of ['aiCfgBase', 'aiCfgModel', 'aiCfgKey', 'aiCfgTimeout', 'aiCfgTemp']) {
      const el = $('#' + id);
      if (el) el.disabled = follow;
    }
  };
  $('#aiCfgProvider').onchange = () => {
    const p = $('#aiCfgProvider').value;
    const d = defaults[p];
    if (d) {
      if (!$('#aiCfgBase').value.trim()) $('#aiCfgBase').value = d.base_url;
      if (!$('#aiCfgModel').value.trim()) $('#aiCfgModel').value = d.model;
    }
    sync();
  };
  sync();
  $('#aiCfgCancel').onclick = () => { root.innerHTML = ''; };
  $('#aiCfgTest').onclick = async () => {
    const info = $('#aiCfgInfo');
    const btn = $('#aiCfgTest');
    btn.disabled = true;
    info.textContent = '测试中…';
    try {
      const r = await api('/api/assistant/test', {
        method: 'POST',
        body: JSON.stringify({ assistant: cfg().provider ? cfg() : {} }),
      });
      info.textContent = '连接成功：' + (r.reply || '可用');
    } catch (e) {
      info.textContent = '连接失败：' + e.message;
    } finally {
      btn.disabled = false;
    }
  };
  $('#aiCfgSave').onclick = async () => {
    const btn = $('#aiCfgSave');
    btn.disabled = true;
    try {
      const r = await api('/api/settings', {
        method: 'POST',
        body: JSON.stringify({ assistant: cfg() }),
      });
      state.settings = r;
      root.innerHTML = '';
      toast('AI 助手接口已保存');
    } catch (e) {
      toast('保存失败：' + e.message, 4000);
    } finally {
      btn.disabled = false;
    }
  };
}

function aiProject() {
  return state.data && state.data.project ? state.data.project : null;
}

function renderAssistant() {
  const el = $('#aiPanel');
  if (!el) return;
  const p = aiProject();
  const msgs = state.aiMessages || [];
  el.innerHTML = `
    <div class="ai-head">
      <div><b>🤖 AI 助手</b><span class="muted" style="font-size:11.5px;margin-left:8px">只给建议，应用前可勾选</span></div>
      <div class="flex" style="gap:4px">
        <button class="btn sm ghost" id="aiCfgBtn" title="AI 助手接口设置">⚙</button>
        <button class="btn sm ghost" id="aiClose">×</button>
      </div>
    </div>
    <div class="ai-ctx">${p ? `当前项目：<b>${esc(p.name)}</b> · ${esc(p.status || '')}` : '先打开一个视频项目，再问助手。'}</div>
    <div class="ai-msgs" id="aiMsgs">
      ${msgs.length ? msgs.map((m, mi) => `
        <div class="ai-msg ${m.role}">
          ${m.pending
            ? `<div class="ai-bubble ai-thinking"><span class="spin"></span> 思考中…
                 <button class="btn sm ghost" data-ai-cancel style="margin-left:8px">取消</button></div>`
            : `<div class="ai-bubble">${esc(m.content || '')}</div>`}
          ${(m.frames || []).length ? `<div style="display:flex;gap:6px;overflow:auto;margin-top:6px">
            ${(m.frames || []).map(f => `<div data-seek="${Number(f.time) || 0}"
              style="cursor:pointer;flex:0 0 116px">
              <img src="${mediaUrl(f.url)}" alt="" style="width:116px;height:66px;object-fit:cover;border-radius:6px;display:block">
              <div class="muted" style="font-size:10.5px;margin-top:2px">${String(Math.floor((Number(f.time)||0)/60)).padStart(2,'0')}:${String(Math.floor((Number(f.time)||0)%60)).padStart(2,'0')}</div>
            </div>`).join('')}
          </div>` : ''}
          ${(m.proposals || []).map((prop, pi) => `
            <div class="ai-prop" data-mi="${mi}" data-pi="${pi}">
              <div class="ai-prop-title">${prop.field === 'source' ? '原文修改建议' : '译文修改建议'}（${prop.changes.length} 条）</div>
              ${prop.changes.map((c, ci) => `
                <label class="ai-change">
                  <input type="checkbox" class="ai-pick" data-i="${ci}" checked>
                  <div style="min-width:0">
                    <div class="ai-old">${diffHtml(c.old, c.new).oldHtml}</div>
                    <div class="ai-new">${diffHtml(c.old, c.new).newHtml}</div>
                  </div>
                </label>`).join('')}
              <div class="flex" style="margin-top:6px"><button class="btn sm primary" data-ai-apply="${mi}:${pi}">应用勾选</button></div>
            </div>`).join('')}
        </div>`).join('') : '<div class="hint">可以问：检查当前项目的异常、解释选中的问题、统一术语、把某几条改口语化。</div>'}
    </div>
    <div class="ai-quick">
      <button class="btn sm" data-ai-vision="brief">看画面总结</button>
      <button class="btn sm" data-ai-vision="detailed">详细画面</button>
      <button class="btn sm" data-ai-vision-at="1">分析当前画面</button>
      <button class="btn sm" data-ai-summary="brief">总结内容</button>
      <button class="btn sm" data-ai-summary="detailed">详细总结</button>
      <button class="btn sm" data-ai-q="检查当前项目里所有异常，并给出修改建议">检查异常</button>
      <button class="btn sm" data-ai-q="__selected__">解释选中</button>
      <button class="btn sm" data-ai-q="检查整篇译文的术语是否统一，给出修改建议">术语统一</button>
    </div>
    <div class="ai-input">
      <textarea class="input" id="aiInput" rows="3" placeholder="问点什么…（Enter 发送，Shift+Enter 换行）"></textarea>
      <button class="btn ${state.aiBusy ? '' : 'primary'}" id="aiSend">${state.aiBusy ? '取消思考' : '发送'}</button>
    </div>`;
  $('#aiClose').onclick = () => toggleAssistant(false);
  $('#aiCfgBtn').onclick = () => openAssistantConfig();
  el.querySelectorAll('[data-seek]').forEach(node => {
    node.onclick = () => {
      const v = $('#video');
      if (v) {
        v.currentTime = Number(node.dataset.seek) || 0;
        v.play().catch(() => {});
      }
    };
  });
  const box = $('#aiMsgs');
  if (box) box.scrollTop = box.scrollHeight;
  const input = $('#aiInput');
  const pendingIndex = () => state.aiMessages.findLastIndex(m => m && m.pending);
  const finishThinking = (payload) => {
    const i = pendingIndex();
    if (i >= 0) state.aiMessages[i] = { ...payload, pending: false };
    else state.aiMessages.push({ ...payload, pending: false });
  };
  const cancelThinking = () => {
    if (state.aiAbort) {
      try { state.aiAbort.abort(); } catch (e) {}
    }
    state.aiAbort = null;
    state.aiBusy = false;
    const i = pendingIndex();
    if (i >= 0) {
      state.aiMessages[i] = { role: 'assistant', content: '已取消', pending: false,
                              projectId: state.aiMessages[i].projectId };
    }
    renderAssistant();
  };
  el.querySelectorAll('[data-ai-cancel]').forEach(b => b.onclick = cancelThinking);
  const send = async () => {
    if (state.aiBusy) return cancelThinking();
    const text = input.value.trim();
    if (!text) return;
    const p2 = aiProject();
    if (!p2) return toast('先打开一个视频项目');
    // 会话按项目隔离：切项目后旧建议不能再混进来
    if (state.aiProjectId !== p2.id) {
      state.aiMessages = [];
      state.aiProjectId = p2.id;
    }
    let selected = [];
    if (state.view === 'review' && state.data && state.data.segments) {
      const cur = visibleSegs()[state.active];
      if (cur) selected = [cur.id];
    }
    state.aiMessages.push({role: 'user', content: text, projectId: p2.id});
    const controller = new AbortController();
    state.aiAbort = controller;
    state.aiBusy = true;
    state.aiMessages.push({role: 'assistant', content: '思考中…', pending: true,
                           projectId: p2.id});
    renderAssistant();
    try {
      const r = await api('/api/assistant/chat', {
        method: 'POST',
        signal: controller.signal,
        body: JSON.stringify({
          project_id: p2.id,
          messages: state.aiMessages.filter(m => !m.pending)
            .map(m => ({role: m.role, content: m.content})),
          selected_ids: selected,
        }),
      });
      if (state.aiProjectId !== p2.id) return;   // 请求期间切了项目，丢弃旧回复
      const proposals = (r.proposals || []).filter(
        x => x && Array.isArray(x.changes) && x.changes.length);
      finishThinking({role: 'assistant', content: r.reply || '(没有回复)',
                      proposals, projectId: p2.id});
    } catch (e) {
      if (e && e.name === 'AbortError') return;
      if (state.aiProjectId === p2.id) {
        finishThinking({role: 'assistant', content: '出错了：' + e.message,
                        projectId: p2.id});
      }
    } finally {
      if (state.aiAbort === controller) state.aiAbort = null;
      state.aiBusy = false;
      renderAssistant();
    }
  };
  const sendBtn = $('#aiSend');
  if (sendBtn) sendBtn.onclick = send;
  if (input) {
    input.onkeydown = (e) => {
      if (e.isComposing || e.keyCode === 229) return;   // 中文输入法选词的回车
      if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); send(); }
    };
    input.focus();
  }
  el.querySelectorAll('[data-ai-vision]').forEach(b => {
    b.onclick = async () => {
      const p2 = aiProject();
      if (!p2) return toast('先打开一个视频项目');
      if (state.aiBusy) return;
      if (state.aiProjectId !== p2.id) {
        state.aiMessages = [];
        state.aiProjectId = p2.id;
      }
      const detailed = b.dataset.aiVision === 'detailed';
      state.aiMessages.push({role: 'user', content: detailed ? '详细看画面总结这个视频' : '看画面总结这个视频'});
      const controller = new AbortController();
      state.aiAbort = controller;
      state.aiBusy = true;
      state.aiMessages.push({role: 'assistant', content: '思考中…', pending: true,
                             projectId: p2.id});
      renderAssistant();
      try {
        const r = await api('/api/assistant/vision-summary', {
          method: 'POST',
          signal: controller.signal,
          body: JSON.stringify({ project_id: p2.id, style: detailed ? 'detailed' : 'brief' }),
        });
        if (state.aiProjectId !== p2.id) return;
        finishThinking({role: 'assistant', content: r.reply || '(没有返回画面总结)',
                        frames: r.frames || [], projectId: p2.id});
      } catch (e) {
        if (e && e.name === 'AbortError') return;
        if (state.aiProjectId === p2.id) {
          finishThinking({role: 'assistant', content: '画面总结失败：' + e.message,
                          projectId: p2.id});
        }
      } finally {
        if (state.aiAbort === controller) state.aiAbort = null;
        state.aiBusy = false;
        renderAssistant();
      }
    };
  });
  el.querySelectorAll('[data-ai-vision-at]').forEach(b => {
    b.onclick = async () => {
      const p2 = aiProject();
      if (!p2) return toast('先打开一个视频项目');
      const v = $('#video');
      if (!v) return toast('当前没有视频画面');
      if (state.aiBusy) return;
      if (state.aiProjectId !== p2.id) {
        state.aiMessages = [];
        state.aiProjectId = p2.id;
      }
      const at = Number(v.currentTime) || 0;
      state.aiMessages.push({role: 'user', content: `分析当前画面（${Math.floor(at / 60)}:${String(Math.floor(at % 60)).padStart(2, '0')}）`});
      const controller = new AbortController();
      state.aiAbort = controller;
      state.aiBusy = true;
      state.aiMessages.push({role: 'assistant', content: '思考中…', pending: true,
                             projectId: p2.id});
      renderAssistant();
      try {
        const r = await api('/api/assistant/vision-analyze', {
          method: 'POST',
          signal: controller.signal,
          body: JSON.stringify({ project_id: p2.id, time: at }),
        });
        if (state.aiProjectId !== p2.id) return;
        finishThinking({role: 'assistant', content: r.reply || '(没有返回画面分析)',
                        frames: r.frame ? [r.frame] : [], projectId: p2.id});
      } catch (e) {
        if (e && e.name === 'AbortError') return;
        if (state.aiProjectId === p2.id) {
          finishThinking({role: 'assistant', content: '画面分析失败：' + e.message,
                          projectId: p2.id});
        }
      } finally {
        if (state.aiAbort === controller) state.aiAbort = null;
        state.aiBusy = false;
        renderAssistant();
      }
    };
  });
  el.querySelectorAll('[data-ai-summary]').forEach(b => {
    b.onclick = async () => {
      const p2 = aiProject();
      if (!p2) return toast('先打开一个视频项目');
      if (state.aiBusy) return;
      if (state.aiProjectId !== p2.id) {
        state.aiMessages = [];
        state.aiProjectId = p2.id;
      }
      const detailed = b.dataset.aiSummary === 'detailed';
      state.aiMessages.push({role: 'user', content: detailed ? '详细总结这个视频的内容' : '总结这个视频的内容'});
      const controller = new AbortController();
      state.aiAbort = controller;
      state.aiBusy = true;
      state.aiMessages.push({role: 'assistant', content: '思考中…', pending: true,
                             projectId: p2.id});
      renderAssistant();
      try {
        const r = await api('/api/assistant/summary', {
          method: 'POST',
          signal: controller.signal,
          body: JSON.stringify({ project_id: p2.id, style: detailed ? 'detailed' : 'brief' }),
        });
        if (state.aiProjectId !== p2.id) return;
        finishThinking({role: 'assistant', content: r.reply || '(没有返回总结)',
                        projectId: p2.id});
      } catch (e) {
        if (e && e.name === 'AbortError') return;
        if (state.aiProjectId === p2.id) {
          finishThinking({role: 'assistant', content: '总结失败：' + e.message,
                          projectId: p2.id});
        }
      } finally {
        if (state.aiAbort === controller) state.aiAbort = null;
        state.aiBusy = false;
        renderAssistant();
      }
    };
  });
  el.querySelectorAll('[data-ai-q]').forEach(b => {
    b.onclick = () => {
      if (!aiProject()) return toast('先打开一个视频项目');
      let q = b.dataset.aiQ;
      if (q === '__selected__') {
        const cur = (state.view === 'review' && state.data && state.data.segments)
          ? visibleSegs()[state.active] : null;
        const flags = String((cur && cur.flags) || '').trim();
        q = flags
          ? `解释当前选中这条为什么被系统标记异常（标记：${flags}），怎么改？`
          : '当前选中这条没有被系统标记异常。请检查它有没有潜在的错译、漏译、术语或长度问题；如果没问题就直接说没问题，不要凭空说它被标记异常。';
      }
      if (input) { input.value = q; send(); }
    };
  });
  el.querySelectorAll('button[data-ai-apply]').forEach(btn => {
    btn.onclick = async () => {
      const [mi, pi] = String(btn.dataset.aiApply).split(':').map(Number);
      const msg = state.aiMessages[mi];
      const prop = msg && msg.proposals ? msg.proposals[pi] : null;
      if (!prop) return;
      const p2 = aiProject();
      if (!p2) return;
      if (msg.projectId && msg.projectId !== p2.id) {
        return toast('这条建议属于另一个项目，请重新向当前项目的 AI 助手提问');
      }
      const card = btn.closest('.ai-prop');
      const picked = Array.from(card.querySelectorAll('.ai-pick'))
        .filter(b => b.checked).map(b => prop.changes[+b.dataset.i]);
      if (!picked.length) return toast('没有勾选任何修改');
      if (state.view === 'review') pushHistory();
      try {
        await api(`/api/projects/${p2.id}/segments`, {
          method: 'POST',
          body: JSON.stringify({ updates: picked.map(c => ({
            id: c.id, [prop.field]: c.new, status: 'edited',
          })) }),
        });
        if (state.view === 'review') await reload();
        toast(`已应用 ${picked.length} 条修改`);
      } catch (e) { toast(e.message, 5000); }
    };
  });
}

function scheduleUpdateCheck() {
  const app = (state.settings && state.settings.app) || {};
  clearTimeout(state.updateTimer);
  if (!app.auto_check_update || !app.update_url) return;
  state.updateTimer = setTimeout(async () => {
    if (state.view === 'settings') return;   // 设置页自己会检查，别重复弹
    try {
      const r = await api('/api/update/check', {
        method: 'POST', body: JSON.stringify({ url: app.update_url }),
      });
      if (r.has_update) toast(`发现新版本 ${r.latest}，可在设置 → 软件更新里下载`, 7000);
    } catch (e) { /* 自动检查失败不打扰 */ }
  }, 3000);
}

async function boot() {
  try {
    const ts = await _teamStatus();
    renderSideUser();
    if (location.pathname.startsWith('/invite/')) {
      showLogin();
      return;
    }
    if (ts && ts.needs_setup) {
      showLogin();
      return;
    }
    if (ts && ts.team_mode && !authToken()) {
      showLogin();
      return;
    }
    if (new URLSearchParams(location.search).get('live') === '1' && ts && !ts.team_mode) {
      liveOverlayView();
      return;
    }
    if ($('#btnLive')) {
      $('#btnLive').style.display = (ts && !ts.team_mode) ? '' : 'none';
      $('#btnLive').onclick = () => liveView();
    }
    $('#btnNew').onclick = () => { state.view = 'home'; syncAssistantVisibility(); homeView(); openPicker(); };
  if ($('#btnHome')) $('#btnHome').onclick = () => goHome();
  if ($('#brandHome')) $('#brandHome').onclick = () => goHome();
  
  $('#btnSettings').onclick = async () => {
      stopJobPoll();
      state.settings = await api('/api/settings');
      state.view = 'settings';
      syncAssistantVisibility();
      settingsView();
    };
    $('#btnQuitSide').onclick = () => quitFlow();
    $('#btnHelp').onclick = () => { helpView(); };
    if ($('#btnDownload')) $('#btnDownload').onclick = () => downloadView();
    if ($('#btnProfile')) $('#btnProfile').onclick = () => openProfile();
    if ($('#btnAssistant')) $('#btnAssistant').onclick = () => toggleAssistant();

    // 顶部下拉（导出 / 更多）互斥：同时只开一个，避免菜单叠在一起
    document.addEventListener('toggle', (e) => {
      const d = e.target;
      if (!d || d.tagName !== 'DETAILS' || !d.classList.contains('menu') || !d.open) return;
      document.querySelectorAll('details.menu[open]').forEach(o => {
        if (o !== d) o.open = false;
      });
    }, true);

    // Esc 关闭任何弹窗
    document.addEventListener('keydown', (e) => {
      if (e.key !== 'Escape') return;
      const mr = $('#modalRoot');
      if (mr && mr.children.length) {
        // 登录框被 Esc 关掉后必须允许下次 401 再弹出来
        if (mr.querySelector('[data-login]')) loginShown = false;
        mr.innerHTML = '';
        e.stopPropagation();
      }
    });
    try {
      state.health = await api('/api/health');
      state.settings = await api('/api/settings');
      state.formats = (await api('/api/formats')).extensions || [];
      const fr = await api('/api/fonts');
      state.fonts = (fr.fonts || []).slice();
      const dl = $('#fontNames');
      if (dl && fr.fonts) {
        dl.innerHTML = fr.fonts.map(f => `<option value="${esc(f)}"></option>`).join('');
      }
    } catch (e) {
      if (/登录|需要登录/.test(String(e.message))) return;   // 登录弹窗已弹出，登录成功后 reload
      toast('无法连接本地服务', 6000);
    }
    await loadProjects();
    await loadSkills();
    if (!state.health?.ffmpeg) {
      toast('未找到 ffmpeg，无法处理视频', 6000);
    }
    homeView();
    syncAssistantVisibility();
    scheduleUpdateCheck();
  } catch (err) {
    console.error(err);
    main().innerHTML = `<div class="empty" style="padding-top:18vh">
      <h3>界面没能加载起来</h3>
      <p>${esc(err.message || err)}</p>
      <button class="btn primary" onclick="location.reload()">重新加载</button></div>`;
  }
}

document.addEventListener('click', (e) => {
  const b = e.target.closest && e.target.closest('.scope-card');
  if (b) {
    state.settingsScope = b.dataset.scope || 'live';
    settingsView();
    return;
  }
  const hb = e.target.closest && e.target.closest('.help-jump');
  if (hb) openSettingsView(hb.dataset.scope || 'project', hb.dataset.focus || '');
  const db = e.target.closest && e.target.closest('[data-demo-open]');
  if (db) openDemoTour();
});

boot();
