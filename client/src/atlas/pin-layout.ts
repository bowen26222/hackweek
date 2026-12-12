export interface LabelBox { left: number; top: number; right: number; bottom: number }
const GAP = 5
const clamp = (n: number, min: number, max: number) => Math.max(min, Math.min(max, n))

// Move labels, never the projected model anchors. Prefer the closest free spot above each roof.
export function placeLabel(x: number, y: number, w: number, h: number, vw: number, vh: number, used: LabelBox[]) {
  const left = x - w / 2, top = y - 9 - h
  if (x < 0 || x > vw || y < 0 || y > vh) return {dx: 0, dy: 0}
  const start = clamp(left, GAP, vw - w - GAP), firstY = clamp(top, GAP, vh - h - GAP)
  let bx = start, by = firstY, cost = Infinity
  const tryLane = (row: number) => {
    const lane = used.filter(b => row < b.bottom + GAP && row + h > b.top - GAP)
    const consider = (l: number) => {
      if (l < GAP || l + w > vw - GAP || lane.some(b => l < b.right + GAP && l + w > b.left - GAP)) return
      const score = (l - left) ** 2 + (row - top) ** 2
      if (score < cost) { cost = score; bx = l; by = row }
    }
    consider(start)
    for (const b of lane) { consider(b.left - w - GAP); consider(b.right + GAP) }
  }
  tryLane(firstY)
  if (cost > 0) for (const b of used) {
    const row = b.top - h - GAP
    if (row >= GAP && (row - top) ** 2 < cost) tryLane(row)
  }
  // A full day of classes can fill every lane above a northern court. Only
  // then use the lower lanes rather than laying a second card over the first.
  if (cost === Infinity) for (const b of used) {
    const row = b.bottom + GAP
    if (row+h <= vh-GAP && (row-top)**2 < cost) tryLane(row)
  }
  used.push({left: bx, top: by, right: bx + w, bottom: by + h})
  return {dx: bx - left, dy: by - top}
}
