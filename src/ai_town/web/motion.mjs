// Presentation-only local movement. Never depends on simulation week or action.
const OFFICE_OFFSETS = [-12, 12, 0, 8, -8];

export function officeHome(building, index) {
  const slot = Math.floor(index / 3);
  return {
    x: building.x + building.w / 2 + ((slot % 3) - 1) * 22,
    y: building.y + building.h - 23 - (Math.floor(slot / 3) % 2) * 20,
  };
}

export function reconcileCharacters(
  previous,
  companies,
  buildings,
  activity,
  resetScene = false,
) {
  const prior = new Map(previous.map((character) => [character.id, character]));
  return companies.map((company, index) => {
    const id = company.profile.id;
    const home = officeHome(buildings[index % 3], index);
    const old = resetScene ? undefined : prior.get(id);
    return {
      ...old,
      id,
      index,
      home,
      x: old?.x ?? home.x,
      y: old?.y ?? home.y,
      target: old?.target ?? { ...home },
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
    const dx = character.target.x - character.x;
    if (Math.abs(dx) > 0.1) {
      const move = Math.sign(dx) * Math.min(Math.abs(dx), dt * 12);
      character.x += move;
      character.direction = move > 0 ? "right" : "left";
      character.moving = true;
      continue;
    }
    character.moving = false;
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
