'use strict';
/* The studio's own chess set: low-poly pieces, lit from the left like the game's mountains.
   A piece is the outline of its right half (x from 24, on a 48 x 48 square); the left half is its mirror image. */
const Pieces = (() => {
  const HALF = {
    pawn: [[24, 9], [28.5, 11], [31, 15.5], [28.5, 20], [32, 22], [28, 24], [29, 31], [34, 36], [34, 39], [37, 41], [37, 44]],
    rook: [[24, 8], [27, 8], [27, 12], [31, 12], [31, 8], [36, 8], [36, 16], [32, 19], [32.5, 32], [36, 36], [36, 39], [39, 41], [39, 44]],
    bishop: [[24, 3], [26.5, 5.5], [25.5, 8], [31.5, 15], [32.5, 20], [29, 25], [32.5, 27], [28.5, 29], [30, 34], [35, 38], [35, 40], [38, 42], [38, 44]],
    queen: [[24, 5], [26.5, 14], [32.5, 7], [32, 16], [39, 11], [34.5, 25], [31, 28], [32.5, 34], [36, 38], [36, 40], [39, 42], [39, 44]],
    king: [[24, 2], [25.7, 2], [25.7, 5], [28.7, 5], [28.7, 8.4], [25.7, 8.4], [25.7, 12], [34, 13], [37, 18], [33, 26], [31, 28], [32.5, 34], [36, 38], [36, 40], [39, 42], [39, 44]],
  };
  const KNIGHT = {
    outline: [[11, 44], [11, 41], [14, 39], [15, 34], [24, 25], [17, 27.5], [12, 31], [8.5, 27], [13, 17.5], [17, 12], [18, 5.5], [22, 10], [28, 11], [34.5, 18], [36.5, 28], [35, 39], [38, 41], [38, 44]],
    shade: [[22, 10], [28, 11], [34.5, 18], [36.5, 28], [35, 39], [38, 41], [38, 44], [25, 44], [26, 35], [31, 26], [28.5, 18]],
  };
  const path = points => 'M' + points.map(p => p.join(' ')).join('L') + 'Z';
  function svg(name, side = 'white') {
    let lit, shade, extra = '';
    if (name === 'knight') {
      lit = KNIGHT.outline; shade = KNIGHT.shade; extra = '<circle class="eye" cx="18.5" cy="17.5" r="1.7"/>';
    } else {
      const half = HALF[name] || HALF.pawn;
      const mirror = half.map(([x, y]) => [48 - x, y]).reverse();
      lit = [...half, ...mirror]; shade = [[24, half[0][1]], ...half, [24, 44]];
      if (name === 'bishop') extra = '<path class="slit" d="M20.5 18.5L26 13"/>';
    }
    return `<svg class="piece ${side}" viewBox="0 0 48 48" aria-hidden="true"><path class="lit" d="${path(lit)}"/><path class="shade" d="${path(shade)}"/>` +
      `<path class="edge" d="${path(lit)}"/>${extra}</svg>`;
  }
  return {svg};
})();
