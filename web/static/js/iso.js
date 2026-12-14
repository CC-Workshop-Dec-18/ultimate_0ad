/* Engine (x,z) → screen. Same math as web/iso.py. Fit never uses unit positions. */
(function (g) {
  const ISO_X = 1.0;
  const ISO_Y = 0.5;

  g.fittedIso = function fittedIso(mapSize, width, height, pad, headroom) {
    pad = pad == null ? (width < 520 ? 14 : 28) : pad;
    headroom = headroom == null ? (height < 420 ? 18 : 36) : headroom;
    const size = Number(mapSize) || 0;
    if (size <= 0 || width <= 0 || height <= 0) {
      return { scale: 1, origin_x: width / 2, origin_y: height / 2, map_size: size };
    }
    const worldW = 2 * size;
    const worldH = size;
    const innerW = Math.max(1, width - 2 * pad);
    const innerH = Math.max(1, height - 2 * pad - headroom);
    const scale = Math.min(innerW / worldW, innerH / worldH);
    return { scale, origin_x: width / 2, origin_y: height - pad, map_size: size };
  };

  g.screenXY = function screenXY(fit, x, z) {
    const ix = (x - z) * ISO_X;
    const iy = -(x + z) * ISO_Y;
    return [fit.origin_x + ix * fit.scale, fit.origin_y + iy * fit.scale];
  };

  g.worldXZ = function worldXZ(fit, sx, sy) {
    const u = (sx - fit.origin_x) / fit.scale;
    const v = -2 * (sy - fit.origin_y) / fit.scale;
    return [(u + v) / 2, (v - u) / 2];
  };

  g.drawOrderKey = function drawOrderKey(x, z) {
    return -(x + z);
  };

  g.visionEllipse = function visionEllipse(fit, radius) {
    const rx = fit.scale * radius * Math.SQRT2;
    const ry = ISO_Y * fit.scale * radius * Math.SQRT2;
    return [rx, ry];
  };
})(window);
