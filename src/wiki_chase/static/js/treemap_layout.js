/**
 * Pure, DOM-free squarified treemap layout engine (Bruls-Huizing-van Wijk)
 * and perceptual/exact weight transforms. Safe to import in both browser
 * ES modules and Node.js unit tests (`node --test`).
 */

export const BALANCED_EXPONENT = 0.65;

/**
 * Compute tile layout weight from whole-page term occurrence count.
 * - "balanced": count^0.65 compresses extreme Zipf skew so 1-mention bridges stay visible
 * - "exact": linear area proportional to raw term_count
 */
export function weightFor(termCount, scale = "balanced") {
  const numeric = Number(termCount);
  const clamped = Number.isFinite(numeric) && numeric >= 1 ? numeric : 1;
  return scale === "exact" ? clamped : Math.pow(clamped, BALANCED_EXPONENT);
}

function worstAspectRatio(rowAreas, shortSide) {
  if (rowAreas.length === 0 || shortSide <= 0) return Infinity;
  let sum = 0;
  let minA = Infinity;
  let maxA = 0;
  for (const a of rowAreas) {
    sum += a;
    if (a < minA) minA = a;
    if (a > maxA) maxA = a;
  }
  if (sum <= 0 || minA <= 0) return Infinity;
  const sideSq = shortSide * shortSide;
  const sumSq = sum * sum;
  return Math.max((sideSq * maxA) / sumSq, sumSq / (sideSq * minA));
}

/**
 * Lay out positive-weight items inside `rect = { x, y, width, height }` using
 * the Bruls-Huizing-van Wijk squarified treemap algorithm.
 *
 * Input items must have a positive numeric `.weight` property.
 * Returns `[{ item, weight, x, y, width, height }]` sorted descending by weight
 * (stable tie-break by original input order).
 */
export function computeSquarifiedLayout(items, rect) {
  if (!Array.isArray(items) || items.length === 0 || !rect) {
    return [];
  }
  const rectX = Number(rect.x) || 0;
  const rectY = Number(rect.y) || 0;
  const rectW = Number(rect.width) || 0;
  const rectH = Number(rect.height) || 0;
  if (rectW <= 0 || rectH <= 0) {
    return [];
  }

  const normalized = [];
  let totalWeight = 0;
  for (let i = 0; i < items.length; i += 1) {
    const item = items[i];
    const weight = Number(item?.weight);
    if (!Number.isFinite(weight) || weight <= 0) continue;
    normalized.push({ item, weight, origIdx: i });
    totalWeight += weight;
  }
  if (normalized.length === 0 || totalWeight <= 0) {
    return [];
  }

  normalized.sort((a, b) => {
    if (b.weight !== a.weight) return b.weight - a.weight;
    return a.origIdx - b.origIdx;
  });

  const totalArea = rectW * rectH;
  const entries = normalized.map((entry) => ({
    ...entry,
    area: (entry.weight / totalWeight) * totalArea,
  }));

  const placed = [];
  let remX = rectX;
  let remY = rectY;
  let remW = rectW;
  let remH = rectH;

  const commitRow = (row) => {
    if (row.length === 0) return;
    let rowArea = 0;
    for (const entry of row) {
      rowArea += entry.area;
    }
    if (remW >= remH) {
      // Lay vertical strip along the left edge
      const stripW = remH > 0 ? Math.min(remW, rowArea / remH) : 0;
      let cursorY = remY;
      for (let i = 0; i < row.length; i += 1) {
        const entry = row[i];
        const h =
          i === row.length - 1
            ? Math.max(0, remY + remH - cursorY)
            : rowArea > 0
              ? (entry.area / rowArea) * remH
              : 0;
        placed.push({
          item: entry.item,
          weight: entry.weight,
          x: remX,
          y: cursorY,
          width: Math.max(0, stripW),
          height: Math.max(0, h),
        });
        cursorY += h;
      }
      remX += stripW;
      remW = Math.max(0, remW - stripW);
    } else {
      // Lay horizontal strip along the top edge
      const stripH = remW > 0 ? Math.min(remH, rowArea / remW) : 0;
      let cursorX = remX;
      for (let i = 0; i < row.length; i += 1) {
        const entry = row[i];
        const w =
          i === row.length - 1
            ? Math.max(0, remX + remW - cursorX)
            : rowArea > 0
              ? (entry.area / rowArea) * remW
              : 0;
        placed.push({
          item: entry.item,
          weight: entry.weight,
          x: cursorX,
          y: remY,
          width: Math.max(0, w),
          height: Math.max(0, stripH),
        });
        cursorX += w;
      }
      remY += stripH;
      remH = Math.max(0, remH - stripH);
    }
  };

  let row = [];
  let rowAreas = [];
  for (const entry of entries) {
    const shortSide = Math.min(remW, remH);
    if (row.length === 0) {
      row.push(entry);
      rowAreas.push(entry.area);
      continue;
    }
    const currentWorst = worstAspectRatio(rowAreas, shortSide);
    rowAreas.push(entry.area);
    const nextWorst = worstAspectRatio(rowAreas, shortSide);
    if (nextWorst <= currentWorst) {
      row.push(entry);
    } else {
      rowAreas.pop();
      commitRow(row);
      row = [entry];
      rowAreas = [entry.area];
    }
  }
  commitRow(row);

  return placed;
}

/**
 * Sort placed rectangles in deterministic reading order (top-to-bottom, then left-to-right)
 * using integer-quantized row buckets for strict weak ordering in arrow-key navigation.
 */
export function sortReadingOrder(placedItems) {
  return [...placedItems].sort((a, b) => {
    const ay = Math.round(a.y);
    const by = Math.round(b.y);
    if (ay !== by) return ay - by;
    return a.x - b.x;
  });
}
