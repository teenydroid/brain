/**
 * The home page's data as one snapshot. GitHub Pages serves the page as plain
 * files, so nothing is read at request time: the page renders once at build
 * time from this snapshot (src/lib/load-snapshot.ts) and the browser never
 * fetches it again.
 *
 * A snapshot is public input like everything else the page reads, so
 * checkSnapshot tells a well-formed one from anything else.
 */

import type { Receipts } from './receipts'
import type { Stats } from './stats'

export type HomeSnapshot = {
  generatedAt: string
  receipts: Receipts
  stats: Stats
}

/** The top-level keys the snapshot must carry, every one an object. */
const KEYS: (keyof HomeSnapshot)[] = ['receipts', 'stats']

function isObject(v: unknown): v is Record<string, unknown> {
  return typeof v === 'object' && v !== null && !Array.isArray(v)
}

/** The snapshot if it has the expected shape, otherwise undefined. */
export function checkSnapshot(body: unknown): HomeSnapshot | undefined {
  if (!isObject(body) || typeof body.generatedAt !== 'string' || Number.isNaN(Date.parse(body.generatedAt))) {
    return undefined
  }
  for (const key of KEYS) {
    if (!isObject(body[key])) return undefined
  }
  return body as HomeSnapshot
}
