import { beforeEach, expect, test } from 'vitest'
import {
  gunzip,
  gzip,
  isGzip,
  loadDataset,
  pack,
  saveDataset,
  sha256,
  StorageFullError,
  type StoredDataset,
  unpack,
} from './storage'
import { useStorage } from './testStorage'

const bytesOf = (length: number) => Uint8Array.from({ length }, (_, i) => (i * 73 + (i >> 5)) % 256)

async function dataset(text: string): Promise<{ meta: StoredDataset; packed: Uint8Array }> {
  const bytes = new TextEncoder().encode(text)
  const packed = await gzip(bytes)
  const meta: StoredDataset = {
    fileName: 'abb.json',
    fileBytes: bytes.length,
    gzipBytes: packed.length,
    storedChars: 0,
    checksum: await sha256(bytes),
    pageCount: 1,
    documentCount: 0,
    servicePointCount: 0,
    languages: { az: 1 },
    generatedAt: '2026-12-20T00:00:00Z',
    storedAt: '2026-12-20T00:00:00Z',
  }
  return { meta, packed }
}

beforeEach(() => {
  useStorage()
})

test('packing gives back every byte, at every length', () => {
  for (const length of [...Array(64).keys(), 8192 * 2, 100_003]) {
    const bytes = bytesOf(length)
    expect(unpack(pack(bytes), length)).toEqual(bytes)
  }
})

test('packing takes 15 bits per character and avoids surrogates', () => {
  const text = pack(bytesOf(3000))
  expect(text.length).toBe(Math.ceil((3000 * 8) / 15))
  const units = Array.from(text, (char) => char.charCodeAt(0))
  expect(Math.min(...units)).toBeGreaterThanOrEqual(0x1000)
  expect(Math.max(...units)).toBeLessThanOrEqual(0x8fff)
})

test('a truncated copy is noticed', () => {
  expect(() => unpack(pack(bytesOf(100)).slice(0, -2), 100)).toThrow('truncated')
})

test('a saved dataset comes back verified', async () => {
  const { meta, packed } = await dataset('{"title": "Kredit üzrə - 2,5%"}')
  saveDataset(meta, packed)
  const found = await loadDataset()
  expect(found?.verified).toBe(true)
  expect(new TextDecoder().decode(await gunzip(found!.gzip))).toContain('üzrə')
})

test('a copy that changed is not trusted', async () => {
  const kept = useStorage()
  const { meta, packed } = await dataset('{"title": "Tariflər"}')
  saveDataset(meta, packed)
  const data = kept.get('abb.dataset.gz15')!
  kept.set('abb.dataset.gz15', data.slice(0, 8) + pack(Uint8Array.of(1, 2)) + data.slice(10))
  expect((await loadDataset())?.verified).toBe(false)
})

test('a full storage is named, and keeps no half-written copy', async () => {
  const kept = useStorage(10)
  const { meta, packed } = await dataset('{"title": "Tariflər"}')
  expect(() => saveDataset(meta, packed)).toThrow(StorageFullError)
  expect(kept.size).toBe(0)
})

test('gzip files are told from JSON', async () => {
  expect(isGzip(await gzip(bytesOf(10)))).toBe(true)
  expect(isGzip(new TextEncoder().encode('{}'))).toBe(false)
})
