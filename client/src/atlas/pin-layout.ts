export interface LabelBox { left: number; top: number; right: number; bottom: number }
const GAP = 5
const clamp = (n: number, min: number, max: number) => Math.max(min, Math.min(max, n))

// Move labels, never the projected model anchors. Prefer the closest free spot above each roof.
export function placeLabel(x: number, y: number, w: number, h: number, vw: number, vh: number, used: LabelBox[]) {
  const left = x - w / 2, top = y - 9 - h
  if (x < 0 || x > vw || y < 0 || y > vh) return {dx: 0, dy: 0}
  const start = clamp(left, GAP, vw - w - GAP), firstY = clamp(top, GAP, vh - h - GAP)
  let bx = start, by = firstY, cost = Infinity, gap = GAP
  // Connect the pin to the edge facing the anchor, never through its own text.
  // Prefer above, but switch sides before drawing a long leader across other cards.
  const tryLane = (row: number) => {
    if (row < gap || row+h > vh-gap || (row < y+gap && row+h > y-gap)) return
    const vertical = row > y ? (row-y-9)**2 + 18**2 : (row-top)**2
    if (vertical >= cost) return
    const lane = used.filter(b => row < b.bottom + gap && row + h > b.top - gap)
    const consider = (l: number) => {
      if (l < gap || l + w > vw - gap || lane.some(b => l < b.right + gap && l + w > b.left - gap)) return
      const score = (l - left) ** 2 + vertical
      if (score < cost) { cost = score; bx = l; by = row }
    }
    consider(start)
    for (const b of lane) { consider(b.left - w - gap); consider(b.right + gap) }
  }
  function arrange() {
    tryLane(firstY)
    if (cost === 0) return
    tryLane(y+9)
    for (const b of used) {
      tryLane(b.top-h-gap)
      tryLane(b.bottom+gap)
    }
  }
  arrange()
  // On a narrow screen reclaim the decorative gutter before overlapping a pin.
  if (cost === Infinity) {
    gap = 1
    arrange()
  }
  used.push({left: bx, top: by, right: bx + w, bottom: by + h})
  return {dx: bx - left, dy: by - top}
}
