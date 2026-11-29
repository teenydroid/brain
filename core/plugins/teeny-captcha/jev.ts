// Jev, the decision model the captcha solver asks: a request names images and asks typed questions
// about them, and the answer is a probability per question. Ported from tinyinference-decisions
// (tinyhumansai/tinyinference: request/types.rs, response/types.rs, client/, emulation/), which is
// what OpenHuman's TinyComputer used:
//
//   POST https://api.typesafe.ai/v1/systemone           (provider type_safe, model jev-preview)
//   POST https://api.surplusintelligence.ai/v1/decisions (provider surplus,   model jev-1.14)
//   Authorization: Bearer <key>; TypeSafe-Danger-Zone-Images: true when it carries an image
//   {state, model, questions: {id: {type, instructions, criteria?}}, assets: {key: {type: "image", format: "png", data_base64}}}
//   -> {model, answers: {id: {type: "choice"|"noul"|"box", ...}}, usage}
//
// Surplus does not answer Box questions ("where is X in this image"), so a Box is emulated as there:
// the image's region is cut into a 4 by 4 grid, each cell is asked about as its own image (a Noul),
// the box is the positive cells connected to the best one, and a second round grids that box again.
// Here a cell is not cut out of a picture: it is photographed again from the page at that place
// (the Eyes), so no image library is needed.
import type { Rect } from "../../src/browser/cdp.js";

export type Provider = "surplus" | "type_safe";

export const ENDPOINTS: Record<Provider, string> = {
  type_safe: "https://api.typesafe.ai/v1/systemone",
  surplus: "https://api.surplusintelligence.ai/v1/decisions",
};
/** automation.py CAPTCHA_MODELS: Surplus has no `jev-preview` alias. */
export const DEFAULT_MODELS: Record<Provider, string> = { type_safe: "jev-preview", surplus: "jev-1.14" };
const IMAGE_OPT_IN_HEADER = "TypeSafe-Danger-Zone-Images";

/** emulation/geometry.rs */
export const POSITIVE = 0.5;
export const EMULATION_GRID = 4;
const MIN_REFINE_CELL_PX = 16;
const MAX_REFINE_ASPECT = 4;

/** A picture of one part of the page: what was photographed (viewport CSS pixels) and the PNG. */
export interface Shot {
  rect: Rect;
  png: string;
}

export type Question =
  | { type: "choice"; instructions: unknown; criteria: Record<string, unknown> }
  | { type: "noul"; instructions: unknown; criteria?: { true: unknown; false: unknown } }
  | { type: "box"; instructions: string; image: string };

export interface BoxAnswer {
  type: "box";
  box: { top: number; bottom: number; left: number; right: number };
  confidence: number;
}
export type Answer = { type: "choice"; choice: string; probabilities?: Record<string, number>; confidence?: number } | { type: "noul"; noul: number } | BoxAnswer;

/** One request: the images by name (each is put in the state under its name), the questions by id. */
export interface Ask {
  note: string;
  images: Record<string, Shot>;
  questions: Record<string, Question>;
}

export type Post = (url: string, init: { headers: Record<string, string>; body: string; signal: AbortSignal }) => Promise<{ ok: boolean; status: number; json: () => Promise<unknown> }>;

export const assetKey = (name: string): string => `captcha-image-${name}`;

/** Photographs a part of the page; used to emulate a Box question. */
export type Eyes = (rect: Rect) => Promise<Shot>;

export interface JevOptions {
  provider: Provider;
  model: string;
  key: string;
  post?: Post;
  timeoutMs?: number;
  /** Called before every request; false stops the solver (its budget is spent). */
  reserve?: () => boolean;
}

export class JevBudgetSpent extends Error {}

export class Jev {
  constructor(private readonly o: JevOptions) {}

  /** The wire request for `ask`, Box questions included as-is (a provider that answers them natively). */
  wire(ask: Ask): Record<string, unknown> {
    const state: Record<string, unknown> = { note: ask.note };
    const assets: Record<string, unknown> = {};
    for (const [name, shot] of Object.entries(ask.images)) {
      state[name] = assetKey(name);
      assets[assetKey(name)] = { type: "image", format: "png", data_base64: shot.png };
    }
    const questions: Record<string, unknown> = {};
    for (const [id, q] of Object.entries(ask.questions)) {
      questions[id] = q.type === "box" ? { type: "box", instructions: q.instructions } : q;
    }
    return { state, model: this.o.model, questions, ...(Object.keys(assets).length > 0 ? { assets } : {}) };
  }

  private async post(body: Record<string, unknown>): Promise<Record<string, Answer>> {
    if (this.o.reserve && !this.o.reserve()) throw new JevBudgetSpent("the solver has asked Jev as often as one try may");
    const post: Post = this.o.post ?? ((url, init) => fetch(url, { method: "POST", ...init }));
    const needsOptIn = body.assets !== undefined || Object.values(body.questions as Record<string, { type: string }>).some((q) => q.type === "box");
    const res = await post(ENDPOINTS[this.o.provider], {
      headers: { "content-type": "application/json", authorization: `Bearer ${this.o.key}`, ...(needsOptIn ? { [IMAGE_OPT_IN_HEADER]: "true" } : {}) },
      body: JSON.stringify(body),
      signal: AbortSignal.timeout(this.o.timeoutMs ?? 30_000),
    });
    // The status only: a provider's error body could echo the request, and the request holds the key's owner's page.
    if (!res.ok) throw new Error(`Jev answered HTTP ${res.status}`);
    const doc = (await res.json()) as { answers?: unknown };
    if (!doc || typeof doc !== "object" || !doc.answers || typeof doc.answers !== "object") throw new Error("Jev's answer has no answers");
    const answers = doc.answers as Record<string, Answer>;
    for (const id of Object.keys(body.questions as object)) {
      if (!answers[id] || typeof answers[id] !== "object") throw new Error(`Jev did not answer ${id}`);
    }
    return answers;
  }

  /**
   * Asks `ask`. On Surplus its Box questions are taken out and answered by photographing grid cells of the image
   * they name (`eyes`) and asking a Noul per cell; the answers come back in the same shape either way, a box as
   * fractions of its image.
   */
  async evaluate(ask: Ask, eyes: Eyes): Promise<Record<string, Answer>> {
    if (this.o.provider !== "surplus") return this.post(this.wire(ask));
    const boxes = Object.entries(ask.questions).filter((e): e is [string, Extract<Question, { type: "box" }>] => e[1].type === "box");
    const rest = Object.fromEntries(Object.entries(ask.questions).filter(([, q]) => q.type !== "box"));
    const out: Record<string, Answer> = Object.keys(rest).length > 0 ? await this.post(this.wire({ ...ask, questions: rest })) : {};
    for (const [id, q] of boxes) {
      const source = ask.images[q.image];
      if (!source) throw new Error(`box ${id} names no image ${q.image}`);
      out[id] = await this.emulateBox(ask.note, q, source, eyes);
    }
    return out;
  }

  private async probeRound(note: string, q: Extract<Question, { type: "box" }>, source: Shot, region: Rect, eyes: Eyes): Promise<Pick> {
    const cells = grid(region, EMULATION_GRID);
    const images: Record<string, Shot> = { [q.image]: source };
    const questions: Record<string, Question> = {};
    for (const [i, cell] of cells.entries()) {
      const name = `tile_${i + 1}`;
      images[name] = await eyes(cell);
      questions[name] = {
        type: "noul",
        instructions: `\`${name}\` is a tile cut from the image \`${q.image}\`. Judge only the tile \`${name}\`. Does it show all or part of the following? ${q.instructions}`,
        criteria: { true: "The tile shows all or part of it.", false: "The tile shows none of it." },
      };
    }
    const answers = await this.post(this.wire({ note, images, questions }));
    const probabilities = cells.map((_, i) => {
      const a = answers[`tile_${i + 1}`];
      return a && a.type === "noul" && Number.isFinite(a.noul) ? a.noul : 0;
    });
    return pick(cells, probabilities, EMULATION_GRID);
  }

  private async emulateBox(note: string, q: Extract<Question, { type: "box" }>, source: Shot, eyes: Eyes): Promise<BoxAnswer> {
    let chosen = await this.probeRound(note, q, source, source.rect, eyes);
    const again = chosen.found ? refinementRegion(chosen.rect, source.rect, EMULATION_GRID) : undefined;
    if (again) {
      const second = await this.probeRound(note, q, source, again, eyes);
      if (second.found) chosen = second;
    }
    const r = source.rect;
    return {
      type: "box",
      box: {
        left: (chosen.rect.x - r.x) / r.width,
        right: (chosen.rect.x + chosen.rect.width - r.x) / r.width,
        top: (chosen.rect.y - r.y) / r.height,
        bottom: (chosen.rect.y + chosen.rect.height - r.y) / r.height,
      },
      confidence: chosen.found ? chosen.confidence : 0,
    };
  }
}

export interface Pick {
  rect: Rect;
  confidence: number;
  found: boolean;
}

/** `region` cut into an n by n grid, row by row. */
export function grid(region: Rect, n: number): Rect[] {
  const out: Rect[] = [];
  for (let row = 0; row < n; row++) {
    for (let col = 0; col < n; col++) {
      const x0 = region.x + (region.width * col) / n;
      const y0 = region.y + (region.height * row) / n;
      out.push({ x: x0, y: y0, width: region.width / n, height: region.height / n });
    }
  }
  return out;
}

function union(a: Rect, b: Rect): Rect {
  const x = Math.min(a.x, b.x);
  const y = Math.min(a.y, b.y);
  return { x, y, width: Math.max(a.x + a.width, b.x + b.width) - x, height: Math.max(a.y + a.height, b.y + b.height) - y };
}

/** The best cell, grown by every positive cell connected to it (8-neighbours); geometry.rs `pick`. */
export function pick(cells: readonly Rect[], probabilities: readonly number[], n: number): Pick {
  let best = 0;
  for (let i = 1; i < probabilities.length; i++) if ((probabilities[i] ?? 0) > (probabilities[best] ?? 0)) best = i;
  const confidence = probabilities[best] ?? 0;
  const found = confidence >= POSITIVE;
  let rect = cells[best] as Rect;
  if (found) {
    const seen = new Array<boolean>(cells.length).fill(false);
    const pending = [best];
    seen[best] = true;
    while (pending.length > 0) {
      const i = pending.pop() as number;
      rect = union(rect, cells[i] as Rect);
      const row = Math.floor(i / n);
      const col = i % n;
      for (let r = Math.max(0, row - 1); r <= Math.min(n - 1, row + 1); r++) {
        for (let c = Math.max(0, col - 1); c <= Math.min(n - 1, col + 1); c++) {
          const j = r * n + c;
          if (!seen[j] && (probabilities[j] ?? 0) >= POSITIVE) {
            seen[j] = true;
            pending.push(j);
          }
        }
      }
    }
  }
  return { rect, confidence, found };
}

/** The box found, widened to at most 4:1 inside the image, to grid again; none when it is the image or too small. */
export function refinementRegion(chosen: Rect, image: Rect, n: number): Rect | undefined {
  const region = { ...chosen };
  const grow = (start: number, length: number, target: number, lo: number, hi: number): [number, number] => {
    const t = Math.min(target, hi - lo);
    const s = Math.min(Math.max(lo, start - (t - length) / 2), hi - t);
    return [s, t];
  };
  if (region.width > region.height * MAX_REFINE_ASPECT) {
    [region.y, region.height] = grow(region.y, region.height, region.width / MAX_REFINE_ASPECT, image.y, image.y + image.height);
  } else if (region.height > region.width * MAX_REFINE_ASPECT) {
    [region.x, region.width] = grow(region.x, region.width, region.height / MAX_REFINE_ASPECT, image.x, image.x + image.width);
  }
  const same = Math.abs(region.x - image.x) < 0.5 && Math.abs(region.y - image.y) < 0.5 && Math.abs(region.width - image.width) < 0.5 && Math.abs(region.height - image.height) < 0.5;
  const tooSmall = Math.min(region.width, region.height) < MIN_REFINE_CELL_PX * n;
  return same || tooSmall ? undefined : region;
}
