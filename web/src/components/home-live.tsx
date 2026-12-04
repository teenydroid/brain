'use client'

import { Different } from '@/components/sections/different'
import { Hero } from '@/components/sections/hero'
import { PresenceSection } from '@/components/sections/presence'
import { TinySection } from '@/components/sections/tiny'
import { ReceiptsSection } from '@/components/sections/receipts'
import { XSpotlight } from '@/components/sections/x-spotlight'
import type { HomeSnapshot } from '@/lib/snapshot'

/** The home page, rendered from the snapshot it was built with. */
export function HomeLive({ initial }: { initial: HomeSnapshot }) {
  const { receipts, stats } = initial
  return (
    <>
      <Hero receipts={receipts} />
      <TinySection />
      <XSpotlight stats={stats} receipts={receipts} />
      <Different />
      <div id="find">
        <PresenceSection />
      </div>
      <ReceiptsSection receipts={receipts} />
    </>
  )
}
