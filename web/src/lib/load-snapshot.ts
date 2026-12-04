/**
 * Builds the home page's snapshot from the same loaders it used to call on
 * every request. Runs once, at build time.
 */

import { loadReceipts } from './receipts'
import type { HomeSnapshot } from './snapshot'
import { loadStats } from './stats'

export async function loadHomeSnapshot(): Promise<HomeSnapshot> {
  const [receipts, stats] = await Promise.all([loadReceipts(), loadStats()])
  return { generatedAt: new Date().toISOString(), receipts, stats }
}

