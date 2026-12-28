// The sea chemistry map's tiles: a Leaflet grid layer that draws each tile from this server's PNG onto a canvas. Asked
// with fetch and not by an <img>, so a busy server (503) is told from a tile that does not exist (404) and asked again,
// and a tile scrolled away is no longer asked for. A canvas needs no blob: address, which the page's policy refuses.
//
// A model's cells are kilometres wide, so near by its tiles are squares. With `cellZoom` a tile nearer than that is drawn
// from the service's tiles of that zoom, where a pixel is about a cell, enlarged with the colours running from one to the
// next (`sourceOf`). One such tile serves many of the map's, so there is less to ask for as well.
import { GridLayer, type Coords, type DoneCallback, type GridLayerOptions } from 'leaflet';

import { ask, NoAnswer, sourceOf, type Queue } from './seamap.js';

const SIDE = 256;

export interface At { x: number; y: number; z: number }
export interface Told { asked: () => void; ended: (failed: boolean) => void }

export class ServerTiles extends GridLayer {
  private readonly leaving = new WeakMap<HTMLElement, AbortController>();
  private readonly gone = new AbortController();
  private readonly sources = new Map<string, Promise<ImageBitmap | null>>();

  constructor(private readonly address: (at: At) => string, private readonly queue: Queue, private readonly told: Told,
    options: GridLayerOptions, private readonly cellZoom?: number) {
    super({ tileSize: SIDE, ...options });
    this.on('tileunload', (event) => this.leaving.get(event.tile)?.abort());
    this.on('remove', () => this.gone.abort());
  }

  protected override createTile(at: Coords, done: DoneCallback): HTMLElement {
    const tile = document.createElement('canvas');
    tile.width = SIDE;
    tile.height = SIDE;
    const leave = new AbortController();
    this.leaving.set(tile, leave);
    this.told.asked();
    const drawn = this.cellZoom !== undefined && at.z > this.cellZoom
      ? this.smoothly(tile, at, this.cellZoom) : this.plainly(tile, at, leave.signal);
    drawn.then(() => { this.told.ended(false); done(undefined, tile); }, (error: Error) => {
      this.told.ended(!leave.signal.aborted && !this.gone.signal.aborted);
      done(error, tile);
    });
    return tile;
  }

  /** The picture at `at`, or null where the layer has nothing. */
  private picture(at: At, signal: AbortSignal): Promise<ImageBitmap | null> {
    return this.queue.run(async () => {
      const response = await ask(this.address(at), signal);
      if (response.status === 404) return null;
      if (!response.ok) throw new NoAnswer(String(response.status));
      return createImageBitmap(await response.blob());
    }, signal);
  }

  private async plainly(tile: HTMLCanvasElement, at: At, signal: AbortSignal): Promise<void> {
    const picture = await this.picture(at, signal);
    if (!picture) return;
    tile.getContext('2d')?.drawImage(picture, 0, 0, SIDE, SIDE);
    picture.close();
  }

  /** One of the tiles the others are drawn from, asked once; one that did not arrive is asked again by the next. */
  private source(at: At): Promise<ImageBitmap | null> {
    const key = `${at.x}/${at.y}`;
    const known = this.sources.get(key);
    if (known) return known;
    const asked = this.picture(at, this.gone.signal);
    this.sources.set(key, asked);
    asked.catch(() => { this.sources.delete(key); });
    return asked;
  }

  private async smoothly(tile: HTMLCanvasElement, at: At, from: number): Promise<void> {
    const { side, parts, left, top, scale } = sourceOf(at.x, at.y, at.z, from);
    const pictures = await Promise.all(parts.map((part) => this.source({ x: part.x, y: part.y, z: from })));
    const cells = document.createElement('canvas');
    cells.width = side;
    cells.height = side;
    const [put, draw] = [cells.getContext('2d'), tile.getContext('2d')];
    if (!put || !draw) return;
    pictures.forEach((picture, index) => { const part = parts[index]; if (picture && part) put.drawImage(picture, part.left, part.top, SIDE, SIDE); });
    draw.imageSmoothingEnabled = true;
    draw.imageSmoothingQuality = 'high';
    draw.drawImage(cells, left, top, side * scale, side * scale);
  }
}
