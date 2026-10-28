// Presentation-only local movement. Office life never depends on the simulation week or
// action; the one protocol-driven trip is a representative walking to the forum plaza in a
// forum week (§7.11), and back to the office afterwards.
const OFFICE_OFFSETS = [-12, 12, 0, 8, -8];
// Walking pace around the office, and the faster pace of a trip between places.
const STROLL = 12,
  TRAVEL = 90;

export function officeHome(building, index) {
  const slot = Math.floor(index / 3);
  return {
    x: building.x + building.w / 2 + ((slot % 3) - 1) * 22,
    y: building.y + building.h - 23 - (Math.floor(slot / 3) % 2) * 20,
  };
}

// `away(id)` is where a company's character spends this week instead of its office
// (the forum plaza), or null.
export function reconcileCharacters(
  previous,
  companies,
  buildings,
  activity,
  resetScene = false,
  away = () => null,
) {
  const prior = new Map(previous.map((character) => [character.id, character]));
  return companies.map((company, index) => {
    const id = company.profile.id;
    const office = officeHome(buildings[index % 3], index);
    const home = (company.active && away(id)) || office;
    const old = resetScene ? undefined : prior.get(id);
    const moved = old && (old.home.x !== home.x || old.home.y !== home.y);
    return {
      ...old,
      id,
      index,
      home,
      x: old?.x ?? home.x,
      y: old?.y ?? home.y,
      target: moved ? { ...home } : (old?.target ?? { ...home }),
      traveling: moved || (old?.traveling ?? false),
      idleFor: old?.idleFor ?? 3 + (index % 3),
      phase: old?.phase ?? index % OFFICE_OFFSETS.length,
      moving: company.active && (old?.moving ?? false),
      active: company.active,
      name: company.profile.name,
      activity: activity(id),
    };
  });
}

export function advanceCharacters(characters, dt, reducedMotion = false) {
  for (const character of characters) {
    if (!character.active || reducedMotion) {
      character.moving = false;
      continue; // In particular, reduced motion must never snap to a destination.
    }
    const dx = character.target.x - character.x,
      dy = character.target.y - character.y,
      distance = Math.hypot(dx, dy);
    if (distance > 0.1) {
      const step = Math.min(distance, dt * (character.traveling ? TRAVEL : STROLL));
      character.x += (dx / distance) * step;
      character.y += (dy / distance) * step;
      character.direction =
        Math.abs(dx) >= Math.abs(dy)
          ? dx > 0
            ? "right"
            : "left"
          : dy > 0
            ? "down"
            : "up";
      character.moving = true;
      continue;
    }
    character.moving = false;
    character.traveling = false;
    character.direction = "down";
    character.idleFor -= dt;
    if (character.idleFor <= 0) {
      character.phase = (character.phase + 1) % OFFICE_OFFSETS.length;
      character.target = {
        x: character.home.x + OFFICE_OFFSETS[character.phase],
        y: character.home.y,
      };
      character.idleFor = 4 + (character.index % 3);
    }
  }
}
