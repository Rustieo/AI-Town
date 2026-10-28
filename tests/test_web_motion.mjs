import test from "node:test";
import assert from "node:assert/strict";
import {
  officeHome,
  reconcileCharacters,
  advanceCharacters,
} from "../src/ai_town/web/motion.mjs";

const offices = [
  { x: 100, y: 108, w: 160, h: 131 },
  { x: 396, y: 90, w: 160, h: 149 },
  { x: 687, y: 108, w: 160, h: 131 },
];
const companies = ["custom-a", "custom-b", "custom-c"].map((id) => ({
  profile: { id, name: id },
  active: true,
}));
const activity = () => ({ label: "日常运营", tone: "muted" });
const position = (c) => ({ x: c.x, y: c.y });

// Exercise the same reconciliation and per-frame update used by live and replay views.
test("fast weekly updates preserve an unfinished local movement instead of respawning", () => {
  let characters = reconcileCharacters([], companies, offices, activity);
  for (let frame = 0; frame < 230; frame++)
    advanceCharacters(characters, 1 / 60);
  assert.notEqual(characters[0].x, characters[0].home.x);
  for (const action of ["整改", "学习", "发布", "日常运营"]) {
    const before = characters.map(position);
    characters = reconcileCharacters(characters, companies, offices, () => ({
      label: action,
      tone: "active",
    }));
    assert.deepEqual(characters.map(position), before);
    advanceCharacters(characters, 1 / 60);
    characters.forEach((c, i) =>
      assert.ok(
        Math.hypot(c.x - before[i].x, c.y - before[i].y) <= 12 / 60 + 1e-9,
      ),
    );
  }
});

test("all actions remain in their own office, even across many weeks", () => {
  let characters = reconcileCharacters([], companies, offices, activity);
  for (let frame = 0; frame < 7200; frame++) {
    if (frame % 54 === 0)
      characters = reconcileCharacters(characters, companies, offices, () => ({
        label: "实施整改",
        tone: "active",
      }));
    advanceCharacters(characters, 1 / 60);
    characters.forEach((c, i) => {
      const home = officeHome(offices[i], i);
      assert.ok(Math.abs(c.x - home.x) <= 12 + 1e-9);
      assert.equal(c.y, home.y);
      assert.ok(c.x > offices[i].x && c.x < offices[i].x + offices[i].w);
    });
  }
});

test("repeated same-week refreshes preserve idle timers and movement targets", () => {
  const characters = reconcileCharacters([], companies, offices, activity);
  advanceCharacters(characters, 2);
  const updated = reconcileCharacters(characters, companies, offices, activity);
  assert.deepEqual(updated, characters);
});

test("reduced motion and company exit freeze the current position without teleporting", () => {
  let characters = reconcileCharacters([], companies, offices, activity);
  for (let frame = 0; frame < 230; frame++)
    advanceCharacters(characters, 1 / 60);
  const before = characters.map(position);
  advanceCharacters(characters, 10, true);
  assert.deepEqual(characters.map(position), before);
  characters = reconcileCharacters(
    characters,
    companies.map((c) => ({ ...c, active: false })),
    offices,
    activity,
  );
  advanceCharacters(characters, 10);
  assert.deepEqual(characters.map(position), before);
  assert.ok(characters.every((c) => !c.moving));
});

test("only an explicit experiment change resets the scene", () => {
  const characters = reconcileCharacters([], companies, offices, activity);
  for (let frame = 0; frame < 230; frame++)
    advanceCharacters(characters, 1 / 60);
  const reset = reconcileCharacters(
    characters,
    companies,
    offices,
    activity,
    true,
  );
  reset.forEach((c, i) =>
    assert.deepEqual(position(c), officeHome(offices[i], i)),
  );
});

test("a forum week sends representatives to the plaza and they walk back after it", () => {
  const plaza = { x: 400, y: 600 };
  let characters = reconcileCharacters([], companies, offices, activity);
  const away = (id) => (id === "custom-b" ? null : plaza);
  characters = reconcileCharacters(characters, companies, offices, activity, false, away);
  assert.deepEqual(characters[0].home, plaza);
  assert.deepEqual(characters[0].target, plaza);
  assert.deepEqual(characters[1].home, officeHome(offices[1], 1));
  // Same-week refreshes keep the trip going instead of restarting it.
  advanceCharacters(characters, 1);
  const midway = position(characters[0]);
  characters = reconcileCharacters(characters, companies, offices, activity, false, away);
  assert.deepEqual(position(characters[0]), midway);
  for (let frame = 0; frame < 600; frame++) advanceCharacters(characters, 1 / 60);
  assert.ok(Math.hypot(characters[0].x - plaza.x, characters[0].y - plaza.y) <= 12 + 1e-9);
  // An exited company does not attend.
  const exited = companies.map((c, i) => (i === 2 ? { ...c, active: false } : c));
  const after = reconcileCharacters(characters, exited, offices, activity, false, away);
  assert.notDeepEqual(after[2].home, plaza);
  // The next week everyone heads home.
  characters = reconcileCharacters(characters, companies, offices, activity);
  for (let frame = 0; frame < 600; frame++) advanceCharacters(characters, 1 / 60);
  characters.forEach((c, i) => {
    const home = officeHome(offices[i], i);
    assert.ok(Math.abs(c.x - home.x) <= 12 + 1e-9);
    assert.ok(Math.abs(c.y - home.y) < 1e-6);
  });
});
