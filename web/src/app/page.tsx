import { HomeLive } from "@/components/home-live"
import { loadHomeSnapshot } from "@/lib/load-snapshot"

// Read once at build time: the page is a static export, and nothing in the
// browser reads it again.
export default async function Home() {
  return <HomeLive initial={await loadHomeSnapshot()} />
}
