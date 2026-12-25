/**
 * Keep the uploaded dataset in localStorage, compressed.
 *
 * localStorage holds strings, and Chrome allows about 5 M UTF-16 characters per origin. A
 * full ABB export is about 17 M characters of JSON, so it is stored gzip-compressed and
 * packed 15 bits per character. Packing skips the surrogate range, which browsers may not
 * store intact, so a 4.3 MiB gzip file takes about 2.3 M characters. Base64 would need 5.8 M
 * and would not fit. The stored bytes are the same gzip bytes sent for indexing.
 */

const DATA_KEY = 'abb.dataset.gz15'
const META_KEY = 'abb.dataset.meta'
const BASE = 0x1000 // code units 0x1000–0x8fff: no control characters, no surrogates
const CHUNK = 8192

export type StoredDataset = {
  fileName: string
  fileBytes: number
  gzipBytes: number
  storedChars: number
  checksum: string
  pageCount: number
  documentCount: number
  servicePointCount: number
  languages: Record<string, number>
  generatedAt: string
  storedAt: string
  datasetId?: string
}

export type Recovered = { meta: StoredDataset; gzip: Uint8Array; verified: boolean }

export class StorageFullError extends Error {
  readonly neededChars: number

  constructor(neededChars: number) {
    super(
      `Browser storage is full: the dataset needs ${(neededChars / 1e6).toFixed(2)} M characters ` +
        'of local storage. Free space for this site, or use a smaller export.',
    )
    this.neededChars = neededChars
  }
}

export async function gzip(bytes: Uint8Array): Promise<Uint8Array> {
  return pipe(bytes, new CompressionStream('gzip'))
}

/** Whether a file is gzip, by its first two bytes. */
export const isGzip = (bytes: Uint8Array): boolean => bytes[0] === 0x1f && bytes[1] === 0x8b

export async function gunzip(bytes: Uint8Array): Promise<Uint8Array> {
  return pipe(bytes, new DecompressionStream('gzip'))
}

export async function sha256(bytes: Uint8Array): Promise<string> {
  const digest = new Uint8Array(await crypto.subtle.digest('SHA-256', bytes as BufferSource))
  return `sha256:${Array.from(digest, (b) => b.toString(16).padStart(2, '0')).join('')}`
}

/** 8-bit bytes to 15-bit characters. */
export function pack(bytes: Uint8Array): string {
  const parts: string[] = []
  let units: number[] = []
  let acc = 0
  let bits = 0
  for (const byte of bytes) {
    acc = (acc << 8) | byte
    bits += 8
    if (bits >= 15) {
      bits -= 15
      units.push(BASE + ((acc >> bits) & 0x7fff))
      acc &= (1 << bits) - 1
      if (units.length === CHUNK) {
        parts.push(String.fromCharCode(...units))
        units = []
      }
    }
  }
  if (bits > 0) units.push(BASE + ((acc << (15 - bits)) & 0x7fff))
  parts.push(String.fromCharCode(...units))
  return parts.join('')
}

/** 15-bit characters back to `byteLength` bytes. */
export function unpack(text: string, byteLength: number): Uint8Array {
  const out = new Uint8Array(byteLength)
  let acc = 0
  let bits = 0
  let i = 0
  for (let k = 0; k < text.length && i < byteLength; k++) {
    acc = (acc << 15) | (text.charCodeAt(k) - BASE)
    bits += 15
    while (bits >= 8 && i < byteLength) {
      bits -= 8
      out[i++] = (acc >> bits) & 0xff
    }
    acc &= (1 << bits) - 1
  }
  if (i !== byteLength) throw new Error('Stored dataset is truncated.')
  return out
}

export function saveDataset(meta: StoredDataset, gzipBytes: Uint8Array): StoredDataset {
  const packed = pack(gzipBytes)
  const stored = { ...meta, storedChars: packed.length }
  removeDataset() // free the old copy first: two would not fit
  try {
    localStorage.setItem(DATA_KEY, packed)
    localStorage.setItem(META_KEY, JSON.stringify(stored))
  } catch (error) {
    removeDataset()
    if (isQuotaError(error)) throw new StorageFullError(packed.length)
    throw error
  }
  return stored
}

export function updateMeta(meta: StoredDataset): void {
  localStorage.setItem(META_KEY, JSON.stringify(meta))
}

/** The stored dataset, checked against its checksum, or null when none is stored. */
export async function loadDataset(): Promise<Recovered | null> {
  const metaText = localStorage.getItem(META_KEY)
  const packed = localStorage.getItem(DATA_KEY)
  if (!metaText || !packed) return null
  const meta = JSON.parse(metaText) as StoredDataset
  const gzipBytes = unpack(packed, meta.gzipBytes)
  let verified = false
  try {
    verified = (await sha256(await gunzip(gzipBytes))) === meta.checksum
  } catch {
    // Damaged too badly to decompress: the same outcome as a checksum mismatch.
  }
  return { meta, gzip: gzipBytes, verified }
}

export function removeDataset(): void {
  localStorage.removeItem(DATA_KEY)
  localStorage.removeItem(META_KEY)
}

async function pipe(bytes: Uint8Array, transform: GenericTransformStream): Promise<Uint8Array> {
  const stream = new Blob([bytes as BlobPart]).stream().pipeThrough(transform)
  return new Uint8Array(await new Response(stream).arrayBuffer())
}

function isQuotaError(error: unknown): boolean {
  return (
    error instanceof DOMException &&
    (error.name === 'QuotaExceededError' || error.name === 'NS_ERROR_DOM_QUOTA_REACHED')
  )
}
