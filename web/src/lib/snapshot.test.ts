import { afterEach, describe, expect, it, vi } from "vitest"
import { loadHomeSnapshot } from "./load-snapshot"
import { checkSnapshot } from "./snapshot"

const HOME = {
  generatedAt: "2026-11-28T12:00:00.000Z",
  anatomy: { source: "live" },
  repo: { source: "live" },
  receipts: { source: "live", latest: [], tally: [] },
  stats: { source: "live" },
}

afterEach(() => vi.unstubAllGlobals())

describe("checkSnapshot", () => {
  it("takes a snapshot with every section", () => {
    expect(checkSnapshot(HOME)).toEqual(HOME)
  })

  it("refuses one with a section missing, the wrong type, or no valid time", () => {
    const noStats = Object.fromEntries(Object.entries(HOME).filter(([key]) => key !== "stats"))
    expect(checkSnapshot(noStats)).toBeUndefined()
    expect(checkSnapshot({ ...HOME, receipts: [] })).toBeUndefined()
    expect(checkSnapshot({ ...HOME, generatedAt: "yesterday" })).toBeUndefined()
    expect(checkSnapshot(null)).toBeUndefined()
  })
})

describe("building the snapshot", () => {
  it("always produces a well-formed snapshot, even with GitHub unreachable", async () => {
    vi.stubGlobal("fetch", async () => new Response("", { status: 503 }))
    const home = await loadHomeSnapshot()
    expect(checkSnapshot(JSON.parse(JSON.stringify(home)))).toBeTruthy()
    expect(home.receipts.source).toBe("unavailable")
  })
})

describe("the built site", () => {
  it("has no /rewards page and nothing that fetches data in the browser", async () => {
    const { existsSync, readFileSync } = await import("node:fs")
    const { join } = await import("node:path")
    const root = join(__dirname, "..")
    expect(existsSync(join(root, "app/rewards"))).toBe(false)
    expect(existsSync(join(root, "lib/use-snapshot.ts"))).toBe(false)
    const footer = readFileSync(join(root, "components/site-footer.tsx"), "utf8")
    const sitemap = readFileSync(join(root, "app/sitemap.ts"), "utf8")
    expect(footer + sitemap).not.toContain("/rewards")
  })
})
