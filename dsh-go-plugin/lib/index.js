// HomeCloud（我的云盘）dsh-go 插件：输入框上方的状态条 + 一个原生面板，
// 数据来自手机本机的云盘服务 http://127.0.0.1:8899。
export const name = 'local-homecloud'

const BASE = 'http://127.0.0.1:8899'
const REFRESH_MS = 30_000

let last = { lan: BASE + '/', tunnel: '' }

function isZh(locale) {
  return !String(locale || '').startsWith('en')
}

async function getJSON(path, timeoutMs = 2500) {
  try {
    const ctrl = new AbortController()
    const timer = setTimeout(() => ctrl.abort(), timeoutMs)
    const res = await fetch(BASE + path, { signal: ctrl.signal })
    clearTimeout(timer)
    if (!res.ok) return { error: 'HTTP ' + res.status }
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

export function apply(ctx) {
  ctx.inject(['dshGo'], (ctx) => {
    // 输入框上方状态条：点一下开面板
    ctx.dshGo.strip('hc-strip', (scope, emit, caps) => {
      const zh = isZh(caps && caps.locale)
      let stopped = false
      const tick = async () => {
        const ping = await getJSON('/api/ping')
        if (stopped) return
        if (!ping || ping.error) {
          emit({ text: zh ? '云盘未运行' : 'Cloud offline', tone: 'warn' })
        } else if (ping.auth_required) {
          emit({ text: zh ? '云盘 · 需要密码' : 'Cloud · locked' })
        } else {
          emit({ text: zh ? `云盘 ${ping.version} 运行中` : `Cloud ${ping.version} on` })
        }
      }
      tick()
      const timer = setInterval(tick, REFRESH_MS)
      return () => { stopped = true; clearInterval(timer) }
    })

    // 面板：状态 + 一键复制地址 / 公网打开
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
              type: 'progress',
              value: { $: 'data.usedPct' },
              max: 100,
              label: zh ? '已用空间' : 'Used',
              caption: { $: 'data.usageCaption' },
            },
            { type: 'callout', text: { $: 'data.note' }, tone: 'info' },
            {
              type: 'actions',
              items: [
                { label: zh ? '复制地址' : 'Copy URL', action: 'hc-copy', icon: 'copy', style: 'primary' },
                { label: zh ? '公网打开' : 'Open public', action: 'hc-open', icon: 'globe' },
                { label: zh ? '刷新' : 'Refresh', action: 'hc-refresh', icon: 'refresh' },
              ],
            },
          ],
        }
      },
      data: (scope, emit, caps) => {
        let stopped = false
        const tick = async () => {
          const ping = await getJSON('/api/ping')
          if (stopped) return
          if (!ping || ping.error) {
            emit({
              state: isZh(caps && caps.locale) ? '未运行' : 'Offline',
              version: '—', storage: '—', port: '—', usedPct: 0,
              usageCaption: '云盘服务没启动',
              note: isZh(caps && caps.locale)
                ? '在手机上启动云盘服务后，这里会自动连上。'
                : 'Start the HomeCloud service on the phone and this page will reconnect.',
            })
            return
          }
          if (ping.auth_required) {
            emit({
              state: isZh(caps && caps.locale) ? '需要密码' : 'Locked',
              version: ping.version, storage: '—', port: '8899', usedPct: 0,
              usageCaption: '登录浏览器后可见',
              note: isZh(caps && caps.locale)
                ? '云盘开了访问密码：先在浏览器登录一次，再回来刷新。'
                : 'The drive has a password; sign in from a browser first, then refresh here.',
            })
            return
          }
          const sys = await getJSON('/api/system')
          const usage = await getJSON('/api/usage')
          if (stopped) return
          const system = (sys && sys.system) || {}
          const port = system.port || 8899
          const addrs = Array.isArray(system.addresses) ? system.addresses : []
          const lan = addrs.find((a) => a && a.kind === 'lan') || addrs[0]
          last.lan = lan && lan.ip ? `http://${lan.ip}:${port}/` : BASE + '/'
          const tunnel = system.tunnel || {}
          last.tunnel = tunnel.state === 'running' && tunnel.url ? tunnel.url : ''
          const u = (usage && usage.usage) || {}
          emit({
            state: isZh(caps && caps.locale) ? '运行中' : 'Running',
            version: ping.version || '—',
            port: String(port),
            storage: `${fmtSize(u.used)} / ${fmtSize(u.total)}`,
            usedPct: u.total ? Math.max(0, Math.min(100, Math.round((u.used / u.total) * 100))) : 0,
            usageCaption: `${isZh(caps && caps.locale) ? '剩余' : 'free'} ${fmtSize(u.free)} · ${u.files || 0} ${isZh(caps && caps.locale) ? '个文件' : 'files'}`,
            note: last.tunnel
              ? (isZh(caps && caps.locale)
                ? '公网地址已开启，点「公网打开」在浏览器里访问。'
                : 'Public tunnel is on; tap “Open public” to browse it.')
              : (isZh(caps && caps.locale)
                ? '点「复制地址」粘到手机浏览器里打开云盘。'
                : 'Tap “Copy URL” and paste it into the phone browser.'),
          })
        }
        tick()
        const timer = setInterval(tick, REFRESH_MS)
        return () => { stopped = true; clearInterval(timer) }
      },
      actions: {
        'hc-copy': (scope, event) => ({
          copy: last.lan,
          toast: isZh(event && event.locale) ? '已复制云盘地址' : 'Address copied',
        }),
        'hc-open': (scope, event) => {
          if (last.tunnel && last.tunnel.startsWith('https://')) {
            return { link: last.tunnel }
          }
          return {
            toast: isZh(event && event.locale)
              ? '还没有公网地址，先用复制地址'
              : 'No public URL yet; copy the address instead',
          }
        },
        'hc-refresh': () => ({ refresh: true }),
      },
    })
  })
}
