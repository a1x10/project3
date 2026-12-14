(() => {
  "use strict";
  const API = "api";
  const $ = (id) => document.getElementById(id);
  let token = sessionStorage.getItem("prank_token") || "";
  let device = "";
  try { device = localStorage.getItem("prank_device") || ""; if (!device) { device = crypto.randomUUID(); localStorage.setItem("prank_device", device); } } catch (_) { device = "no-storage"; }
  const STATES = { ready: "готова", need_qr: "нужно войти по QR", starting: "запускается", in_call: "звонит", not_running: "не запущена", error: "ошибка", off: "выключена" };

  async function api(method, path, body) {
    const headers = { "Content-Type": "application/json" };
    if (token) headers.Authorization = "Bearer " + token;
    const r = await fetch(API + path, { method, headers, body: body ? JSON.stringify(body) : undefined, cache: "no-store" });
    let data = {};
    try { data = await r.json(); } catch (_) { data = {}; }
    if (r.status === 401 && path !== "/login") { logout(); }
    if (!r.ok) throw new Error((data && data.detail) || ("ошибка " + r.status));
    return data;
  }
  function msg(el, text, kind) { el.textContent = text; el.className = "msg" + (kind ? " " + kind : ""); }
  function el(tag, attrs, ...kids) {
    const e = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs || {})) { if (k === "text") e.textContent = v; else e.setAttribute(k, v); }
    kids.forEach((k) => k && e.appendChild(k));
    return e;
  }
  function show(app) { $("login").hidden = app; $("app").hidden = !app; }
  function logout() { token = ""; sessionStorage.removeItem("prank_token"); show(false); }

  async function loadLines() {
    if (!token) return;
    let r;
    try { r = await api("GET", "/lines"); } catch (_) { return; }
    const box = $("lines"); box.replaceChildren();
    const sel = $("line"); const was = sel.value; sel.replaceChildren();
    for (const l of r.lines || []) {
      const ok = l.state === "ready";
      const card = el("div", { class: "card line" }, el("h3", { text: l.title }),
        el("div", { class: "state " + (ok ? "ok" : "bad"), text: (STATES[l.state] || l.state) + (l.detail ? " — " + l.detail : "") }));
      if (typeof l.qr === "string" && l.qr.startsWith("data:image/")) {
        card.appendChild(el("p", { class: "muted", text: "Отсканируй номером этой линии: WhatsApp → Связанные устройства → Привязка устройства" }));
        card.appendChild(el("img", { src: l.qr, alt: "QR " + l.title }));
      }
      const recent = (l.recent || []).slice(-3).reverse();
      if (recent.length) {
        const ul = el("ul", { class: "recent" });
        recent.forEach((c) => ul.appendChild(el("li", { text: (c.at || "") + " — " + (c.result || "") })));
        card.appendChild(ul);
      }
      box.appendChild(card);
      sel.appendChild(el("option", { value: l.line, text: l.title + (ok ? "" : " (" + (STATES[l.state] || l.state) + ")") }));
    }
    if (was) sel.value = was;
  }

  $("login-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      const r = await api("POST", "/login", { code: $("code").value, device });
      token = r.token; sessionStorage.setItem("prank_token", token);
      $("code").value = ""; show(true); loadLines();
    } catch (err) { msg($("login-msg"), err.message, "bad"); }
  });

  $("call-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const file = $("audio").files[0];
    if (!file) return;
    const btn = $("call-btn"); btn.disabled = true;
    msg($("call-msg"), "загружаю…");
    try {
      const audio = await new Promise((ok, fail) => { const fr = new FileReader(); fr.onload = () => ok(fr.result); fr.onerror = fail; fr.readAsDataURL(file); });
      await api("POST", "/call", { line: $("line").value, number: $("number").value, audio });
      msg($("call-msg"), "😈 звоню! итог и запись разговора придут тебе в WhatsApp", "ok");
      setTimeout(loadLines, 3000);
    } catch (err) { msg($("call-msg"), err.message, "bad"); }
    finally { btn.disabled = false; }
  });

  $("logout").addEventListener("click", async () => { try { await api("POST", "/logout"); } catch (_) {} logout(); });
  show(!!token);
  loadLines();
  setInterval(loadLines, 10000);
})();
