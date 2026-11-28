/**
 * Builds the home page's snapshot from the same loaders it used to call on
 * every request. Runs once, at build time.
 */

import { loadAnatomy, loadRepo } from './brain-repo'
import { loadReceipts } from './receipts'
import type { HomeSnapshot } from './snapshot'
import { loadStats } from './stats'

export async function loadHomeSnapshot(): Promise<HomeSnapshot> {
  const [anatomy, repo, receipts, stats] = await Promise.all([loadAnatomy(), loadRepo(), loadReceipts(), loadStats()])
  return { generatedAt: new Date().toISOString(), anatomy, repo, receipts, stats }
}

