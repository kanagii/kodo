// static/js/shared/motion.js
/* ---------- Kodo motion: smooth changes between trace steps ----------------
   Every trace step is a full snapshot, and the page redraws the structure
   from scratch on each step. This file makes that redraw look continuous,
   without the drawing code having to know about animation:

     const before = KodoMotion.capture(root);   // 1. measure the old drawing
     ...redraw root...                          // 2. draw the new step as usual
     KodoMotion.play(root, before);             // 3. animate old -> new

   Drawing code only tags elements with data-motion-key (the same key for the
   same item on every step: a node id, an array cell's identity) and,
   optionally, data-motion-value (its value, so a changed value can flash).
   play() then works out, per key:
     - in both steps, moved    -> slides from the old place (FLIP)
     - in both steps, changed  -> short flash on the element
     - only in the new step    -> fades and grows in
     - only in the old step    -> the old element fades out where it was
   Animations use the Web Animations API on translate/scale/opacity only, so
   the browser can run them off the main thread. A redraw while animations
   are still running starts from where things are on screen, so fast
   playback stays continuous instead of jumping.

   Turned off (everything is instant) when the visitor prefers reduced
   motion, when setEnabled(false) is called, or in browsers without
   element.animate().

   tween(fn) runs fn(t) every frame with t easing from 0 to 1 on the same
   curve and duration, for things that can't be done with CSS transforms
   (the tree drawing moves its SVG edge lines with it).
   ------------------------------------------------------------------------- */
(function () {
  "use strict";

  const EASING = "cubic-bezier(0.33, 1, 0.68, 1)";  // ease-out cubic
  const easeOutCubic = t => 1 - Math.pow(1 - t, 3);  // the same curve, for tween()
  const reduceQuery = window.matchMedia ? window.matchMedia("(prefers-reduced-motion: reduce)") : null;
  const canAnimate = typeof Element !== "undefined" && typeof Element.prototype.animate === "function";
  const hasIndividualTransforms = !!(window.CSS && CSS.supports && CSS.supports("translate", "1px 1px"));

  let enabled = true;
  let duration = 320;
  let frame = null;  // the running tween, so a new one can cancel it

  function isActive() {
    return enabled && canAnimate && hasIndividualTransforms && !(reduceQuery && reduceQuery.matches);
  }

  // translate/scale are separate CSS properties, so they don't fight with a
  // transform the page's own CSS puts on an element
  function anim(el, keyframes, extra) {
    return el.animate(keyframes, Object.assign({ duration: duration, easing: EASING }, extra || {}));
  }

  function capture(root) {
    if (!root || !isActive()) return null;
    const before = new Map();
    root.querySelectorAll("[data-motion-key]").forEach(el => {
      if (el.closest("[data-motion-ghost]")) return;
      before.set(el.dataset.motionKey, {
        el: el,
        rect: el.getBoundingClientRect(),
        value: el.dataset.motionValue,
      });
    });
    before.rootHeight = root.getBoundingClientRect().height;
    return before;
  }

  function enter(el) {
    anim(el, [
      { opacity: 0, scale: "0.6" },
      { opacity: 1, scale: "1" },
    ]);
  }

  function flash(el) {
    const color = getComputedStyle(el).getPropertyValue("--motion-flash").trim() || "rgba(95, 198, 184, 0.55)";
    anim(el, [
      { boxShadow: "0 0 0 4px " + color },
      { boxShadow: "0 0 0 0 transparent" },
    ], { duration: Math.max(duration * 1.6, 360), easing: "ease-out" });
  }

  // the removed element itself (no longer in the page) comes back for a
  // moment, pinned where it was, and fades out
  function leave(root, rootRect, old) {
    const ghost = old.el;
    ghost.getAnimations().forEach(a => a.cancel());
    ghost.removeAttribute("data-motion-key");
    ghost.setAttribute("data-motion-ghost", "");
    ghost.setAttribute("aria-hidden", "true");
    const s = ghost.style;
    s.position = "absolute";
    s.left = (old.rect.left - rootRect.left - root.clientLeft + root.scrollLeft) + "px";
    s.top = (old.rect.top - rootRect.top - root.clientTop + root.scrollTop) + "px";
    s.width = old.rect.width + "px";
    s.height = old.rect.height + "px";
    s.margin = "0";
    s.boxSizing = "border-box";
    s.pointerEvents = "none";
    s.zIndex = "1";
    root.appendChild(ghost);
    const a = anim(ghost, [
      { opacity: 1, scale: "1" },
      { opacity: 0, scale: "0.6" },
    ], { fill: "forwards" });
    a.onfinish = () => ghost.remove();
    a.oncancel = () => ghost.remove();
  }

  function play(root, before) {
    if (!root || !before || !isActive()) return;
    const rootRect = root.getBoundingClientRect();
    const seen = new Set();
    root.querySelectorAll("[data-motion-key]").forEach(el => {
      const key = el.dataset.motionKey;
      if (seen.has(key)) return;  // a key drawn twice moves only once
      seen.add(key);
      const old = before.get(key);
      if (!old) {
        enter(el);
        return;
      }
      const now = el.getBoundingClientRect();
      const dx = old.rect.left - now.left;
      const dy = old.rect.top - now.top;
      if (Math.abs(dx) > 0.5 || Math.abs(dy) > 0.5) {
        anim(el, [
          { translate: dx + "px " + dy + "px" },
          { translate: "0px 0px" },
        ]);
      }
      if (old.value !== undefined && el.dataset.motionValue !== undefined && old.value !== el.dataset.motionValue) {
        flash(el);
      }
    });
    before.forEach((old, key) => {
      if (!seen.has(key)) leave(root, rootRect, old);
    });
    // the panel grows/shrinks smoothly instead of pushing the page around
    const newHeight = rootRect.height;
    if (Math.abs(newHeight - before.rootHeight) > 1) {
      anim(root, [{ height: before.rootHeight + "px" }, { height: newHeight + "px" }]);
    }
  }

  function tween(fn) {
    if (frame) { cancelAnimationFrame(frame); frame = null; }
    if (!isActive()) { fn(1); return; }
    const start = performance.now();
    const step = now => {
      const t = Math.min(1, (now - start) / duration);
      fn(easeOutCubic(t));
      frame = t < 1 ? requestAnimationFrame(step) : null;
    };
    fn(0);
    frame = requestAnimationFrame(step);
  }

  window.KodoMotion = {
    capture: capture,
    play: play,
    tween: tween,
    isActive: isActive,
    setEnabled: on => { enabled = !!on; },
    setDuration: ms => { duration = Math.max(0, ms); },
    duration: () => duration,
  };
})();
