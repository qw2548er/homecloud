// HomeCloud（我的云盘）dsh-go 插件：状态条 + 三个面板（概览 / 离线下载任务 / 相册备份）
// 数据来自手机本机云盘服务 http://127.0.0.1:8899，用 settings.json 里的本机令牌鉴权。
import fs from 'node:fs'
import os from 'node:os'
import path from 'node:path'
import { toggleWeb, backupRunning } from './power.js'

export const name = 'local-homecloud'

const BASE = 'http://127.0.0.1:8899'
const REFRESH_MS = 30_000
const SETTINGS = path.join(process.env.HOME || os.homedir(), '.homecloud', 'settings.json')

let last = { lan: BASE + '/', tunnel: '' }
let tokenCache = { value: '', mtime: 0 }

function isZh(locale) {
  return !String(locale || '').startsWith('en')
}

function localToken() {
  try {
    const st = fs.statSync(SETTINGS)
    if (st.mtimeMs !== tokenCache.mtime) {
      const conf = JSON.parse(fs.readFileSync(SETTINGS, 'utf8'))
      tokenCache = { value: String((conf.auth || {}).local_token || ''), mtime: st.mtimeMs }
    }
  } catch (e) { /* 读不到设置就匿名请求，服务没开密码时也能用 */ }
  return tokenCache.value
}

async function apiGet(pathname, timeoutMs = 2500) {
  try {
    const ctrl = new AbortController()
    const timer = setTimeout(() => ctrl.abort(), timeoutMs)
    const headers = {}
    const token = localToken()
    if (token) headers['X-HC-Local'] = token
    const res = await fetch(BASE + pathname, { headers, signal: ctrl.signal })
    clearTimeout(timer)
    if (!res.ok) return { error: 'HTTP ' + res.status }
    return await res.json()
  } catch (e) {
    return { error: String((e && e.message) || e) }
  }
}

async function apiPost(pathname, body) {
  try {
    const headers = { 'Content-Type': 'application/json' }
    const token = localToken()
    if (token) headers['X-HC-Local'] = token
    const res = await fetch(BASE + pathname, {
      method: 'POST', headers, body: JSON.stringify(body || {}),
    })
    return await res.json()
  } catch (e) {
    return { error: String((e && e.message) || e) }
  }
}

function fmtSize(n) {
  const v = Number(n) || 0
  if (v < 1024) return v + ' B'
  if (v < 1024 * 1024) return (v / 1024).toFixed(0) + ' KB'
  if (v < 1024 * 1024 * 1024) return (v / 1024 / 1024).toFixed(0) + ' MB'
  return (v / 1024 / 1024 / 1024).toFixed(1) + ' GB'
}

function fmtTimeShort(epochSec) {
  try {
    const d = new Date((Number(epochSec) || 0) * 1000)
    const pad = (n) => String(n).padStart(2, '0')
    return pad(d.getMonth() + 1) + '-' + pad(d.getDate()) + ' ' + pad(d.getHours()) + ':' + pad(d.getMinutes())
  } catch (e) { return '' }
}

let lastSecurity = { text: '' }

function stateLabel(state, zh) {
  const map = zh
    ? { waiting: '等待中', running: '进行中', done: '已完成', error: '失败', canceled: '已取消' }
    : { waiting: 'Waiting', running: 'Running', done: 'Done', error: 'Failed', canceled: 'Canceled' }
  return map[state] || state || ''
}

function poll(fn, emit) {
  let stopped = false
  const tick = async () => { if (!stopped) { const v = await fn(); if (!stopped) emit(v) } }
  tick()
  const timer = setInterval(tick, REFRESH_MS)
  return () => { stopped = true; clearInterval(timer) }
}

const actions = {
  'hc-copy': (scope, event) => ({
    copy: last.lan,
    toast: isZh(event && event.locale) ? '已复制云盘地址' : 'Address copied',
  }),
  'hc-open': (scope, event) => {
    if (last.tunnel && last.tunnel.startsWith('https://')) return { link: last.tunnel }
    return { toast: isZh(event && event.locale) ? '还没有公网地址，先用复制地址' : 'No public URL yet' }
  },
  'hc-open-downloads': () => ({ open: 'panel:hc-downloads' }),
  'hc-open-photo': () => ({ open: 'panel:hc-photo' }),
  'hc-refresh': () => ({ refresh: true }),
  'hc-task-copy': (scope, event) => ({
    copy: last.lan + '#/offline',
    toast: isZh(event && event.locale) ? '已复制离线下载页地址' : 'Page link copied',
  }),
  'hc-photo-copy': (scope, event) => ({
    copy: last.lan + '#/system',
    toast: isZh(event && event.locale) ? '已复制云盘地址' : 'Address copied',
  }),
  'hc-power': (scope, event) => {
    const zh = isZh(event && event.locale)
    return {
      pending: { label: zh ? '正在切换网页…' : 'Switching…', timeoutMs: 25000 },
      result: async (signal) => {
        if (signal && signal.aborted) return { toast: zh ? '已取消' : 'Cancelled' }
        if (await backupRunning()) {
          return { toast: zh ? '正在备份，备份完再关' : 'Backup running; try later' }
        }
        const out = await toggleWeb()
        if (!out.ok) {
          return { toast: String(out.error || (zh ? '操作失败' : 'Failed')).slice(0, 40) }
        }
        const running = !!out.running
        return {
          toast: running ? (zh ? '网页已启动' : 'Web started') : (zh ? '网页已停止' : 'Web stopped'),
          patch: {
            running,
            state: running ? (zh ? '运行中' : 'Running') : (zh ? '未运行' : 'Offline'),
            powerLabel: running ? (zh ? '停止网页' : 'Stop web') : (zh ? '启动网页' : 'Start web'),
          },
        }
      },
    }
  },
  'hc-photo-run': () => {
    apiPost('/api/backup/settings', { action: 'run' })
    return { toast: '已通知云盘开始备份' }
  },
}

export function apply(ctx) {
  ctx.inject(['dshGo'], (ctx) => {
    // ---------- 输入框上方状态条 ----------
    ctx.dshGo.strip('hc-strip', (scope, emit, caps) => {
      const zh = isZh(caps && caps.locale)
      let stopped = false
      const tick = async () => {
        const ping = await apiGet('/api/ping')
        if (stopped) return
        if (!ping || ping.error) {
          emit({ text: zh ? '云盘未运行' : 'Cloud offline', tone: 'warn' })
          return
        }
        if (ping.auth_required) {
          emit({ text: zh ? '云盘 · 需登录' : 'Cloud · locked' })
          return
        }
        let active = 0
        const tasks = await apiGet('/api/tasks')
        if (tasks && !tasks.error) {
          const off = (tasks.tasks && tasks.tasks.offline) || []
          const ext = (tasks.tasks && tasks.tasks.extract) || []
          active = off.filter((t) => t.state === 'running' || t.state === 'waiting').length +
            ext.filter((t) => t.state === 'running' || t.state === 'waiting').length
        }
        if (active > 0) {
          emit({ text: zh ? `云盘 · ${active} 个任务` : `Cloud · ${active} tasks`, tone: 'info' })
        } else {
          emit({ text: zh ? `云盘 ${ping.version} 运行中` : `Cloud ${ping.version} on` })
        }
      }
      tick()
      const timer = setInterval(tick, REFRESH_MS)
      return () => { stopped = true; clearInterval(timer) }
    })

    // 「传输」胶囊：点开离线下载任务面板
    ctx.dshGo.on('hc-transfer', () => ({ open: 'panel:hc-downloads' }))
    // 「安全」胶囊：点开访问记录面板（网页端没有这个入口）
    ctx.dshGo.on('hc-security-open', () => ({ open: 'panel:hc-security' }))

    // ---------- 概览面板 ----------
    ctx.dshGo.panel('hc-panel', {
      view: (scope, caps) => {
        const zh = isZh(caps && caps.locale)
        return {
          type: 'stack',
          title: zh ? '我的云盘' : 'HomeCloud',
          children: [
            {
              type: 'keyValue',
              items: [
                { label: zh ? '状态' : 'Status', value: { $: 'data.state' } },
                { label: zh ? '版本' : 'Version', value: { $: 'data.version' } },
                { label: zh ? '存储' : 'Storage', value: { $: 'data.storage' } },
                { label: zh ? '端口' : 'Port', value: { $: 'data.port' } },
              ],
            },
            {
              type: 'progress', value: { $: 'data.usedPct' }, max: 100,
              label: zh ? '已用空间' : 'Used', caption: { $: 'data.usageCaption' },
            },
            { type: 'callout', text: { $: 'data.note' }, tone: 'info' },
            {
              type: 'actions',
              items: [
                { label: zh ? '复制地址' : 'Copy URL', action: 'hc-copy', icon: 'copy', style: 'primary' },
                { label: zh ? '公网打开' : 'Open public', action: 'hc-open', icon: 'globe' },
                { label: { $: 'data.powerLabel' }, action: 'hc-power', icon: 'power' },
              ],
            },
            {
              type: 'actions',
              items: [
                { label: zh ? '离线任务' : 'Downloads', action: 'hc-open-downloads', icon: 'download' },
                { label: zh ? '手机备份' : 'Phone backup', action: 'hc-open-photo', icon: 'image' },
              ],
            },
          ],
        }
      },
      data: (scope, emit, caps) => {
        const zh = isZh(caps && caps.locale)
        return poll(async () => {
          const ping = await apiGet('/api/ping')
          if (!ping || ping.error) {
            return { state: zh ? '未运行' : 'Offline', version: '—', storage: '—', port: '—',
              usedPct: 0, usageCaption: '云盘服务没启动', running: false,
              powerLabel: zh ? '启动网页' : 'Start web',
              note: zh ? '点下面的「启动网页」把云盘服务拉起来。' : 'Tap “Start web” to start the cloud service.' }
          }
          if (ping.auth_required) {
            return { state: zh ? '需要密码' : 'Locked', version: ping.version, storage: '—',
              port: '8899', usedPct: 0, usageCaption: '登录浏览器后可见', running: true,
              powerLabel: zh ? '停止网页' : 'Stop web',
              note: zh ? '云盘开了访问密码，先在浏览器登录一次再回来刷新；点「停止网页」可以关掉服务。' : 'Sign in from a browser first.' }
          }
          const sys = await apiGet('/api/system')
          const usage = await apiGet('/api/usage')
          const system = (sys && sys.system) || {}
          const port = system.port || 8899
          const addrs = Array.isArray(system.addresses) ? system.addresses : []
          const lan = addrs.find((a) => a && a.kind === 'lan') || addrs[0]
          last.lan = lan && lan.ip ? `http://${lan.ip}:${port}/` : BASE + '/'
          const tunnel = system.tunnel || {}
          last.tunnel = tunnel.state === 'running' && tunnel.url ? tunnel.url : ''
          const u = (usage && usage.usage) || {}
          return {
            state: zh ? '运行中' : 'Running',
            running: true,
            powerLabel: zh ? '停止网页' : 'Stop web',
            version: ping.version || '—',
            port: String(port),
            storage: `${fmtSize(u.used)} / ${fmtSize(u.total)}`,
            usedPct: u.total ? Math.max(0, Math.min(100, Math.round((u.used / u.total) * 100))) : 0,
            usageCaption: `${zh ? '剩余' : 'free'} ${fmtSize(u.free)} · ${u.files || 0} ${zh ? '个文件' : 'files'}`,
            note: last.tunnel
              ? (zh ? '公网地址已开启，点「公网打开」在浏览器里访问。' : 'Public tunnel is on; tap “Open public”.')
              : (zh ? '点「复制地址」粘到手机浏览器里打开云盘。' : 'Tap “Copy URL” and paste it into the browser.'),
          }
        }, emit)
      },
      actions,
    })

    // ---------- 离线下载任务面板 ----------
    ctx.dshGo.panel('hc-downloads', {
      view: (scope, caps) => {
        const zh = isZh(caps && caps.locale)
        return {
          type: 'stack',
          title: zh ? '离线下载任务' : 'Downloads',
          children: [
            {
              type: 'keyValue',
              items: [
                { label: zh ? '下载任务' : 'Downloads', value: { $: 'data.offlineCount' } },
                { label: zh ? '解压任务' : 'Extract', value: { $: 'data.extractCount' } },
              ],
            },
            { type: 'list', items: { $: 'data.items' } },
            { type: 'callout', text: { $: 'data.note' }, tone: 'info' },
            {
              type: 'actions',
              items: [
                { label: zh ? '刷新' : 'Refresh', action: 'hc-refresh', icon: 'refresh', style: 'primary' },
                { label: zh ? '复制页面地址' : 'Copy link', action: 'hc-task-copy', icon: 'copy' },
              ],
            },
          ],
        }
      },
      data: (scope, emit, caps) => {
        const zh = isZh(caps && caps.locale)
        return poll(async () => {
          const j = await apiGet('/api/tasks')
          if (!j || j.error) {
            return { offlineCount: '—', extractCount: '—', items: [],
              note: zh ? '连不上云盘服务，先在手机上启动它。' : 'Cannot reach the cloud service.' }
          }
          const off = (j.tasks && j.tasks.offline) || []
          const ext = (j.tasks && j.tasks.extract) || []
          const items = []
          for (const t of off.slice(0, 6)) {
            const pct = t.total ? Math.round((t.done / t.total) * 100) : 0
            items.push({
              title: (t.mode === 'bt' ? '🧲 ' : '🌐 ') + (t.name || t.url || ''),
              subtitle: `${stateLabel(t.state, zh)}` + (t.state === 'running' || t.state === 'waiting' ? ` · ${pct}%` : '') +
                (t.error ? ` · ${t.error}` : ''),
              trailing: t.total ? fmtSize(t.total) : '',
            })
          }
          for (const t of ext.slice(0, 3)) {
            items.push({ title: '📦 ' + (t.name || ''), subtitle: (zh ? '解压 · ' : 'Extract · ') + stateLabel(t.state, zh) })
          }
          return {
            offlineCount: String(off.length),
            extractCount: String(ext.length),
            items,
            note: items.length
              ? (zh ? '最近任务如上，点「刷新」更新；完整页面用「复制页面地址」。' : 'Recent tasks above; use “Copy link” for the full page.')
              : (zh ? '还没有任务，去云盘「离线下载」页粘贴链接。' : 'No tasks yet.'),
          }
        }, emit)
      },
      actions,
    })

    // ---------- 手机备份面板 ----------
    ctx.dshGo.panel('hc-photo', {
      view: (scope, caps) => {
        const zh = isZh(caps && caps.locale)
        return {
          type: 'stack',
          title: zh ? '手机备份' : 'Phone backup',
          children: [
            {
              type: 'keyValue',
              items: [
                { label: zh ? '状态' : 'Status', value: { $: 'data.enabled' } },
                { label: zh ? '设备' : 'Device', value: { $: 'data.device' } },
                { label: zh ? '上次备份' : 'Last run', value: { $: 'data.lastRun' } },
                { label: zh ? '快照' : 'Snapshots', value: { $: 'data.snapshots' } },
              ],
            },
            { type: 'callout', text: { $: 'data.lastResult' }, tone: 'info' },
            { type: 'callout', text: { $: 'data.note' }, tone: 'info' },
            {
              type: 'actions',
              items: [
                { label: zh ? '立即备份' : 'Backup now', action: 'hc-photo-run', icon: 'refresh', style: 'primary' },
                { label: zh ? '刷新' : 'Refresh', action: 'hc-refresh', icon: 'refresh' },
                { label: zh ? '复制地址' : 'Copy URL', action: 'hc-photo-copy', icon: 'copy' },
              ],
            },
          ],
        }
      },
      data: (scope, emit, caps) => {
        const zh = isZh(caps && caps.locale)
        return poll(async () => {
          const j = await apiGet('/api/backup')
          if (!j || j.error) {
            return { enabled: '—', device: '—', lastRun: '—', snapshots: '—',
              lastResult: zh ? '连不上云盘服务' : 'Cannot reach the cloud service',
              note: zh ? '先在手机上启动云盘服务。' : 'Start the cloud service first.' }
          }
          const b = j.backup || {}
          const snaps = b.snapshots || []
          const totalMb = Math.round((b.total_bytes || 0) / 1048576)
          let lastRun = '—'
          if (b.last_run) {
            const d = new Date(b.last_run * 1000)
            const pad = (n) => String(n).padStart(2, '0')
            lastRun = `${d.getMonth() + 1}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`
          }
          return {
            enabled: b.running
              ? (zh ? '备份中…' : 'Running…')
              : (b.enabled ? (zh ? '自动备份已开' : 'Auto on') : (zh ? '自动备份未开' : 'Auto off')),
            device: b.device || '—',
            lastRun,
            snapshots: `${snaps.length} ${zh ? '份' : 'snapshots'}${totalMb ? ' · ' + totalMb + 'MB' : ''}`,
            lastResult: b.last_result || (zh ? '还没跑过' : 'Never run'),
            note: zh
              ? '手机备份页里能改来源、立即备份、浏览快照并恢复到手机。'
              : 'Open the Phone backup page to edit sources, run a backup, browse snapshots and restore to the phone.',
          }
        }, emit)
      },
      actions,
    })

    // ---------- 访问记录面板（只在手机上显示） ----------
    ctx.dshGo.panel('hc-security', {
      view: (scope, caps) => {
        const zh = isZh(caps && caps.locale)
        return {
          type: 'stack',
          title: zh ? '访问记录' : 'Security log',
          children: [
            {
              type: 'keyValue',
              items: [
                { label: zh ? '事件总数' : 'Events', value: { $: 'data.total' } },
                { label: zh ? '登录失败' : 'Failed logins', value: { $: 'data.fails' } },
                { label: zh ? '未授权访问' : 'Unauthorized', value: { $: 'data.unauth' } },
              ],
            },
            { type: 'list', items: { $: 'data.items' } },
            { type: 'callout', text: { $: 'data.note' }, tone: 'info' },
            {
              type: 'actions',
              items: [
                { label: zh ? '刷新' : 'Refresh', action: 'hc-security-refresh', icon: 'refresh', style: 'primary' },
                { label: zh ? '复制摘要' : 'Copy', action: 'hc-security-copy', icon: 'copy' },
              ],
            },
          ],
        }
      },
      data: (scope, emit, caps) => {
        const zh = isZh(caps && caps.locale)
        return poll(async () => {
          const j = await apiGet('/api/security/log?limit=30')
          const empty = { total: '—', fails: '—', unauth: '—', items: [],
            note: zh ? '连不上云盘服务，或没有权限。' : 'Cannot reach the cloud service.' }
          if (!j || j.error) return empty
          const events = j.events || []
          const labels = {
            login_fail: zh ? '登录失败' : 'login fail',
            login_blocked: zh ? '触发限流' : 'blocked',
            unauthorized: zh ? '未授权访问' : 'unauthorized',
            webdav_auth_fail: 'WebDAV 认证失败',
            share_pw_fail: zh ? '提取码错误' : 'share pwd fail',
            login_ok: zh ? '登录成功' : 'login ok',
          }
          let fails = 0
          let unauth = 0
          for (const e of events) {
            if (e.kind === 'login_fail' || e.kind === 'login_blocked') fails += 1
            if (e.kind === 'unauthorized' || e.kind === 'webdav_auth_fail') unauth += 1
          }
          const items = events.slice(0, 12).map((e) => ({
            title: (labels[e.kind] || e.kind) + ' · ' + (e.ip || '—'),
            subtitle: fmtTimeShort(e.at) + ' · ' + (e.path || ''),
            tone: (e.kind === 'login_fail' || e.kind === 'login_blocked' ||
                   e.kind === 'unauthorized' || e.kind === 'webdav_auth_fail' ||
                   e.kind === 'share_pw_fail') ? 'warn' : undefined,
          }))
          lastSecurity.text = events.slice(0, 20)
            .map((e) => `${fmtTimeShort(e.at)} ${e.kind} ${e.ip || ''} ${e.path || ''}`)
            .join('\n')
          return {
            total: String(events.length),
            fails: String(fails),
            unauth: String(unauth),
            items,
            note: zh
              ? '只在手机上显示，网页端没有入口；IP 已打码，保留最近 30 条。'
              : 'Shown only on this phone; the web UI has no entry. IPs are masked.',
          }
        }, emit)
      },
      actions: {
        'hc-security-refresh': () => ({ refresh: true }),
        'hc-security-copy': () => ({
          copy: lastSecurity.text || '暂无记录',
          toast: '已复制访问记录',
        }),
      },
    })
  })
}
