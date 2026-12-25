import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

const here = path.dirname(fileURLToPath(import.meta.url))
const src = fs.readFileSync(path.join(here, '..', 'static', 'app.js'), 'utf8')

function extract(startMarker, endMarker) {
  const start = src.indexOf(startMarker)
  const end = src.indexOf(endMarker, start)
  if (start < 0 || end < 0) throw new Error('marker not found: ' + startMarker)
  return src.slice(start, end)
}

// readSortPref only needs localStorage
const prefSrc = extract('function readSortPref(', '\nconst state = {')
function makePref(storage) {
  return new Function('localStorage', prefSrc + '\nreturn readSortPref;')(storage)
}
{
  const store = {}
  const ls = { getItem: (k) => (k in store ? store[k] : null) }
  const readSortPref = makePref(ls)
  const fallback = { key: 'name', dir: 1 }
  if (readSortPref('missing', fallback, ['name', 'size']).key !== 'name') throw new Error('fallback sort failed')
  store['s'] = JSON.stringify({ key: 'size', dir: -1 })
  const got = readSortPref('s', fallback, ['name', 'size'])
  if (got.key !== 'size' || got.dir !== -1) throw new Error('saved sort failed')
  store['s'] = JSON.stringify({ key: 'bad', dir: 1 })
  if (readSortPref('s', fallback, ['name', 'size']).key !== 'name') throw new Error('invalid key guard failed')
  store['s'] = '{broken json'
  if (readSortPref('s', fallback, ['name', 'size']).key !== 'name') throw new Error('broken json guard failed')
  console.log('ok  sort preference persistence helpers')
}

// image capture time extraction from filenames and backend shot_at
const timeSrc = extract('function fmtTime(ts)', 'function escapeHtml(s)')
const helpers = new Function(timeSrc + '\nreturn { fmtTime, shotAtOf, shotSourceOf };')()
{
  const item = {
    name: 'com.ss.android.ugc.aweme.lite_20261220131756.jpg',
    kind: 'image',
  }
  const expected = Math.floor(new Date(2026, 11, 20, 13, 17, 56).getTime() / 1000)
  if (helpers.shotAtOf(item) !== expected) throw new Error('filename shot time failed')
  if (helpers.shotSourceOf(item) !== 'name') throw new Error('filename shot source failed')
  const explicit = { name: 'x.png', kind: 'image', shot_at: 1700000000, shot_source: 'exif' }
  if (helpers.shotAtOf(explicit) !== 1700000000 || helpers.shotSourceOf(explicit) !== 'exif') throw new Error('explicit shot failed')
  const plain = { name: 'plain.png', kind: 'image' }
  if (helpers.shotAtOf(plain) !== null) throw new Error('plain shot should be null')
  if (helpers.fmtTime(0) !== '—') throw new Error('fmtTime zero')
  console.log('ok  capture-time helpers and unknown formatting')
}
