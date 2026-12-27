/* MHMD — التشغيل. */
"use strict";
(async () => {
  try { S.settings = await api("/api/settings"); } catch (e) { S.settings = {}; }
  applySettings();
  S.fit = S.settings.fit || "width";
  const f = await run(() => post("/api/ws/fonts")); S.fonts = (f && f.fonts) || ["Arial"];
  if (!S.fonts.includes(S.style.font)) S.style.font = S.fonts.includes("Sakkal Majalla") ? "Sakkal Majalla" : S.fonts[0];
  await run(async () => {
    const s0 = await api("/api/ws"); S.docId = s0.doc; lastUndoN = s0.undo_n || 0;
    setWs(s0, true); if (s0.objects) restoreObjects(s0.objects);
    if (hasDoc()) loadOutline();
  });
  loadRecent();
  await refresh();
  render(); loop();
  if (S.app.inbox) inbox();
})();
