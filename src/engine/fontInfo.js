import { Failure } from '../i18n.js'

/** A few facts read from the tables of a TrueType file, to show what the machine is made of. */
export async function describeFont(bytes) {
  const view = new DataView(bytes)
  // TrueType and OpenType files begin with one of these.
  if (bytes.byteLength < 12 || ![0x00010000, 0x4f54544f].includes(view.getUint32(0))) throw new Failure('error.notFont')
  const tables = {}
  const count = view.getUint16(4)
  for (let i = 0; i < count; i++) {
    const at = 12 + 16 * i
    const tag = String.fromCharCode(...new Uint8Array(bytes, at, 4))
    tables[tag] = { offset: view.getUint32(at + 8), length: view.getUint32(at + 12) }
  }
  if (!tables.maxp || !tables.GSUB) throw new Failure('error.noRules')
  const gsub = tables.GSUB.offset
  const lookups = view.getUint16(gsub + view.getUint16(gsub + 8))
  return {
    size: bytes.byteLength,
    glyphs: view.getUint16(tables.maxp.offset + 4),
    lookups,
    gsubSize: tables.GSUB.length,
    sha256: await digest(bytes)
  }
}

/** Only available on https and on localhost. */
async function digest(bytes) {
  if (!globalThis.crypto?.subtle) return null
  const hash = await crypto.subtle.digest('SHA-256', bytes)
  return Array.from(new Uint8Array(hash), (b) => b.toString(16).padStart(2, '0')).join('')
}

export function megabytes(n) {
  return `${(n / 1e6).toFixed(1)} MB`
}
