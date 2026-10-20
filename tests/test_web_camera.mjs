import test from "node:test";
import assert from "node:assert/strict";
import { zoomAt, spriteFrame } from "../src/ai_town/web/camera.mjs";

const worldPoint = (camera, point) => ({
  x: (point.x - camera.width / 2 - camera.pan.x) / camera.zoom,
  y: (point.y - camera.height / 2 - camera.pan.y) / camera.zoom,
});
test("wheel zoom keeps the world point under the cursor, including at zoom limits", () => {
  const camera = { width: 800, height: 600, zoom: 1.2, pan: { x: -32, y: 19 } };
  const anchor = { x: 540, y: 210 };
  for (const requested of [0.01, 0.9, 1.8, 100]) {
    const next = { ...camera, ...zoomAt(camera, requested, anchor) };
    const before = worldPoint(camera, anchor),
      after = worldPoint(next, anchor);
    assert.ok(Math.abs(before.x - after.x) < 1e-9);
    assert.ok(Math.abs(before.y - after.y) < 1e-9);
    assert.ok(next.zoom >= 0.8 && next.zoom <= 3);
  }
});
test("button zoom remains centered and can return to the original camera", () => {
  const camera = { width: 800, height: 600, zoom: 1, pan: { x: 20, y: -10 } };
  const center = { x: 400, y: 300 };
  const zoomed = { ...camera, ...zoomAt(camera, 2, center) };
  assert.deepEqual(zoomAt(zoomed, 1, center), { zoom: 1, pan: camera.pan });
});
test("all eight upstream characters have four directional three-frame animations", () => {
  const frames = new Set();
  for (let character = 0; character < 8; character++) {
    for (const direction of ["down", "left", "right", "up"]) {
      for (let frame = 0; frame < 3; frame++) {
        const rect = spriteFrame(character, direction, frame / 8, true);
        assert.ok(rect.x >= 0 && rect.x + 32 <= 384);
        assert.ok(rect.y >= 0 && rect.y + 32 <= 256);
        frames.add(`${rect.x}:${rect.y}`);
      }
    }
  }
  assert.equal(frames.size, 96);
  assert.deepEqual(
    spriteFrame(8, "down", 0, false),
    spriteFrame(0, "down", 0, false),
  );
  assert.deepEqual(
    spriteFrame(3, "up", 9, false),
    spriteFrame(3, "up", 0, false),
  );
});
