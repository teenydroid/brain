// The solver's eyes and hand on the Gateway's managed browser, over CDP (src/browser/cdp.ts).
// A picture is the browser's own screenshot of one part of the viewport, scaled so both sides
// fall in what Jev reads (280 to 1568 pixels a side, tinyinference request/image.rs). A press is
// a trusted pointer event at a viewport point, as TinyComputer's `Browser::press_point` was.
import { capturePng, evaluate, pressPoint, type CdpSession, type Rect } from "../../src/browser/cdp.js";
import type { Shot } from "./jev.js";
import { parseScan, SCAN_SCRIPT, type CaptchaPage, type Scan } from "./solve.js";

export const MIN_SIDE = 280;
export const MAX_SIDE = 1568;
/** A wider part is grown (with the page around it) to this aspect, so it can be scaled into both bounds. */
const MAX_ASPECT = 5;

/**
 * Where to photograph `rect` and at what scale: inside the viewport, at most 5:1, and scaled so the PNG's shorter
 * side is at least MIN_SIDE and its longer at most MAX_SIDE. Undefined when nothing of it is in the viewport.
 */
export function fitClip(rect: Rect, viewport: { width: number; height: number }): (Rect & { scale: number }) | undefined {
  let x0 = Math.max(0, rect.x);
  let y0 = Math.max(0, rect.y);
  let x1 = Math.min(viewport.width, rect.x + rect.width);
  let y1 = Math.min(viewport.height, rect.y + rect.height);
  if (!(x1 - x0 >= 1 && y1 - y0 >= 1)) return undefined;
  const growAxis = (lo: number, hi: number, want: number, limit: number): [number, number] => {
    const t = Math.min(want, limit);
    const start = Math.min(Math.max(0, lo - (t - (hi - lo)) / 2), limit - t);
    return [start, start + t];
  };
  if (x1 - x0 > (y1 - y0) * MAX_ASPECT) [y0, y1] = growAxis(y0, y1, (x1 - x0) / MAX_ASPECT, viewport.height);
  else if (y1 - y0 > (x1 - x0) * MAX_ASPECT) [x0, x1] = growAxis(x0, x1, (y1 - y0) / MAX_ASPECT, viewport.width);
  const width = x1 - x0;
  const height = y1 - y0;
  // A little over the bound on each side, so the browser's rounding never lands under it.
  let scale = Math.min(width, height) < MIN_SIDE + 1 ? (MIN_SIDE + 1) / Math.min(width, height) : 1;
  if (Math.max(width, height) * scale > MAX_SIDE - 1) scale = (MAX_SIDE - 1) / Math.max(width, height);
  return { x: x0, y: y0, width, height, scale };
}

export class CdpCaptchaPage implements CaptchaPage {
  private viewport: { width: number; height: number } | undefined;

  constructor(private readonly session: CdpSession) {}

  async scan(): Promise<Scan | undefined> {
    try {
      const s = parseScan(await evaluate(this.session, SCAN_SCRIPT));
      if (s) this.viewport = s.viewport;
      return s;
    } catch {
      return undefined;
    }
  }

  async shoot(rect: Rect): Promise<Shot | undefined> {
    if (!this.viewport) return undefined;
    const clip = fitClip(rect, this.viewport);
    if (!clip) return undefined;
    try {
      const png = await capturePng(this.session, clip);
      return { rect: { x: clip.x, y: clip.y, width: clip.width, height: clip.height }, png };
    } catch {
      return undefined;
    }
  }

  async press(x: number, y: number): Promise<boolean> {
    if (!this.viewport || x < 0 || y < 0 || x > this.viewport.width || y > this.viewport.height) return false;
    try {
      await pressPoint(this.session, x, y);
      return true;
    } catch {
      return false;
    }
  }

  pause(ms: number): Promise<void> {
    return new Promise((resolve) => setTimeout(resolve, ms));
  }
}
