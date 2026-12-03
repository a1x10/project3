(function() {
  "use strict";
  const CONFIG = Object.freeze({
    BOT: "stella_ai_beta_bot",
    SUPPORT: ""
  });
  const tgLink = v => {
    const s = String(v || "").trim();
    if (!s) return "";
    if (/^https:\/\//i.test(s)) return s;
    return "https://t.me/" + s.replace(/^@/, "").replace(/^t\.me\//i, "");
  };
  const FIELD_PROPS = new Set([ "value", "checked", "disabled", "hidden", "tabIndex", "id", "className", "title" ]);
  function h(tag, props, ...kids) {
    const el = document.createElement(tag);
    apply(el, props);
    append(el, kids);
    return el;
  }
  function svg(tag, props, ...kids) {
    const el = document.createElementNS("http://www.w3.org/2000/svg", tag);
    apply(el, props);
    append(el, kids);
    return el;
  }
  function apply(el, props) {
    for (const [k, v] of Object.entries(props || {})) {
      if (v === null || v === undefined || v === false) continue;
      if (k === "class") el.setAttribute("class", v); else if (k === "text") el.textContent = String(v); else if (k === "style" && typeof v === "object") Object.assign(el.style, v); else if (k === "dataset" && typeof v === "object") Object.assign(el.dataset, v); else if (k.startsWith("on") && typeof v === "function") el.addEventListener(k.slice(2), v); else if (FIELD_PROPS.has(k) && !(el instanceof SVGElement)) el[k] = v; else if (k !== "style") el.setAttribute(k, v === true ? "" : String(v));
    }
  }
  function append(el, kids) {
    for (const kid of kids.flat(Infinity)) {
      if (kid === null || kid === undefined || kid === false) continue;
      el.append(kid instanceof Node ? kid : String(kid));
    }
  }
  const reducedMotion = () => window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  window.Stella = Object.freeze({
    CONFIG: CONFIG,
    botUrl: tgLink(CONFIG.BOT),
    supportUrl: tgLink(CONFIG.SUPPORT) || tgLink(CONFIG.BOT),
    h: h,
    svg: svg,
    reducedMotion: reducedMotion
  });
  document.addEventListener("DOMContentLoaded", (() => {
    for (const a of document.querySelectorAll("a[data-link]")) {
      const url = a.dataset.link === "support" ? window.Stella.supportUrl : window.Stella.botUrl;
      if (url) a.href = url;
    }
  }));
})();
