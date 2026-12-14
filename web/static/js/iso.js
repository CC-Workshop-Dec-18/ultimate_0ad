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

  g.ZOOM_MIN = 0.5;
  g.ZOOM_MAX = 14;

  g.defaultCam = function defaultCam(mapSize, zoom) {
    const half = (Number(mapSize) || 0) / 2;
    return { zoom: zoom == null ? 1 : zoom, focus_x: half, focus_z: half };
  };

  g.clampCam = function clampCam(cam, mapSize, zmin, zmax) {
    zmin = zmin == null ? g.ZOOM_MIN : zmin;
    zmax = zmax == null ? g.ZOOM_MAX : zmax;
    const size = Number(mapSize) || 0;
    const pad = size * 0.25;
    const zoom = Math.min(zmax, Math.max(zmin, cam.zoom));
    const half = size / 2;
    if (zoom <= zmin + 1e-6) return { zoom: zoom, focus_x: half, focus_z: half };
    const fx = Math.min(size + pad, Math.max(-pad, cam.focus_x));
    const fz = Math.min(size + pad, Math.max(-pad, cam.focus_z));
    return { zoom: zoom, focus_x: fx, focus_z: fz };
  };

  g.camFit = function camFit(base, cam, width, height) {
    const scale = base.scale * cam.zoom;
    const ix = (cam.focus_x - cam.focus_z) * ISO_X;
    const iy = -(cam.focus_x + cam.focus_z) * ISO_Y;
    return {
      scale: scale,
      origin_x: width / 2 - ix * scale,
      origin_y: height / 2 - iy * scale,
      map_size: base.map_size,
    };
  };

  g.zoomAt = function zoomAt(base, cam, width, height, sx, sy, factor) {
    const old = g.camFit(base, cam, width, height);
    const wzp = g.worldXZ(old, sx, sy);
    const zoom = Math.min(g.ZOOM_MAX, Math.max(g.ZOOM_MIN, cam.zoom * factor));
    const mid = g.camFit(base, { zoom: zoom, focus_x: cam.focus_x, focus_z: cam.focus_z }, width, height);
    const s2 = g.screenXY(mid, wzp[0], wzp[1]);
    const panned = {
      scale: mid.scale,
      origin_x: mid.origin_x + (sx - s2[0]),
      origin_y: mid.origin_y + (sy - s2[1]),
      map_size: mid.map_size,
    };
    const focus = g.worldXZ(panned, width / 2, height / 2);
    return g.clampCam({ zoom: zoom, focus_x: focus[0], focus_z: focus[1] }, base.map_size);
  };

  g.panCam = function panCam(base, cam, width, height, dx, dy) {
    const fit = g.camFit(base, cam, width, height);
    const panned = {
      scale: fit.scale,
      origin_x: fit.origin_x + dx,
      origin_y: fit.origin_y + dy,
      map_size: fit.map_size,
    };
    const focus = g.worldXZ(panned, width / 2, height / 2);
    return g.clampCam({ zoom: cam.zoom, focus_x: focus[0], focus_z: focus[1] }, base.map_size);
  };

  g.buttonZoomPoint = function buttonZoomPoint(width, height, cursor, units) {
    if (cursor && cursor.length >= 2) {
      const sx = cursor[0], sy = cursor[1];
      if (sx >= 0 && sx <= width && sy >= 0 && sy <= height) return [sx, sy];
    }
    const pts = (units || []).map((p) => [p[0], p[1]]);
    const vis = pts.filter((p) => p[0] >= -4 && p[0] <= width + 4 && p[1] >= -4 && p[1] <= height + 4);
    if (vis.length) {
      return [vis.reduce((s, p) => s + p[0], 0) / vis.length, vis.reduce((s, p) => s + p[1], 0) / vis.length];
    }
    if (pts.length) {
      const cx = width / 2, cy = height / 2;
      let best = pts[0], bestD = Infinity;
      for (const p of pts) {
        const d = (p[0] - cx) * (p[0] - cx) + (p[1] - cy) * (p[1] - cy);
        if (d < bestD) { bestD = d; best = p; }
      }
      return best;
    }
    return [width / 2, height / 2];
  };

  g.clampLabel = function clampLabel(sx, sy, textW, font, width, height, pad) {
    pad = pad == null ? 8 : pad;
    const half = Math.max(1, textW / 2);
    let x = Math.min(width - pad - half, Math.max(pad + half, sx));
    if (width < pad * 2 + textW) x = width / 2;
    const y = Math.min(height - pad, Math.max(pad + font, sy));
    return [x, y];
  };

  g.zoomToward = function zoomToward(base, cam, width, height, sx, sy, targetZoom, t) {
    t = Math.min(1, Math.max(0, t));
    const z0 = cam.zoom;
    const z1 = z0 + (targetZoom - z0) * t;
    if (!z0) return g.clampCam(cam, base.map_size);
    return g.zoomAt(base, cam, width, height, sx, sy, z1 / z0);
  };
})(window);
