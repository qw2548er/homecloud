// HomeCloud 插件：网页服务启停控制。
// 负责启动/停止手机上的云盘网页服务（server.py）和守护进程（daemon.py）。
// 注意：只有用户点按按钮时才会被调用，导入本模块不产生任何副作用。
import fs from 'node:fs'
import os from 'node:os'
import path from 'node:path'
import { spawn } from 'node:child_process'

export const APP_DIR = '/root/workspace/homecloud'
const HOME = process.env.HOME || os.homedir()
const SETTINGS = path.join(HOME, '.homecloud', 'settings.json')
const DAEMON_PID = path.join(HOME, '.homecloud', 'daemon.pid')
const DAEMON_LOG = path.join(HOME, '.homecloud', 'daemon.log')
const SERVER_LOG = path.join(HOME, '.homecloud', 'server.log')

const state = { busy: false }
let cache = { mtime: 0, cfg: null }

export function readSettings() {
  try {
    const st = fs.statSync(SETTINGS)
    if (st.mtimeMs !== cache.mtime) {
      const raw = JSON.parse(fs.readFileSync(SETTINGS, 'utf8'))
      cache = {
        mtime: st.mtimeMs,
        cfg: {
          root: String(raw.root || ''),
          port: Number(raw.port || 8899),
          autostart: !!raw.autostart,
          token: String(((raw.auth || {}).local_token) || ''),
        },
      }
    }
  } catch (e) {
    /* 设置读不到时用默认值 */
  }
  return cache.cfg || { root: '', port: 8899, autostart: false, token: '' }
}

function sleep(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms))
}

export async function pingServer(timeoutMs = 1500) {
  const { port } = readSettings()
  const ctrl = new AbortController()
  const timer = setTimeout(() => ctrl.abort(), timeoutMs)
  try {
    const res = await fetch(`http://127.0.0.1:${port}/api/ping`, { signal: ctrl.signal })
    if (!res.ok) return null
    return await res.json()
  } catch (e) {
    return null
  } finally {
    clearTimeout(timer)
  }
}

export function daemonPid() {
  try {
    const pid = parseInt(fs.readFileSync(DAEMON_PID, 'utf8').trim(), 10)
    if (!pid) return 0
    process.kill(pid, 0)
    return pid
  } catch (e) {
    return 0
  }
}

function spawnDetached(args, logFile) {
  return new Promise((resolve, reject) => {
    const py = process.env.HC_PYTHON || 'python3'
    const out = logFile ? [fs.openSync(logFile, 'a'), fs.openSync(logFile, 'a')] : ['ignore', 'ignore']
    let child
    try {
      child = spawn(py, args, {
        cwd: APP_DIR,
        detached: true,
        stdio: ['ignore', out[0], out[1]],
        env: process.env,
      })
    } catch (e) {
      reject(e)
      return
    }
    let settled = false
    child.once('spawn', () => {
      if (settled) return
      settled = true
      child.unref()
      resolve(child.pid || 0)
    })
    child.once('error', (err) => {
      if (settled) return
      settled = true
      reject(err)
    })
  })
}

async function spawnWithFallback(args, logFile) {
  try {
    return await spawnDetached(args, logFile)
  } catch (e) {
    process.env.HC_PYTHON = '/usr/local/bin/python3'
    return await spawnDetached(args, logFile)
  }
}

async function waitPing(deadlineMs) {
  const deadline = Date.now() + deadlineMs
  while (Date.now() < deadline) {
    await sleep(600)
    const ping = await pingServer(1200)
    if (ping) return ping
  }
  return null
}

export async function startWeb() {
  const cfg = readSettings()
  const already = await pingServer(1200)
  if (already) return { ok: true, running: true, started: false, version: already.version }
  const pid = daemonPid()
  if (!pid) {
    if (cfg.autostart) {
      // 开了开机自启：交给守护进程拉起并保持存活
      await spawnWithFallback([path.join(APP_DIR, 'scripts', 'daemon.py')], DAEMON_LOG)
    } else {
      const args = [path.join(APP_DIR, 'server.py'), '--port', String(cfg.port)]
      if (cfg.root) args.push('--root', cfg.root)
      await spawnWithFallback(args, SERVER_LOG)
    }
  }
  const ping = await waitPing(20000)
  if (ping) return { ok: true, running: true, started: true, version: ping.version }
  return { ok: false, running: false, error: '启动超时，可到 App「引擎」页看日志或手动启动' }
}

async function postLocal(pathname, cfg) {
  const ctrl = new AbortController()
  const timer = setTimeout(() => ctrl.abort(), 4000)
  try {
    const headers = { 'Content-Type': 'application/json' }
    if (cfg.token) headers['X-HC-Local'] = cfg.token
    const res = await fetch(`http://127.0.0.1:${cfg.port}${pathname}`, {
      method: 'POST', headers, body: '{}', signal: ctrl.signal,
    })
    return res.ok
  } finally {
    clearTimeout(timer)
  }
}

function killServerProcesses(port) {
  let killed = 0
  try {
    for (const pid of fs.readdirSync('/proc')) {
      if (!/^\d+$/.test(pid)) continue
      try {
        const cmd = fs.readFileSync(`/proc/${pid}/cmdline`, 'utf8').split('\0').join(' ')
        if (cmd.includes('server.py') && cmd.includes('--port') && cmd.includes(String(port))) {
          process.kill(Number(pid), 'SIGTERM')
          killed += 1
        }
      } catch (e) { /* 进程可能已退出 */ }
    }
  } catch (e) { /* /proc 不可读就算了 */ }
  return killed
}

export async function stopWeb() {
  const cfg = readSettings()
  const running = await pingServer(1200)
  if (running) {
    try {
      await postLocal('/api/system/stop', cfg)
    } catch (e) { /* 接口失败则走下面的兜底 */ }
  }
  // 守护进程必须一起停，否则 10 秒后会把服务又拉起来
  const pid = daemonPid()
  if (pid) {
    try { process.kill(pid, 'SIGTERM') } catch (e) { /* ignore */ }
  }
  const deadline = Date.now() + 12000
  while (Date.now() < deadline) {
    await sleep(500)
    if (!(await pingServer(800))) return { ok: true, running: false }
  }
  killServerProcesses(cfg.port)
  await sleep(800)
  if (!(await pingServer(800))) return { ok: true, running: false }
  return { ok: false, running: true, error: '停止失败，可到 App「引擎」页处理' }
}

export async function backupRunning() {
  const cfg = readSettings()
  const ctrl = new AbortController()
  const timer = setTimeout(() => ctrl.abort(), 2500)
  try {
    const headers = {}
    if (cfg.token) headers['X-HC-Local'] = cfg.token
    const res = await fetch(`http://127.0.0.1:${cfg.port}/api/backup`, { headers, signal: ctrl.signal })
    if (!res.ok) return false
    const j = await res.json()
    return !!(j.backup && j.backup.running)
  } catch (e) {
    return false
  } finally {
    clearTimeout(timer)
  }
}

export async function toggleWeb() {
  if (state.busy) return { ok: false, busy: true, error: '正在切换，请稍等' }
  state.busy = true
  try {
    const ping = await pingServer(800)
    if (ping) {
      const out = await stopWeb()
      return { ...out, action: 'stop' }
    }
    const out = await startWeb()
    return { ...out, action: 'start' }
  } finally {
    state.busy = false
  }
}
