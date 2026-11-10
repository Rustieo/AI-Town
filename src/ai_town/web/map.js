import {
  companyActivity,
  exchangesFor,
  forumWeek,
  shocksAt,
} from "./model.mjs?v=forum-log-1";
import { reconcileCharacters, advanceCharacters } from "./motion.mjs?v=forum-log-1";
import { zoomAt, spriteFrame } from "./camera.mjs?v=forum-log-1";
const W = 960,
  H = 720;
// Presentation landmarks on the upstream forest map; no spatial business semantics.
const buildings = [
  { x: 100, y: 105, w: 125, h: 140, name: "企业营地 A", type: "company" },
  { x: 620, y: 105, w: 125, h: 140, name: "企业营地 B", type: "company" },
  { x: 140, y: 410, w: 140, h: 130, name: "企业营地 C", type: "company" },
  { x: 220, y: 320, w: 100, h: 65, name: "小镇监管局", type: "regulator" },
  { x: 760, y: 360, w: 130, h: 105, name: "居民市场", type: "market" },
  { x: 535, y: 315, w: 170, h: 145, name: "学习中心", type: "academy" },
  { x: 290, y: 430, w: 100, h: 95, name: "行业论坛广场", type: "forum" },
];
// Space between representatives standing at the plaza.
const PLAZA_SPACING = 46;
export class TownMap {
  constructor(canvas, onSelect, onStatus = () => {}) {
    this.canvas = canvas;
    this.ctx = canvas.getContext("2d");
    this.onSelect = onSelect;
    this.onStatus = onStatus;
    this.showLabels = true;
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
    this.loadAssets();
    this.observer = new ResizeObserver(() => this.resize());
    this.observer.observe(canvas);
    canvas.addEventListener(
      "wheel",
      (e) => {
        e.preventDefault();
        const rect = canvas.getBoundingClientRect();
        this.setZoom(this.zoom * (e.deltaY < 0 ? 1.13 : 0.88), {
          x: e.clientX - rect.left,
          y: e.clientY - rect.top,
        });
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
  setZoom(z, anchor = { x: this.width / 2, y: this.height / 2 }) {
    const next = zoomAt(this, z, anchor);
    this.zoom = next.zoom;
    this.pan = next.pan;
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
    // The banner of running industry shocks opens the bulletin board.
    const banner = this.shockBanner;
    if (
      banner &&
      x >= banner.x &&
      x <= banner.x + banner.w &&
      y >= banner.y &&
      y <= banner.y + banner.h
    ) {
      this.onSelect("bulletin");
      return;
    }
    const b = this.buildings.find(
      (b) =>
        x >= b.x - 6 &&
        x <= b.x + b.w + 6 &&
        y >= b.y - 40 &&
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
    // Three presentation camps can host any number of enterprises.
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
    // Running external shocks (§11.10): a banner for the industry, tags over the camps.
    this.shocks = shocksAt(world).active;
    // In a forum week each representative stands at the plaza (§7.11).
    this.forum = forumWeek(world, events);
    const plaza = this.buildings.find((b) => b.type === "forum");
    const attending = companies
      .map((c) => c.profile.id)
      .filter((id) => this.forum.attendees.has(id));
    const slot = (cid) => {
      const i = attending.indexOf(cid);
      if (i < 0) return null;
      return {
        x: plaza.x + plaza.w / 2 + (i - (attending.length - 1) / 2) * PLAZA_SPACING,
        y: plaza.y + plaza.h - 22,
      };
    };
    this.characters = reconcileCharacters(
      this.characters,
      companies,
      this.buildings,
      (cid) => companyActivity(world, events, cid),
      resetScene,
      slot,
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
    if (this.tilemap) {
      // Reuse the first tent's tile patch for the third enterprise camp.
      // This visual adaptation adds no object or obligation to the simulation.
      ctx.drawImage(this.background, 135, 105, 45, 60, 187, 430, 45, 60);
    }
  }
  async loadAssets() {
    const base = "/static/assets/ai-town/";
    const loadImage = (name) =>
      new Promise((resolve, reject) => {
        const img = new Image();
        img.onload = () => resolve(img);
        img.onerror = () => reject(new Error(`无法加载 ${name}`));
        img.src = base + name;
      });
    try {
      const [tiles, people, response] = await Promise.all([
        loadImage("gentle-obj.png"),
        loadImage("32x32folk.png"),
        fetch(base + "town.json"),
      ]);
      if (!response.ok) throw new Error("地图数据加载失败");
      this.tilemap = await response.json();
      this.tiles = tiles;
      this.people = people;
      this.drawBackground();
      this.onStatus("");
      // Ambient effects are optional: a failed effect must not hide the town.
      this.animationSheets = {};
      const results = await Promise.allSettled(
        Object.entries(this.tilemap.sheets).map(async ([name, sheet]) => {
          const image = await loadImage(sheet.image);
          this.animationSheets[name] = { ...sheet, image };
        }),
      );
      if (results.some((result) => result.status === "rejected")) {
        this.onStatus("部分环境动画未能加载，地图仍可使用。刷新页面可重试。");
      }
    } catch (error) {
      this.assetError = error.message;
      this.onStatus("地图素材加载失败，请刷新重试。企业栏和观察窗口仍可使用。");
    }
  }
  art(ctx) {
    if (!this.tilemap) return;
    const { tileSize, columns, layers } = this.tilemap;
    const size = W / layers[0].length;
    ctx.imageSmoothingEnabled = false;
    // Same column-major, layered tile renderer as upstream PixiStaticMap.
    for (const layer of layers) {
      for (let x = 0; x < layer.length; x++) {
        for (let y = 0; y < layer[x].length; y++) {
          const tile = layer[x][y];
          if (tile < 0) continue;
          ctx.drawImage(
            this.tiles,
            (tile % columns) * tileSize,
            Math.floor(tile / columns) * tileSize,
            tileSize,
            tileSize,
            x * size,
            y * size,
            size,
            size,
          );
        }
      }
    }
  }
  drawAmbient(ctx) {
    const scale = W / (this.tilemap.layers[0].length * this.tilemap.tileSize);
    for (const sprite of this.tilemap.animations) {
      const sheet = this.animationSheets?.[sprite.sheet];
      if (!sheet) continue;
      const frame =
        sheet.frames[
          this.reduced.matches
            ? 0
            : Math.floor(this.time * 6) % sheet.frames.length
        ];
      ctx.drawImage(
        sheet.image,
        frame.x,
        frame.y,
        frame.w,
        frame.h,
        sprite.x * scale,
        sprite.y * scale,
        sprite.w * scale,
        sprite.h * scale,
      );
    }
  }
  draw() {
    if (!this.width) return;
    const ctx = this.ctx,
      t = this.transform();
    ctx.setTransform(this.dpr, 0, 0, this.dpr, 0, 0);
    ctx.fillStyle = "#202d26";
    ctx.fillRect(0, 0, this.width, this.height);
    ctx.translate(t.x, t.y);
    ctx.scale(t.scale, t.scale);
    ctx.imageSmoothingEnabled = false;
    ctx.drawImage(this.background, 0, 0);
    if (!this.tilemap) {
      this.label(ctx, W / 2, H / 2, this.assetError || "正在载入小镇…");
      return;
    }
    this.drawAmbient(ctx);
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
      // In a forum week the plaza's banner replaces its name.
      if (this.showLabels && !(b.type === "forum" && this.forum?.held))
        this.label(
          ctx,
          b.x + b.w / 2,
          b.y - 24,
          b.name,
          selected ? "#f6d69c" : "#e9ddc5",
          selected ? "#47333eee" : "#292332dd",
        );
      if (b.type === "company") {
        const residents = this.characters.filter(
          (c) => c.index % 3 === this.buildings.indexOf(b),
        );
        const character =
          residents.find((c) => c.id === this.selected) ?? residents[0];
        if (character && this.showLabels) {
          const color =
            character.activity.tone === "warning"
              ? "#ffbf8c"
              : character.activity.tone === "active"
                ? "#b5d89a"
                : "#d8c8b7";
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
      [1, 268, 340],
      [0, 840, 450],
      [2, 560, 390],
      [1, 140, 610],
    ])
      this.person(ctx, { x, y, index: i, active: true, moving: false }, false);
    for (const c of [...this.characters].sort((a, b) => a.y - b.y))
      this.person(ctx, c, c.id === this.selected);
    this.drawExchanges(ctx);
    this.drawForum(ctx);
    this.drawShocks(ctx);
  }
  // Running industry shocks stack under the top edge; a company's own shocks sit above
  // its camp's name. Presentation only: rumors look like real shocks here as well.
  drawShocks(ctx) {
    this.shockBanner = null;
    if (!this.showLabels || !this.shocks?.length) return;
    const tag = (s) => `${s.tone === "positive" ? "☀" : "⚠"} ${s.title}`;
    const colors = (s) =>
      s.tone === "positive" ? ["#c3dfac", "#33402eee"] : ["#f6d38a", "#4d3f2cee"];
    const industry = this.shocks.filter((s) => s.target === "industry");
    const shown = industry.slice(0, 3);
    shown.forEach((s, i) => {
      const text =
        i === shown.length - 1 && industry.length > shown.length
          ? `${tag(s)} 等 ${industry.length} 项`
          : tag(s);
      this.label(ctx, W / 2, 34 + i * 26, text, ...colors(s));
    });
    if (shown.length)
      this.shockBanner = { x: W / 2 - 120, y: 10, w: 240, h: 26 * shown.length + 8 };
    const camps = this.buildings.filter((b) => b.type === "company");
    const companies = Object.keys(this.world.companies);
    const byCamp = new Map();
    for (const s of this.shocks) {
      if (s.target === "industry") continue;
      const camp = camps[companies.indexOf(s.target) % 3];
      if (!camp) continue;
      byCamp.set(camp, [...(byCamp.get(camp) ?? []), s]);
    }
    for (const [camp, list] of byCamp)
      list.slice(0, 2).forEach((s, i) =>
        this.label(ctx, camp.x + camp.w / 2, camp.y - 50 - i * 24, tag(s), ...colors(s)),
      );
  }
  // Speech bubbles of the representatives who reached the plaza, and side-talk links;
  // stacked above the plaza: banner, side talks, then one bubble per representative.
  drawForum(ctx) {
    const held = this.forum?.held;
    if (!held || !this.showLabels) return;
    const plaza = this.buildings.find((b) => b.type === "forum");
    const x0 = plaza.x + plaza.w / 2,
      base = plaza.y + plaza.h - 62,
      row = 22;
    const present = (cid) => {
      const c = this.characters.find((x) => x.id === cid);
      return c && Math.hypot(c.x - c.home.x, c.y - c.home.y) < 30 ? c : null;
    };
    const speeches = held.data.speeches.filter(
      (s, i, all) => all.findIndex((t) => t.by === s.by) === i,
    );
    let y = base;
    for (const speech of speeches) {
      const c = present(speech.by.split(":")[0]);
      if (!c) continue;
      const text =
        speech.statement.length > 9
          ? speech.statement.slice(0, 8) + "…"
          : speech.statement;
      ctx.save();
      ctx.strokeStyle = "#fff4d688";
      ctx.lineWidth = 1;
      ctx.beginPath();
      ctx.moveTo(c.x, c.y - 30);
      ctx.lineTo(c.x, y + 6);
      ctx.stroke();
      ctx.restore();
      this.label(ctx, c.x, y, `“${text}”`, "#fff4d6", "#3a3048ee");
      y -= row;
    }
    for (const talk of this.forum.talks) {
      const people = talk.data.participants
        .map((p) => present(p.split(":")[0]))
        .filter(Boolean);
      if (people.length < 2) continue;
      ctx.save();
      ctx.strokeStyle = "#d9a0c8";
      ctx.lineWidth = 2;
      ctx.setLineDash([3, 4]);
      ctx.beginPath();
      people.forEach((c, i) =>
        i ? ctx.lineTo(c.x, c.y - 10) : ctx.moveTo(c.x, c.y - 10),
      );
      ctx.stroke();
      ctx.restore();
      this.label(ctx, x0, y, `场外交谈 · ${talk.data.topic}`, "#f3c6e4");
      y -= row;
    }
    this.label(ctx, x0, y, `第 ${held.week} 周行业论坛`, "#f6d69c", "#47333eee");
  }
  label(ctx, x, y, text, color = "#f1ddbb", bg = "#292332ee") {
    // Keep labels readable when the whole map is fitted to a narrow viewport.
    const size = Math.min(24, Math.max(11, 10 / (this.fit * this.zoom || 1)));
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
    const x = Math.round(c.x),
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
    if (this.people) {
      const frame = spriteFrame(
        c.index,
        c.direction,
        this.time,
        c.moving && !this.reduced.matches,
      );
      ctx.drawImage(
        this.people,
        frame.x,
        frame.y,
        32,
        32,
        x - 16,
        y - 30,
        32,
        32,
      );
    }
    if (c.id && this.showLabels) {
      this.label(ctx, x, y + 15, c.name, "#f0dab9", "#292332ee");
    }
    ctx.restore();
  }
  destroy() {
    cancelAnimationFrame(this.frame);
    this.observer.disconnect();
  }
}
