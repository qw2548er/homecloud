import fs from 'node:fs'

import { fileURLToPath } from 'node:url'
import path from 'node:path'
const here = path.dirname(fileURLToPath(import.meta.url))
const src = fs.readFileSync(path.join(here, '..', 'static', 'app.js'), 'utf8')
const start = src.indexOf('async function showShareLink(')
const end = src.indexOf('\nasync function actionShareStats', start)
if (start < 0 || end < 0) throw new Error('function not found')
const fnSrc = src.slice(start, end)

function makeDom(tunnel) {
  const els = {}
  const $ = (id) => {
    if (!els[id]) els[id] = { innerHTML: '', hidden: false, value: '', onclick: null }
    return els[id]
  }
  const location = { origin: 'http://192.168.0.101:8899' }
  const api = async () => ({ system: { tunnel, port: 8899, addresses: tunnel && tunnel.state === 'running' ? [{ kind: 'lan', ip: '192.168.0.101' }, { kind: 'mobile', ip: '10.0.0.2' }] : [] } })
  const escapeHtml = (s) => String(s)
  const fmtTime = () => '2026-12-10 17:13'
  const toast = () => {}
  const closeDialog = () => {}
  const load = async () => {}
  const factory = new Function(
    '$, location, api, escapeHtml, fmtTime, toast, closeDialog, load, API',
    fnSrc + '\nreturn showShareLink;'
  )
  const fn = factory($, location, api, escapeHtml, fmtTime, toast, closeDialog, load, '/api')
  return { fn, $, els }
}

const share = { url: '/s/abcdef0123456789abcdef0123456789', expires_at: 0, token: 'abcdef0123456789abcdef0123456789' }

// 场景 1：隧道开着 → 应同时显示局域网 + 公网地址
{
  const { fn, $ } = makeDom({ state: 'running', url: 'https://demo.trycloudflare.com/' })
  await fn(share, '2468', 10)
  const html = $('dialog').innerHTML
  const checks = [
    ['包含局域网', html.includes('局域网')],
    ['包含公网', html.includes('公网')],
    ['公网地址正确', html.includes('https://demo.trycloudflare.com/s/abcdef0123456789abcdef0123456789')],
    ['局域网用真实IP', html.includes('http://192.168.0.101:8899/s/abcdef0123456789abcdef0123456789')],
    ['提取码展示', html.includes('2468')],
    ['次数展示', html.includes('10 次')],
    ['有复制公网按钮', html.includes('dlgCopyPublic')],
  ]
  for (const [name, ok] of checks) { if (!ok) { console.error('FAIL', name); process.exit(1) } console.log('ok ', name) }
}

// 场景 2：隧道没开 → 只给局域网 + 提示去开穿透
{
  const { fn, $ } = makeDom({ state: 'idle', url: '' })
  await fn(share, '', 0)
  const html = $('dialog').innerHTML
  const checks = [
    ['无公网地址', !html.includes('trycloudflare')],
    ['提示开穿透', html.includes('内网穿透')],
    ['只有局域网复制', !html.includes('dlgCopyPublic')],
  ]
  for (const [name, ok] of checks) { if (!ok) { console.error('FAIL', name); process.exit(1) } console.log('ok ', name) }
}
console.log('\n分享弹窗自测全部通过')
