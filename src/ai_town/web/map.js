import { palette, companyActivity, exchangesFor } from "./model.mjs";
import { reconcileCharacters, advanceCharacters } from "./motion.mjs";
const W = 960,
  H = 660;
const buildings = [
  {
    x: 100,
    y: 108,
    w: 160,
    h: 131,
    color: "#c38b60",
    roof: "#b47752",
    name: "成长科技",
    type: "company",
  },
  {
    x: 396,
    y: 90,
    w: 160,
    h: 149,
    color: "#8c9a78",
    roof: "#798b69",
    name: "守正科技",
    type: "company",
  },
  {
    x: 687,
    y: 108,
    w: 160,
    h: 131,
    color: "#a399b4",
    roof: "#8c819e",
    name: "新芽实验室",
    type: "company",
  },
  {
    x: 105,
    y: 397,
    w: 172,
    h: 125,
    color: "#9b96ac",
    roof: "#84849a",
    name: "小镇监管局",
    type: "regulator",
  },
  {
    x: 391,
    y: 407,
    w: 177,
    h: 115,
    color: "#c7a774",
    roof: "#b99362",
    name: "居民市场",
    type: "market",
  },
  {
    x: 695,
    y: 397,
    w: 165,
    h: 125,
    color: "#8b9e8a",
    roof: "#739079",
    name: "学习中心",
    type: "academy",
  },
];
export class TownMap {
  constructor(canvas, onSelect) {
    this.canvas = canvas;
    this.ctx = canvas.getContext("2d");
    this.onSelect = onSelect;
    this.zoom = 1;
    this.pan = { x: 0, y: 0 };
    this.world = null;
    this.events = [];
    this.selected = null;
    this.characters = [];
    this.time = 0;
    this.last = 0;
    this.reduced = matchMedia("(prefers-reduced-motion: reduce)");
    this.flows = [];
    this.flowKeys = new Set();
    this.background = document.createElement("canvas");
    this.background.width = W;
    this.background.height = H;
    this.buildings = buildings.map((b) => ({ ...b }));
    this.drawBackground();
    this.observer = new ResizeObserver(() => this.resize());
    this.observer.observe(canvas);
    canvas.addEventListener(
      "wheel",
      (e) => {
        e.preventDefault();
        this.setZoom(this.zoom * (e.deltaY < 0 ? 1.13 : 0.88));
      },
      { passive: false },
    );
    canvas.addEventListener("pointerdown", (e) => {
      this.drag = {
        x: e.clientX,
        y: e.clientY,
        pan: { ...this.pan },
        moved: false,
      };
      canvas.setPointerCapture(e.pointerId);
    });
    canvas.addEventListener("pointermove", (e) => {
      if (!this.drag) return;
      const dx = e.clientX - this.drag.x,
        dy = e.clientY - this.drag.y;
      if (Math.hypot(dx, dy) > 5) this.drag.moved = true;
      this.pan = { x: this.drag.pan.x + dx, y: this.drag.pan.y + dy };
      this.clampPan();
    });
    canvas.addEventListener("pointerup", (e) => {
      if (this.drag && !this.drag.moved) this.pick(e);
      this.drag = null;
    });
    canvas.addEventListener("pointercancel", () => (this.drag = null));
    canvas.addEventListener("keydown", (e) => {
      if (
        [
          "ArrowUp",
          "ArrowDown",
          "ArrowLeft",
          "ArrowRight",
          "+",
          "-",
          "0",
        ].includes(e.key)
      ) {
        e.preventDefault();
        if (e.key === "+") this.setZoom(this.zoom * 1.2);
        else if (e.key === "-") this.setZoom(this.zoom / 1.2);
        else if (e.key === "0") this.reset();
        else {
          this.pan.x +=
            e.key === "ArrowLeft" ? 30 : e.key === "ArrowRight" ? -30 : 0;
          this.pan.y +=
            e.key === "ArrowUp" ? 30 : e.key === "ArrowDown" ? -30 : 0;
          this.clampPan();
        }
      }
    });
    this.loop = (t) => {
      const dt = Math.min((t - this.last) / 1000, 0.05);
      this.last = t;
      if (!document.hidden) {
        this.time = t / 1000;
        this.update(dt);
        this.draw();
      }
      this.frame = requestAnimationFrame(this.loop);
    };
    this.frame = requestAnimationFrame(this.loop);
  }
  resize() {
    const rect = this.canvas.getBoundingClientRect();
    this.width = rect.width;
    this.height = rect.height;
    const dpr = Math.min(devicePixelRatio || 1, 2);
    this.canvas.width = Math.round(rect.width * dpr);
    this.canvas.height = Math.round(rect.height * dpr);
    this.dpr = dpr;
    this.fit = Math.min(this.width / W, this.height / H);
    this.clampPan();
  }
  setZoom(z) {
    this.zoom = Math.max(0.8, Math.min(3, z));
    this.clampPan();
  }
  reset() {
    this.zoom = 1;
    this.pan = { x: 0, y: 0 };
  }
  clampPan() {
    const sx = W * (this.fit || 1) * this.zoom,
      sy = H * (this.fit || 1) * this.zoom;
    const mx = Math.max(0, (sx - this.width) / 2 + 60),
      my = Math.max(0, (sy - this.height) / 2 + 40);
    this.pan.x = Math.max(-mx, Math.min(mx, this.pan.x));
    this.pan.y = Math.max(-my, Math.min(my, this.pan.y));
  }
  transform() {
    const scale = this.fit * this.zoom;
    return {
      scale,
      x: (this.width - W * scale) / 2 + this.pan.x,
      y: (this.height - H * scale) / 2 + this.pan.y,
    };
  }
  pick(e) {
    const rect = this.canvas.getBoundingClientRect(),
      t = this.transform();
    const x = (e.clientX - rect.left - t.x) / t.scale,
      y = (e.clientY - rect.top - t.y) / t.scale;
    const character = this.characters.find(
      (c) => Math.hypot(c.x - x, c.y - 10 - y) < 23,
    );
    if (character) {
      this.onSelect(character.id);
      return;
    }
    const b = this.buildings.find(
      (b) =>
        x >= b.x - 6 &&
        x <= b.x + b.w + 6 &&
        y >= b.y - 12 &&
        y <= b.y + b.h + 32,
    );
    if (b && b.id) this.onSelect(b.id);
  }
  setState(world, events, selected, resetScene = false) {
    const changedWeek = this.world?.week !== world.week;
    this.world = world;
    this.events = events;
    this.selected = selected;
    const companies = Object.values(world.companies);
    // Three architectural districts can host any number of enterprises.
    this.buildings.slice(0, 3).forEach((b, i) => {
      const group = companies.filter((_, n) => n % 3 === i);
      b.name =
        group.length === 1
          ? group[0].profile.name
          : group.length > 1
            ? `${group[0].profile.name} +${group.length - 1}`
            : "待入驻企业";
      b.id = group[0]?.profile.id;
    });
    this.buildings.slice(3).forEach((b) => (b.id = b.type));
    this.characters = reconcileCharacters(
      this.characters,
      companies,
      this.buildings,
      (cid) => companyActivity(world, events, cid),
      resetScene,
    );
    if (changedWeek || resetScene) {
      this.flows = [];
      this.flowKeys.clear();
    }
    // A same-week SSE refresh updates data without restarting previous effects.
    for (const exchange of exchangesFor(world, events)) {
      if (this.flowKeys.has(exchange.key)) continue;
      this.flowKeys.add(exchange.key);
      this.flows.push({
        ...exchange,
        age: 0,
        delay: (this.flows.length % 3) * 0.06,
      });
    }
    this.drawBackground();
  }
  update(dt) {
    advanceCharacters(this.characters, dt, this.reduced.matches);
    for (const flow of this.flows) flow.age += dt;
    this.flows = this.flows.filter((flow) => flow.age < 0.8 + flow.delay);
  }
  drawExchanges(ctx) {
    if (this.reduced.matches) return;
    for (const flow of this.flows) {
      // Keep the selected entity's messages readable instead of covering the town.
      if (this.world.companies[this.selected] && flow.cid !== this.selected)
        continue;
      if (
        !this.world.companies[this.selected] &&
        ![flow.from, flow.to].includes(this.selected)
      )
        continue;
      const elapsed = flow.age - flow.delay;
      if (elapsed < 0) continue;
      const character = this.characters.find((c) => c.id === flow.cid);
      if (!character) continue;
      const office = this.buildings[character.index % 3];
      const point = (type) => {
        const building =
          type === "company"
            ? office
            : this.buildings.find((b) => b.type === type);
        return {
          x: building.x + building.w / 2,
          y: building.y + building.h + 5,
        };
      };
      const from = point(flow.from),
        to = point(flow.to);
      const progress = Math.min(1, elapsed / 0.58);
      const bend = (character.index - 1) * 25;
      const x =
        from.x +
        (to.x - from.x) * progress +
        Math.sin(Math.PI * progress) * bend;
      const y = from.y + (to.y - from.y) * progress;
      ctx.save();
      ctx.globalAlpha = Math.min(1, elapsed / 0.08, (0.8 - elapsed) / 0.18);
      ctx.strokeStyle = flow.color;
      ctx.lineWidth = 2;
      ctx.setLineDash([4, 6]);
      ctx.beginPath();
      ctx.moveTo(from.x, from.y);
      ctx.quadraticCurveTo(
        (from.x + to.x) / 2 + bend * 2,
        (from.y + to.y) / 2,
        to.x,
        to.y,
      );
      ctx.stroke();
      ctx.setLineDash([]);
      ctx.fillStyle = flow.color;
      ctx.fillRect(Math.round(x) - 6, Math.round(y) - 5, 12, 10);
      ctx.fillStyle = "#fffbea";
      ctx.fillRect(Math.round(x) - 4, Math.round(y) - 3, 8, 6);
      ctx.fillStyle = flow.color;
      ctx.fillRect(Math.round(x) - 3, Math.round(y) - 1, 6, 1);
      this.label(
        ctx,
        x,
        y - 18,
        flow.label + (flow.count > 1 ? ` ×${flow.count}` : ""),
        flow.color,
      );
      ctx.restore();
    }
  }
  drawBackground() {
    const ctx = this.background.getContext("2d");
    ctx.clearRect(0, 0, W, H);
    this.art(ctx);
  }
  art(ctx) {
    const r = (x, y, w, h, c) => {
      ctx.fillStyle = c;
      ctx.fillRect(Math.round(x), Math.round(y), w, h);
    };
    r(0, 0, W, H, "#bacc98");
    // Seeded grass pixels keep the map stable across snapshots.
    let seed = 81;
    const random = () => {
      seed = (seed * 16807) % 2147483647;
      return seed / 2147483647;
    };
    for (let i = 0; i < 2600; i++) {
      const x = Math.floor((random() * W) / 3) * 3,
        y = Math.floor((random() * H) / 3) * 3;
      r(x, y, 2, 2, random() > 0.5 ? "#afc38d" : "#c3d39f");
      if (i % 7 === 0) r(x + 3, y - 2, 2, 3, "#a9bf85");
    }
    // Garden boundaries and pale brick paths.
    const path = (x, y, w, h) => {
      r(x - 4, y - 4, w + 8, h + 8, "#a8b784");
      r(x - 2, y - 2, w + 4, h + 4, "#d2c8a0");
      r(x, y, w, h, "#e2d8b4");
      for (let j = y + 5; j < y + h; j += 10)
        for (let i = x + ((j - y) % 20 ? 5 : 0); i < x + w - 5; i += 18) {
          r(i, j, 13, 1, "#d3c8a5");
          r(i + 12, j - 7, 1, 7, "#d7cead");
        }
    };
    path(35, 274, 885, 34);
    path(34, 535, 886, 34);
    path(603, 57, 34, 552);
    path(35, 42, 883, 22);
    for (const b of this.buildings) {
      path(
        b.x + b.w / 2 - 12,
        b.y + b.h,
        24,
        b.y < 300 ? 274 - (b.y + b.h) : 535 - (b.y + b.h),
      );
    }
    path(355, 308, 245, 56);
    // Central civic garden with a raised fountain, benches and flower beds.
    r(365, 321, 227, 64, "#9fb983");
    r(373, 324, 212, 58, "#adc48e");
    r(462, 324, 40, 5, "#d0d1b6");
    r(453, 332, 59, 33, "#899888");
    r(458, 327, 49, 40, "#94a192");
    r(460, 331, 45, 29, "#d6ddd0");
    r(465, 336, 35, 19, "#7ca6a1");
    r(468, 339, 29, 13, "#9bc0b2");
    r(478, 316, 8, 30, "#cbd0be");
    r(474, 314, 16, 6, "#e9e8d4");
    r(478, 312, 8, 3, "#82958c");
    r(474, 346, 17, 4, "#b6d1c0");
    const bench = (x, y) => {
      r(x + 2, y + 10, 3, 8, "#77785a");
      r(x + 30, y + 10, 3, 8, "#77785a");
      r(x, y, 36, 4, "#9f7954");
      r(x, y + 6, 36, 4, "#b59062");
      r(x, y + 12, 36, 4, "#a88759");
    };
    bench(388, 340);
    bench(541, 340);
    bench(74, 330);
    bench(798, 336);
    const flowers = (x, y, w) => {
      r(x - 2, y + 2, w + 4, 18, "#9baf75");
      r(x, y, w, 18, "#b5c88b");
      for (let i = 3; i < w; i += 9) {
        r(x + i, y + 7, 2, 8, "#799657");
        r(x + i - 2, y + 3, 6, 5, i % 2 ? "#ecd59d" : "#dfb6a2");
        r(x + i, y + 4, 2, 2, "#c5a765");
      }
    };
    flowers(382, 371, 54);
    flowers(534, 371, 47);
    flowers(115, 69, 78);
    flowers(728, 68, 66);
    flowers(320, 470, 37);
    const fence = (x, y, w) => {
      r(x, y + 5, w, 3, "#e2ddbf");
      r(x, y + 13, w, 3, "#e2ddbf");
      for (let i = x; i < x + w; i += 12) {
        r(i, y, 4, 22, "#f2e9c9");
        r(i + 3, y + 2, 2, 20, "#c3bb99");
      }
    };
    fence(92, 585, 185);
    fence(377, 585, 190);
    fence(689, 585, 190);
    // Shallow pond with stepped shore, reeds and stepping stones.
    r(682, 328, 104, 50, "#a0b783");
    r(673, 339, 122, 28, "#a0b783");
    r(686, 331, 96, 44, "#d3cdac");
    r(677, 343, 114, 20, "#d3cdac");
    r(689, 335, 89, 34, "#7fa59b");
    r(682, 345, 102, 16, "#7fa59b");
    r(695, 338, 72, 25, "#90b5a6");
    r(704, 344, 19, 2, "#bfd2b7");
    r(739, 357, 28, 2, "#bad1b7");
    r(685, 351, 15, 2, "#bad1b7");
    r(760, 341, 8, 6, "#a8bf8b");
    r(761, 340, 2, 2, "#dfb3a4");
    r(732, 365, 5, 4, "#b3c69c");
    for (let i = 0; i < 4; i++) {
      r(679 + i * 5, 366 - i * 2, 2, 12, "#7c9465");
      r(678 + i * 5, 364 - i * 2, 3, 4, "#aa9765");
    }
    const tree = (x, y, size = 1) => {
      ctx.save();
      ctx.translate(x, y);
      ctx.scale(size, size);
      r(-13, 9, 32, 7, "#9db080");
      r(-3, -5, 7, 22, "#897554");
      r(2, 1, 3, 15, "#736748");
      r(-17, -20, 35, 17, "#668655");
      r(-22, -34, 43, 20, "#6d905b");
      r(-16, -47, 32, 19, "#799d62");
      r(-9, -54, 19, 11, "#87a96a");
      r(-17, -29, 10, 10, "#7ea163");
      r(-9, -46, 13, 4, "#97b77a");
      r(10, -29, 10, 14, "#60824f");
      r(-10, -14, 23, 9, "#6a8b56");
      ctx.restore();
    };
    for (let x = 22; x < 960; x += 39) {
      tree(x, 24 + (x % 3) * 6, 0.85);
      tree(x, 652, 0.85);
    }
    for (let y = 91; y < 632; y += 62) {
      tree(21, y, 0.9);
      tree(942, y, 0.9);
    }
    [
      [67, 139],
      [288, 126],
      [302, 211],
      [77, 222],
      [346, 150],
      [585, 128],
      [665, 161],
      [886, 196],
      [77, 465],
      [304, 420],
      [362, 430],
      [582, 450],
      [667, 452],
      [892, 433],
      [322, 348],
      [869, 368],
    ].forEach(([x, y]) => tree(x, y, 0.8));
    // Street lamps, mailboxes, paving and quiet park details.
    for (const [x, y] of [
      [64, 268],
      [325, 267],
      [662, 267],
      [887, 268],
      [326, 530],
      [662, 530],
    ]) {
      r(x, y - 25, 3, 26, "#6b7961");
      r(x - 3, y - 31, 9, 9, "#68775e");
      r(x - 1, y - 29, 5, 5, "#f3e1a5");
      r(x - 3, y, 9, 3, "#8e9c75");
    }
    for (const b of this.buildings) this.building(ctx, b);
    // Destination signs use small, restrained world lettering.
    ctx.textAlign = "center";
    ctx.font = "9px monospace";
    ctx.fillStyle = "#7d8a67";
    ctx.fillText("C O M M O N S", 480, 397);
    ctx.fillText("RESEARCH AVENUE", 471, 294);
  }
  building(ctx, b) {
    const r = (x, y, w, h, c) => {
      ctx.fillStyle = c;
      ctx.fillRect(Math.round(b.x + x), Math.round(b.y + y), w, h);
    };
    const w = b.w,
      h = b.h;
    r(6, 10, w + 4, h + 2, "#91a779");
    r(-3, 0, w + 6, h, "#7b7961");
    r(0, 0, w, h, "#e7dfbe");
    r(0, h - 8, w, 8, "#b6ad8d");
    // Cutaway buildings expose tiled rooms and workspaces, as in a top-down RPG.
    r(6, 45, w - 12, h - 54, "#e0d3aa");
    for (let y = 46; y < h - 10; y += 12) {
      r(6, y, w - 12, 1, "#cbbf99");
      for (let x = 8; x < w - 9; x += 17) r(x, y, 1, 11, "#d0c49f");
    }
    r(0, 39, w, 8, "#bcae8c");
    r(0, 0, w, 40, b.roof);
    r(-5, 3, w + 10, 5, "#626b52");
    r(-3, 5, w + 6, 32, b.roof);
    r(1, 7, w - 2, 3, b.color);
    for (let y = 15; y < 35; y += 8) {
      r(-1, y, w + 2, 2, "#615c4e35");
      for (let x = y % 16 ? 0 : 8; x < w; x += 18)
        r(x, y - 6, 2, 6, "#eee7cb22");
    }
    r(-5, 35, w + 10, 5, b.color);
    r(-5, 40, w + 10, 3, "#5c5c4b");
    r(5, 47, 5, h - 61, "#c0b394");
    r(w - 10, 47, 5, h - 61, "#c0b394");
    r(0, h - 11, w / 2 - 12, 5, "#e9dfbf");
    r(w / 2 + 12, h - 11, w / 2 - 12, 5, "#e9dfbf");
    r(w / 2 - 12, h - 12, 24, 15, "#a99b7f");
    r(w / 2 - 10, h - 10, 20, 4, "#cec4a5");
    r(w / 2 - 10, h - 4, 20, 4, "#ddd5b5");
    const desk = (x, y) => {
      r(x + 3, y + 13, 25, 5, "#a4926c");
      r(x, y, 32, 16, "#987b57");
      r(x + 1, y + 1, 30, 11, "#c4a378");
      r(x + 8, y - 8, 17, 12, "#4e655d");
      r(x + 10, y - 6, 13, 8, "#9bb6a3");
      r(x + 15, y + 4, 3, 3, "#617469");
      r(x + 9, y + 8, 15, 3, "#e1d7b7");
      r(x + 11, y + 21, 13, 11, b.color);
      r(x + 13, y + 31, 9, 3, "#786e55");
    };
    const shelf = (x, y) => {
      r(x, y, 31, 21, "#927f60");
      r(x + 2, y + 2, 27, 7, "#b49b74");
      r(x + 2, y + 12, 27, 7, "#b49b74");
      for (let i = 0; i < 6; i++) {
        const colors = ["#7e9b88", "#b78569", "#d2c194", "#9a8fa3"];
        r(x + 3 + i * 4, y + 2, 3, 7, colors[i % 4]);
        r(x + 3 + i * 4, y + 12, 3, 7, colors[(i + 1) % 4]);
      }
    };
    const plant = (x, y) => {
      r(x, y + 8, 9, 7, "#b59770");
      r(x - 2, y + 1, 12, 9, "#719065");
      r(x + 1, y - 3, 6, 8, "#91ab72");
    };
    if (b.type === "company") {
      desk(22, 64);
      desk(w - 57, 64);
      shelf(17, h - 35);
      plant(w - 27, h - 33);
      r(w / 2 - 13, 53, 26, 6, "#ccbea1");
      r(w / 2 - 11, 51, 22, 3, "#e9e3ce");
    }
    if (b.type === "regulator") {
      r(w / 2 - 29, 67, 58, 22, "#9a8467");
      r(w / 2 - 27, 65, 54, 19, "#c2aa83");
      for (let i = 0; i < 3; i++) {
        r(w / 2 - 20 + i * 18, 68, 13, 10, "#eee8d1");
        r(w / 2 - 18 + i * 18, 72, 8, 1, "#a4af98");
      }
      shelf(12, 55);
      shelf(w - 43, 55);
      r(w / 2 - 12, 94, 24, 9, "#9591a0");
      plant(18, 99);
      plant(w - 28, 99);
    }
    if (b.type === "market") {
      r(13, 62, w - 26, 16, "#a58b64");
      r(13, 60, w - 26, 5, "#d1b786");
      for (let i = 0; i < 9; i++) {
        r(
          20 + i * 15,
          52,
          11,
          10,
          i % 3 === 0 ? "#9db477" : i % 3 === 1 ? "#cea16f" : "#b9bb7c",
        );
        r(21 + i * 15, 51, 8, 3, "#e1c696");
      }
      r(22, 88, 37, 16, "#d1b980");
      r(25, 86, 31, 5, "#e4d19e");
      r(w - 59, 88, 37, 16, "#d1b980");
      r(w - 56, 86, 31, 5, "#e4d19e");
      for (let i = 0; i < 12; i++)
        r(i * (w / 12), 37, w / 12, 9, i % 2 ? "#f0e4bb" : "#a6ab7c");
    }
    if (b.type === "academy") {
      shelf(14, 53);
      shelf(w - 46, 53);
      r(w / 2 - 19, 53, 38, 20, "#667c67");
      r(w / 2 - 16, 55, 32, 2, "#a6baa0");
      r(w / 2 - 12, 61, 19, 1, "#d6ddc5");
      for (let i = 0; i < 3; i++) {
        r(20 + i * 45, 89, 29, 12, "#b59c74");
        r(21 + i * 45, 88, 27, 9, "#d9c49b");
        r(27 + i * 45, 89, 14, 6, "#eee8d4");
        r(28 + i * 45, 103, 13, 7, "#8d9e80");
      }
    }
    // Roof fixtures and a mounted building plaque.
    r(w - 26, -11, 17, 24, "#a7997d");
    r(w - 29, -13, 23, 5, "#d5c6a2");
    r(w - 24, -7, 3, 14, "#bfb08e");
    r(10, 13, 31, 15, "#d7dcc4");
    r(12, 15, 27, 11, "#8aa6a0");
    r(24, 15, 2, 11, "#c3cdb6");
    r(12, 20, 27, 2, "#b5c6b2");
  }
  draw() {
    if (!this.width) return;
    const ctx = this.ctx,
      t = this.transform();
    ctx.setTransform(this.dpr, 0, 0, this.dpr, 0, 0);
    ctx.fillStyle = "#bacc98";
    ctx.fillRect(0, 0, this.width, this.height);
    ctx.translate(t.x, t.y);
    ctx.scale(t.scale, t.scale);
    ctx.imageSmoothingEnabled = false;
    ctx.drawImage(this.background, 0, 0);
    for (const b of this.buildings) {
      const selected =
        b.id === this.selected ||
        this.characters.some(
          (c) =>
            c.id === this.selected && c.index % 3 === this.buildings.indexOf(b),
        );
      if (selected) {
        ctx.strokeStyle = "#f8f7dc";
        ctx.lineWidth = 3;
        ctx.setLineDash([5, 3]);
        ctx.strokeRect(b.x - 9, b.y - 17, b.w + 18, b.h + 25);
        ctx.setLineDash([]);
      }
      this.label(
        ctx,
        b.x + b.w / 2,
        b.y - 24,
        b.name,
        selected ? "#385643" : "#576549",
        selected ? "#f8f8e7" : "#f4f3df",
      );
      if (b.type === "company") {
        const residents = this.characters.filter(
          (c) => c.index % 3 === this.buildings.indexOf(b),
        );
        const character =
          residents.find((c) => c.id === this.selected) ?? residents[0];
        if (character) {
          const color =
            character.activity.tone === "warning"
              ? "#a77448"
              : character.activity.tone === "active"
                ? "#52764b"
                : "#7c866f";
          this.label(
            ctx,
            b.x + b.w / 2,
            b.y + b.h + 26,
            character.activity.label,
            color,
          );
        }
      }
    }
    // Community figures are ambient decoration, not additional decision-making agents.
    for (const [i, x, y] of [
      [1, 324, 301],
      [0, 666, 553],
      [2, 565, 342],
      [1, 84, 563],
    ])
      this.person(ctx, { x, y, index: i, active: true, moving: false }, false);
    for (const c of [...this.characters].sort((a, b) => a.y - b.y))
      this.person(ctx, c, c.id === this.selected);
    this.drawExchanges(ctx);
  }
  label(ctx, x, y, text, color = "#596548", bg = "#ffffed") {
    // Keep labels readable when the whole map is fitted to a narrow viewport.
    const size = Math.min(25, Math.max(12, 10 / (this.fit * this.zoom || 1)));
    ctx.font = `${size}px "PingFang SC",sans-serif`;
    ctx.textAlign = "center";
    const label =
      String(text).length > 18 ? String(text).slice(0, 17) + "…" : String(text);
    const w = ctx.measureText(label).width + 16;
    ctx.fillStyle = "#66734a30";
    ctx.fillRect(Math.round(x - w / 2) + 2, y - size + 2, w, size + 8);
    ctx.fillStyle = bg;
    ctx.fillRect(Math.round(x - w / 2), y - size, w, size + 8);
    ctx.fillStyle = color;
    ctx.fillText(label, x, y + 2);
  }
  person(ctx, c, selected) {
    const p = palette(c.index),
      walk = c.moving ? Math.sin(this.time * 13) : 0,
      x = Math.round(c.x),
      y = Math.round(c.y);
    const r = (a, b, w, h, color) => {
      ctx.fillStyle = color;
      ctx.fillRect(x + a, y + b, w, h);
    };
    ctx.save();
    if (!c.active) ctx.globalAlpha = 0.5;
    r(-8, -1, 17, 4, "#667c5555");
    if (selected) {
      ctx.strokeStyle = "#f7f8dc";
      ctx.lineWidth = 2;
      ctx.strokeRect(x - 11, y - 29, 24, 34);
      r(-3, -35, 7, 4, "#f7f8dc");
    }
    r(-5, -8, 4, 8 + (walk > 0 ? 1 : -1), p.dark);
    r(2, -8, 4, 8 + (walk < 0 ? 1 : -1), p.dark);
    r(-6, -1 + (walk > 0 ? 1 : 0), 5, 3, "#4e5344");
    r(2, -1 + (walk < 0 ? 1 : 0), 5, 3, "#4e5344");
    r(-6, -17, 13, 11, p.shirt);
    r(-9, -15 + (walk > 0 ? 1 : 0), 3, 8, "#d7ad80");
    r(7, -15 + (walk < 0 ? 1 : 0), 3, 8, "#d7ad80");
    r(-7, -16, 3, 4, p.shirt);
    r(7, -16, 3, 4, p.shirt);
    r(-2, -18, 5, 3, "#e9c497");
    r(-7, -27, 14, 9, p.hair);
    r(-5, -25, 11, 10, "#e9c497");
    r(-6, -27, 13, 4, p.hair);
    r(-7, -24, 3, 6, p.hair);
    if (c.direction === "up") {
      r(-5, -23, 12, 4, p.hair);
    } else {
      r(-2, -22, 2, 2, "#4c4e40");
      r(4, -22, 2, 2, "#4c4e40");
      r(1, -18, 3, 1, "#be946f");
    }
    if (c.id) {
      this.label(ctx, x, y + 15, c.name, "#536448", "#faf9e8");
    }
    ctx.restore();
  }
  destroy() {
    cancelAnimationFrame(this.frame);
    this.observer.disconnect();
  }
}
