/* 2.5D sprites. Foot of each sprite sits on screenXY(engine x, z). Tint by team color. */
(function (g) {
  const cache = new Map();

  function parseHex(c) {
    const s = (c || "#888888").replace("#", "");
    const n = parseInt(s.length === 3 ? s[0]+s[0]+s[1]+s[1]+s[2]+s[2] : s, 16);
    return [(n >> 16) & 255, (n >> 8) & 255, n & 255];
  }
  function rgb(r, g0, b, a) {
    if (a == null) return "rgb(" + (r|0) + "," + (g0|0) + "," + (b|0) + ")";
    return "rgba(" + (r|0) + "," + (g0|0) + "," + (b|0) + "," + a + ")";
  }
  function mix(c, t, k) {
    return [
      c[0] + (t[0] - c[0]) * k,
      c[1] + (t[1] - c[1]) * k,
      c[2] + (t[2] - c[2]) * k,
    ];
  }
  function shade(c, k) {
    return [Math.min(255, c[0] * k), Math.min(255, c[1] * k), Math.min(255, c[2] * k)];
  }

  function shadow(cx, x, y, rx, ry) {
    cx.fillStyle = "rgba(0,0,0,0.28)";
    cx.beginPath();
    cx.ellipse(x, y, rx, ry, 0, 0, 7);
    cx.fill();
  }

  function isoBox(cx, x, y, w, d, h, color) {
    const left = shade(color, 0.55);
    const right = shade(color, 0.72);
    const top = mix(shade(color, 1.15), [255, 255, 255], 0.12);
    const hw = w / 2, hd = d / 2;
    const n = { x: x, y: y - hd - h };
    const e = { x: x + hw, y: y - h };
    const s = { x: x, y: y + hd - h };
    const west = { x: x - hw, y: y - h };
    const nf = { x: x, y: y - hd };
    const ef = { x: x + hw, y: y };
    const sf = { x: x, y: y + hd };
    const wf = { x: x - hw, y: y };
    cx.fillStyle = rgb(...right);
    cx.beginPath();
    cx.moveTo(s.x, s.y); cx.lineTo(e.x, e.y); cx.lineTo(ef.x, ef.y); cx.lineTo(sf.x, sf.y);
    cx.closePath(); cx.fill();
    cx.fillStyle = rgb(...left);
    cx.beginPath();
    cx.moveTo(s.x, s.y); cx.lineTo(west.x, west.y); cx.lineTo(wf.x, wf.y); cx.lineTo(sf.x, sf.y);
    cx.closePath(); cx.fill();
    cx.fillStyle = rgb(...top);
    cx.beginPath();
    cx.moveTo(n.x, n.y); cx.lineTo(e.x, e.y); cx.lineTo(s.x, s.y); cx.lineTo(west.x, west.y);
    cx.closePath(); cx.fill();
    cx.strokeStyle = "rgba(0,0,0,0.35)";
    cx.lineWidth = 0.8;
    cx.beginPath();
    cx.moveTo(n.x, n.y); cx.lineTo(e.x, e.y); cx.lineTo(s.x, s.y); cx.lineTo(west.x, west.y); cx.closePath();
    cx.stroke();
  }

  function drawTree(cx, x, y, h) {
    shadow(cx, x, y, h * 0.22, h * 0.1);
    cx.fillStyle = "#5A3A22";
    cx.fillRect(x - h * 0.05, y - h * 0.38, h * 0.1, h * 0.38);
    const canopy = [
      [x, y - h * 0.55, h * 0.28, h * 0.2, "#2F6A32"],
      [x - h * 0.08, y - h * 0.72, h * 0.22, h * 0.16, "#3D8A3E"],
      [x + h * 0.06, y - h * 0.68, h * 0.18, h * 0.14, "#4C9A4A"],
    ];
    for (const [px, py, rx, ry, col] of canopy) {
      cx.fillStyle = col;
      cx.beginPath();
      cx.ellipse(px, py, rx, ry, 0, 0, 7);
      cx.fill();
    }
  }

  function drawRock(cx, x, y, h, tone) {
    shadow(cx, x, y, h * 0.28, h * 0.12);
    const c = tone || [150, 146, 136];
    isoBox(cx, x, y - h * 0.08, h * 0.55, h * 0.4, h * 0.28, c);
  }

  function drawFood(cx, x, y, h) {
    shadow(cx, x, y, h * 0.22, h * 0.1);
    cx.fillStyle = "#245A22";
    cx.beginPath();
    cx.ellipse(x, y - h * 0.16, h * 0.26, h * 0.16, 0, 0, 7);
    cx.fill();
    cx.fillStyle = "#3D8A3E";
    cx.beginPath();
    cx.ellipse(x - h * 0.06, y - h * 0.22, h * 0.16, h * 0.12, -0.3, 0, 7);
    cx.fill();
    cx.fillStyle = "#C0392B";
    for (const [dx, dy] of [[-0.1, -0.14], [0.08, -0.2], [0.02, -0.08], [-0.04, -0.24], [0.12, -0.12]]) {
      cx.beginPath();
      cx.arc(x + h * dx, y + h * dy, h * 0.045, 0, 7);
      cx.fill();
    }
  }

  function drawMetal(cx, x, y, h) {
    shadow(cx, x, y, h * 0.18, h * 0.08);
    isoBox(cx, x, y, h * 0.28, h * 0.22, h * 0.34, [201, 162, 39]);
    cx.fillStyle = "#F4E19A";
    cx.beginPath();
    cx.moveTo(x, y - h * 0.55);
    cx.lineTo(x + h * 0.08, y - h * 0.28);
    cx.lineTo(x - h * 0.08, y - h * 0.28);
    cx.closePath();
    cx.fill();
  }

  function drawCivic(cx, x, y, h, color) {
    shadow(cx, x, y, h * 0.42, h * 0.18);
    isoBox(cx, x, y, h * 0.85, h * 0.7, h * 0.42, color);
    isoBox(cx, x, y - h * 0.18, h * 0.38, h * 0.32, h * 0.28, shade(color, 0.9));
    cx.fillStyle = "#F2E6C8";
    cx.beginPath();
    cx.moveTo(x - h * 0.08, y - h * 0.05);
    cx.lineTo(x + h * 0.08, y - h * 0.05);
    cx.lineTo(x + h * 0.08, y + h * 0.12);
    cx.lineTo(x - h * 0.08, y + h * 0.12);
    cx.closePath();
    cx.fill();
    cx.fillStyle = rgb(...mix(color, [255, 255, 255], 0.4));
    cx.fillRect(x - 1.5, y - h * 0.72, 3, h * 0.18);
  }

  function drawBuilding(cx, x, y, h, color, kind) {
    shadow(cx, x, y, h * 0.32, h * 0.14);
    const roof = kind === "barracks" ? shade(color, 0.45) : kind === "farmstead" ? [120, 90, 40] : shade(color, 0.8);
    isoBox(cx, x, y, h * 0.62, h * 0.5, h * 0.32, color);
    cx.fillStyle = rgb(...roof);
    const hw = h * 0.34, hd = h * 0.22, hh = h * 0.32;
    cx.beginPath();
    cx.moveTo(x, y - hd - hh - h * 0.08);
    cx.lineTo(x + hw, y - hh);
    cx.lineTo(x, y + hd - hh);
    cx.lineTo(x - hw, y - hh);
    cx.closePath();
    cx.fill();
  }

  function strokeFill(cx, fill, strokeW) {
    cx.fill();
    cx.strokeStyle = "rgba(20,16,12,0.85)";
    cx.lineWidth = strokeW;
    cx.stroke();
  }

  function drawPerson(cx, x, y, h, color, kind) {
    shadow(cx, x, y, h * 0.2, h * 0.09);
    const tunic = color;
    const skin = [236, 198, 158];
    const strokeW = Math.max(1.2, h * 0.035);
    cx.lineJoin = "round";
    cx.lineCap = "round";
    if (kind === "cavalry") {
      cx.fillStyle = "#3A2818";
      cx.beginPath();
      cx.ellipse(x - h * 0.02, y - h * 0.16, h * 0.26, h * 0.13, -0.35, 0, 7);
      strokeFill(cx, true, strokeW);
      cx.fillStyle = "#5A3A22";
      cx.beginPath();
      cx.ellipse(x + h * 0.16, y - h * 0.22, h * 0.1, h * 0.08, -0.5, 0, 7);
      cx.fill();
      cx.fillStyle = rgb(...shade(tunic, 0.85));
      cx.beginPath();
      cx.ellipse(x, y - h * 0.42, h * 0.11, h * 0.16, 0, 0, 7);
      strokeFill(cx, true, strokeW);
    } else {
      const leg = shade(tunic, 0.55);
      cx.fillStyle = rgb(...leg);
      cx.fillRect(x - h * 0.07, y - h * 0.24, h * 0.055, h * 0.22);
      cx.fillRect(x + h * 0.015, y - h * 0.24, h * 0.055, h * 0.22);
      const bodyH = kind === "civilian" ? h * 0.28 : h * 0.32;
      const bx = x - h * 0.11, by = y - h * 0.28 - bodyH * 0.35, bw = h * 0.22;
      cx.fillStyle = rgb(...tunic);
      cx.beginPath();
      cx.rect(bx, by, bw, bodyH);
      strokeFill(cx, true, strokeW);
    }
    const hy = y - h * (kind === "cavalry" ? 0.58 : 0.54);
    cx.fillStyle = rgb(...skin);
    cx.beginPath();
    cx.arc(x, hy, h * 0.09, 0, 7);
    strokeFill(cx, true, strokeW);
    if (kind === "infantry") {
      cx.strokeStyle = "#D8D2C4";
      cx.lineWidth = Math.max(1.6, h * 0.045);
      cx.beginPath();
      cx.moveTo(x + h * 0.12, hy - h * 0.02);
      cx.lineTo(x + h * 0.12, y - h * 0.04);
      cx.stroke();
      cx.fillStyle = rgb(...shade(tunic, 0.45));
      cx.beginPath();
      cx.arc(x - h * 0.14, y - h * 0.34, h * 0.09, 0, 7);
      strokeFill(cx, true, strokeW);
    } else if (kind === "civilian") {
      cx.fillStyle = "#C45C26";
      cx.beginPath();
      cx.ellipse(x + h * 0.14, y - h * 0.2, h * 0.08, h * 0.06, 0.2, 0, 7);
      strokeFill(cx, true, strokeW);
    } else if (kind === "cavalry") {
      cx.strokeStyle = "#C9C4B8";
      cx.lineWidth = Math.max(1.4, h * 0.04);
      cx.beginPath();
      cx.moveTo(x + h * 0.1, hy);
      cx.lineTo(x + h * 0.22, y - h * 0.12);
      cx.stroke();
    }
  }

  const SRC_H = 128;

  function paint(role, color, h) {
    const cv = document.createElement("canvas");
    const dpr = 3;
    const w = Math.ceil(h * 1.35);
    const ht = Math.ceil(h * 1.2);
    cv.width = w * dpr;
    cv.height = ht * dpr;
    const cx = cv.getContext("2d");
    cx.scale(dpr, dpr);
    cx.imageSmoothingEnabled = true;
    const x = w / 2, y = ht - 2;
    const rgbC = parseHex(color);
    if (role === "tree") drawTree(cx, x, y, h);
    else if (role === "rock" || role === "stone") drawRock(cx, x, y, h, role === "stone" ? [168, 164, 154] : [130, 126, 118]);
    else if (role === "food") drawFood(cx, x, y, h);
    else if (role === "metal") drawMetal(cx, x, y, h);
    else if (role === "civic") drawCivic(cx, x, y, h, rgbC);
    else if (role === "building") drawBuilding(cx, x, y, h, rgbC, "house");
    else if (role === "barracks") drawBuilding(cx, x, y, h, rgbC, "barracks");
    else if (role === "farmstead") drawBuilding(cx, x, y, h, rgbC, "farmstead");
    else if (role === "cavalry") drawPerson(cx, x, y, h, rgbC, "cavalry");
    else if (role === "civilian") drawPerson(cx, x, y, h, rgbC, "civilian");
    else if (role === "siege") {
      shadow(cx, x, y, h * 0.22, h * 0.1);
      isoBox(cx, x, y, h * 0.5, h * 0.32, h * 0.22, rgbC);
    } else drawPerson(cx, x, y, h, rgbC, "infantry");
    return cv;
  }

  g.spriteCanvas = function spriteCanvas(role, color) {
    const key = role + "|" + (color || "");
    let cv = cache.get(key);
    if (!cv) {
      cv = paint(role, color || "#888", SRC_H);
      cache.set(key, cv);
    }
    return cv;
  };

  g.drawSprite = function drawSprite(ctx, role, color, sx, sy, h, fogged) {
    const cv = g.spriteCanvas(role, color);
    const destH = Math.max(6, h * 1.2);
    const destW = destH * (cv.width / cv.height);
    ctx.imageSmoothingEnabled = true;
    if (ctx.imageSmoothingQuality) ctx.imageSmoothingQuality = "high";
    ctx.globalAlpha = fogged ? 0.4 : 1;
    ctx.drawImage(cv, sx - destW / 2, sy - destH + 2, destW, destH);
    ctx.globalAlpha = 1;
  };
})(window);
