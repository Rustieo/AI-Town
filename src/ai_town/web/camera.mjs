// Viewport-only math. Zooming never changes the simulation or the selected week.
export function zoomAt(camera, requestedZoom, anchor) {
  const zoom = Math.max(0.8, Math.min(3, requestedZoom));
  const ratio = zoom / camera.zoom;
  return {
    zoom,
    pan: {
      x:
        anchor.x -
        camera.width / 2 -
        (anchor.x - camera.width / 2 - camera.pan.x) * ratio,
      y:
        anchor.y -
        camera.height / 2 -
        (anchor.y - camera.height / 2 - camera.pan.y) * ratio,
    },
  };
}
export function spriteFrame(index, direction, time, moving) {
  const character = ((index % 8) + 8) % 8;
  const frame = moving ? Math.floor(time * 8) % 3 : 0;
  const row = { down: 0, left: 1, right: 2, up: 3 }[direction] ?? 0;
  return {
    x: (character % 4) * 96 + frame * 32,
    y: Math.floor(character / 4) * 128 + row * 32,
  };
}
