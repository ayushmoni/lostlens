/* LostLens web app. Plain JavaScript, no build step. */
(() => {
  "use strict";

  const LOCATIONS = [
    "Library", "Mess / canteen", "Academic block", "Lecture hall", "Labs",
    "Hostel", "Sports ground / gym", "Auditorium", "Main gate / parking",
    "Bus stop", "Cafe / food court", "Other",
  ];
  const COLORS = {
    black: "#1f1f1f", white: "#f4f4f4", grey: "#9aa0a6", red: "#d93025",
    orange: "#f57c00", yellow: "#f9ab00", green: "#188038", blue: "#1a73e8",
    purple: "#8e24aa", pink: "#e91e63", brown: "#795548",
  };
  const MINE_KEY = "lostlens.mine.v1";

  const app = document.getElementById("app");
  const $ = (sel, root = document) => root.querySelector(sel);
  const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));

  // ------------------------------------------------------------------ utils
  function el(tag, attrs = {}, ...children) {
    const node = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs || {})) {
      if (v == null || v === false) continue;
      if (k === "class") node.className = v;
      else if (k === "text") node.textContent = v;
      else if (k.startsWith("on")) node.addEventListener(k.slice(2), v);
      else node.setAttribute(k, v);
    }
    for (const c of children.flat()) {
      if (c == null || c === false) continue;
      node.append(c instanceof Node ? c : document.createTextNode(String(c)));
    }
    return node;
  }

  function toast(msg, isError = false) {
    const t = $("#toast");
    t.textContent = msg;
    t.className = "show" + (isError ? " error" : "");
    clearTimeout(toast._t);
    toast._t = setTimeout(() => (t.className = ""), 3800);
  }

  async function api(path, opts = {}) {
    const res = await fetch("api/" + path, {
      method: opts.method || "GET",
      headers: { "Content-Type": "application/json", ...(opts.headers || {}) },
      body: opts.body ? JSON.stringify(opts.body) : undefined,
    });
    let data = {};
    try { data = await res.json(); } catch (_) { /* empty body */ }
    if (!res.ok) throw new Error(data.error || `Request failed (${res.status})`);
    return data;
  }

  function timeAgo(iso) {
    if (!iso) return "";
    const s = (Date.now() - new Date(iso).getTime()) / 1000;
    if (s < 60) return "just now";
    if (s < 3600) return `${Math.floor(s / 60)} min ago`;
    if (s < 86400) return `${Math.floor(s / 3600)} h ago`;
    const d = Math.floor(s / 86400);
    return d === 1 ? "yesterday" : `${d} days ago`;
  }

  const mine = {
    all() { try { return JSON.parse(localStorage.getItem(MINE_KEY)) || {}; } catch (_) { return {}; } },
    add(item, token) {
      const m = this.all();
      m[item.id] = { token, title: item.title, type: item.type, createdAt: item.createdAt };
      localStorage.setItem(MINE_KEY, JSON.stringify(m));
    },
    token(id) { return (this.all()[id] || {}).token; },
  };

  function useTemplate(id) {
    app.replaceChildren($(`#${id}`).content.cloneNode(true));
    window.scrollTo(0, 0);
  }

  function setTab(name) {
    $$(".tabbar a").forEach(a => a.classList.toggle("active", a.dataset.tab === name));
  }

  // ------------------------------------------------------------------ images
  function loadImage(file) {
    return new Promise((resolve, reject) => {
      const url = URL.createObjectURL(file);
      const img = new Image();
      img.onload = () => resolve({ img, url });
      img.onerror = () => reject(new Error("Couldn't open that photo. Try a JPEG or PNG."));
      img.src = url;
    });
  }

  // Shrink to max 1280px JPEG: faster on hostel Wi-Fi, and well inside Rekognition limits.
  function compress(img, maxSide = 1280) {
    const scale = Math.min(1, maxSide / Math.max(img.naturalWidth, img.naturalHeight));
    const c = document.createElement("canvas");
    c.width = Math.round(img.naturalWidth * scale);
    c.height = Math.round(img.naturalHeight * scale);
    c.getContext("2d").drawImage(img, 0, 0, c.width, c.height);
    return new Promise(res => c.toBlob(b => res(b), "image/jpeg", 0.85));
  }

  // Guess the item's colour from the centre of the photo, entirely in the browser.
  function guessColor(img) {
    const N = 48, c = document.createElement("canvas");
    c.width = c.height = N;
    const ctx = c.getContext("2d", { willReadFrequently: true });
    const w = img.naturalWidth, h = img.naturalHeight;
    ctx.drawImage(img, w * 0.25, h * 0.25, w * 0.5, h * 0.5, 0, 0, N, N);
    const px = ctx.getImageData(0, 0, N, N).data;
    const votes = {};
    for (let i = 0; i < px.length; i += 4) {
      const name = nameColor(px[i], px[i + 1], px[i + 2]);
      votes[name] = (votes[name] || 0) + 1;
    }
    // Neutral backgrounds (tables, floors) dominate photos; prefer a real hue if it has a decent share.
    const total = N * N;
    const ranked = Object.entries(votes).sort((a, b) => b[1] - a[1]);
    const chromatic = ranked.find(([n, v]) => !["black", "white", "grey"].includes(n) && v > total * 0.18);
    return (chromatic || ranked[0])[0];
  }

  function nameColor(r, g, b) {
    const max = Math.max(r, g, b) / 255, min = Math.min(r, g, b) / 255;
    const l = (max + min) / 2, d = max - min;
    const s = d === 0 ? 0 : d / (1 - Math.abs(2 * l - 1));
    if (l < 0.16) return "black";
    if (l > 0.88 && s < 0.35) return "white";
    if (s < 0.18) return l > 0.65 ? "white" : l < 0.3 ? "black" : "grey";
    let hue;
    const R = r / 255, G = g / 255, B = b / 255;
    if (max === R) hue = ((G - B) / d) % 6;
    else if (max === G) hue = (B - R) / d + 2;
    else hue = (R - G) / d + 4;
    hue = (hue * 60 + 360) % 360;
    if (hue < 15 || hue >= 340) return l > 0.7 ? "pink" : "red";
    if (hue < 40) return l < 0.4 ? "brown" : "orange";
    if (hue < 65) return l < 0.35 ? "brown" : "yellow";
    if (hue < 170) return "green";
    if (hue < 255) return "blue";
    if (hue < 290) return "purple";
    return "pink";
  }

  async function uploadPhoto(blob) {
    const up = await api("upload-url", { method: "POST", body: { contentType: "image/jpeg" } });
    const form = new FormData();
    Object.entries(up.fields).forEach(([k, v]) => form.append(k, v));
    form.append("file", blob, "photo.jpg");
    const res = await fetch(up.url, { method: "POST", body: form });
    if (!res.ok) throw new Error("Photo upload failed. Check your connection and try again.");
    return up.key;
  }

  // ------------------------------------------------------------------ components
  function colorChips(container, selected) {
    container.replaceChildren();
    const any = el("button", { type: "button", class: "chip", "data-value": "", text: "Not sure" });
    container.append(any);
    for (const [name, hex] of Object.entries(COLORS)) {
      container.append(el("button", { type: "button", class: "chip", "data-value": name, title: name },
        el("i", { class: "swatch", style: `background:${hex}` }), name));
    }
    const pick = v => $$(".chip", container).forEach(c => c.classList.toggle("on", c.dataset.value === v));
    container.addEventListener("click", e => {
      const b = e.target.closest(".chip");
      if (b) pick(b.dataset.value);
    });
    pick(selected || "");
    container.pick = pick;
    container.value = () => ($(".chip.on", container) || {}).dataset?.value || "";
  }

  function fillLocations(select, withBlank) {
    if (withBlank) select.append(el("option", { value: "", text: "Not sure" }));
    LOCATIONS.forEach(l => select.append(el("option", { value: l, text: l })));
  }

  function photoPicker(label, onImage) {
    const input = $("input[type=file]", label);
    const preview = $(".photo-preview", label);
    const empty = $(".photo-empty", label);
    input.addEventListener("change", async () => {
      const file = input.files[0];
      if (!file) return;
      try {
        const { img, url } = await loadImage(file);
        preview.src = url;
        preview.hidden = false;
        empty.hidden = true;
        label.classList.add("has-photo");
        label.photo = img;
        onImage && onImage(img);
      } catch (e) { toast(e.message, true); }
    });
  }

  function itemCard(item, extra) {
    const href = `#/item/${item.id}`;
    return el("a", { class: "item-card" + (item.status === "returned" ? " returned" : ""), href },
      el("div", { class: "thumb" },
        item.photoUrl ? el("img", { src: item.photoUrl, alt: item.title, loading: "lazy" })
                      : el("span", { class: "no-photo", text: item.type === "lost" ? "🔎" : "📦" }),
        item.status === "returned" ? el("span", { class: "badge ok", text: "Reunited" }) : null,
        extra && extra.score != null ? scoreRing(extra.score) : null),
      el("div", { class: "meta" },
        el("b", { text: item.title }),
        el("small", { text: [item.location, timeAgo(item.createdAt)].filter(Boolean).join(" · ") }),
        item.tags && item.tags.length
          ? el("div", { class: "tags" }, item.tags.slice(0, 3).map(t => el("span", { text: t })))
          : null));
  }

  function scoreRing(score) {
    const cls = score >= 70 ? "hi" : score >= 50 ? "mid" : "lo";
    return el("span", { class: `score ${cls}`, style: `--p:${score}`, title: `${score}% match` },
      el("b", { text: `${score}%` }));
  }

  function emptyState(text, href, cta) {
    return el("div", { class: "empty" }, el("p", { text }),
      href ? el("a", { class: "btn btn-ghost", href, text: cta }) : null);
  }

  function modal(title, bodyNodes, submitText, onSubmit) {
    const dlg = el("dialog", { class: "modal" });
    const form = el("form", { method: "dialog" },
      el("h2", { text: title }), ...bodyNodes,
      el("div", { class: "modal-actions" },
        el("button", { class: "btn btn-ghost", value: "cancel", type: "button",
                       onclick: () => dlg.close() }, "Cancel"),
        el("button", { class: "btn btn-primary", type: "submit" }, submitText)));
    form.addEventListener("submit", async e => {
      e.preventDefault();
      const btn = $("button[type=submit]", form);
      btn.disabled = true;
      try { await onSubmit(new FormData(form)); dlg.close(); }
      catch (err) { toast(err.message, true); }
      finally { btn.disabled = false; }
    });
    dlg.append(form);
    dlg.addEventListener("close", () => dlg.remove());
    document.body.append(dlg);
    dlg.showModal();
  }

  // ------------------------------------------------------------------ views
  async function viewHome() {
    useTemplate("tpl-home");
    setTab("home");
    api("stats").then(s => {
      for (const k of ["found", "lost", "reunited"]) $(`[data-stat=${k}]`).textContent = s[k] ?? 0;
    }).catch(() => {});
    const grid = $("#recent");
    grid.append(el("div", { class: "loading", text: "Loading…" }));
    try {
      const { items } = await api("items?type=found");
      grid.replaceChildren(...items.slice(0, 8).map(i => itemCard(i)));
      if (!items.length) grid.replaceChildren(emptyState("Nothing found yet. Be the first to post!", "#/found", "Post a found item"));
    } catch (e) { grid.replaceChildren(emptyState(e.message)); }
  }

  // Shows the progress card while keeping the form in memory, so an error can restore it intact.
  function progressView(img) {
    const saved = Array.from(app.childNodes);
    useTemplate("tpl-progress");
    if (img) { const i = $(".scan img"); i.src = img.src; i.hidden = false; }
    else $(".scan").classList.add("no-img");
    progressView.restore = () => app.replaceChildren(...saved);
    return step => {
      let reached = false;
      $$(".steps li").forEach(li => {
        if (li.dataset.step === step) { li.className = "active"; reached = true; }
        else li.className = reached ? "" : "done";
      });
    };
  }

  function viewFound() {
    useTemplate("tpl-found");
    setTab("found");
    const form = $("#found-form");
    const chips = $(".color-chips", form);
    colorChips(chips);
    fillLocations(form.elements.location, false);
    const drop = $("#photo-drop");
    photoPicker(drop, img => chips.pick(guessColor(img)));

    form.addEventListener("submit", async e => {
      e.preventDefault();
      if (!drop.photo) return toast("Add a photo of the item first", true);
      const img = drop.photo;
      const body = {
        type: "found", color: chips.value(), location: form.elements.location.value,
        handover: form.elements.handover.value, description: form.elements.description.value.trim(),
        alertEmail: form.elements.alertEmail.value.trim(),
      };
      await submitPost(body, img);
    });
  }

  function viewLost() {
    useTemplate("tpl-lost");
    setTab("lost");
    const form = $("#lost-form");
    const chips = $(".color-chips", form);
    colorChips(chips);
    fillLocations(form.elements.location, true);
    form.elements.lostOn.value = new Date(Date.now() - new Date().getTimezoneOffset() * 60000).toISOString().slice(0, 10);
    form.elements.lostOn.max = form.elements.lostOn.value;
    const drop = $("#photo-drop-lost");
    photoPicker(drop, img => { if (!chips.value()) chips.pick(guessColor(img)); });

    form.addEventListener("submit", async e => {
      e.preventDefault();
      if (!form.elements.title.value.trim()) { form.elements.title.focus(); return toast("Tell us what you lost", true); }
      const body = {
        type: "lost", title: form.elements.title.value.trim(), description: form.elements.description.value.trim(),
        color: chips.value(), location: form.elements.location.value, lostOn: form.elements.lostOn.value,
        alertEmail: form.elements.alertEmail.value.trim(),
      };
      await submitPost(body, drop.photo);
    });
  }

  async function submitPost(body, img) {
    const step = progressView(img);
    try {
      if (img) {
        step("upload");
        body.photoKey = await uploadPhoto(await compress(img));
        step("ai");
      } else {
        step("match");
      }
      const t = setTimeout(() => step("match"), 1800);
      const res = await api("items", { method: "POST", body });
      clearTimeout(t);
      mine.add(res.item, res.manageToken);
      if (res.alertPending) toast("Check your inbox and confirm the alert email from AWS");
      location.hash = `#/item/${res.item.id}?new=1`;
    } catch (e) {
      toast(e.message, true);
      progressView.restore();
    }
  }

  async function viewItem(id, query) {
    setTab("");
    app.replaceChildren(el("div", { class: "loading", text: "Loading…" }));
    let data;
    try { data = await api(`items/${encodeURIComponent(id)}`); }
    catch (e) { app.replaceChildren(emptyState(e.message, "#/", "Go home")); return; }
    const { item, matches } = data;
    const token = mine.token(item.id);
    const isNew = query.get("new") === "1";
    const lost = item.type === "lost";

    const header = el("section", { class: "card item-detail" },
      el("div", { class: "detail-photo" + (item.photoUrl ? "" : " none") },
        item.photoUrl ? el("img", { src: item.photoUrl, alt: item.title })
                      : el("span", { text: lost ? "🔎" : "📦" })),
      el("div", { class: "detail-body" },
        el("span", { class: `pill ${item.type}`, text: lost ? "Lost" : "Found" }),
        item.status === "returned" ? el("span", { class: "pill ok", text: "Reunited 🎉" }) : null,
        el("h1", { text: item.title }),
        item.description ? el("p", { text: item.description }) : null,
        el("dl", { class: "facts" },
          item.location ? [el("dt", { text: lost ? "Last seen" : "Found at" }), el("dd", { text: item.location })] : null,
          item.handover ? [el("dt", { text: "Now with" }), el("dd", { text: item.handover })] : null,
          item.color ? [el("dt", { text: "Colour" }), el("dd", {}, el("i", { class: "swatch", style: `background:${COLORS[item.color] || "#ccc"}` }), item.color)] : null,
          item.lostOn ? [el("dt", { text: "Lost on" }), el("dd", { text: item.lostOn })] : null,
          [el("dt", { text: "Posted" }), el("dd", { text: timeAgo(item.createdAt) })]),
        item.labels && item.labels.length ? el("div", { class: "ai-box" },
          el("h3", {}, "🤖 What Rekognition sees"),
          el("div", { class: "label-bars" }, item.labels.slice(0, 6).map(l =>
            el("div", { class: "lb" }, el("span", { text: l.name }),
              el("i", { style: `--w:${l.confidence}%` }), el("small", { text: `${Math.round(l.confidence)}%` })))),
          item.hasText ? el("p", { class: "muted small", text: "🔒 Text was found on this item (like a name). It's used for matching but kept private." }) : null,
          item.hasPerson ? el("p", { class: "muted small", text: "Tip: photos without people match better." }) : null
        ) : null,
        item.status !== "returned" && !token ? el("button", {
          class: "btn btn-primary btn-block",
          onclick: () => respondModal(item),
        }, lost ? "🙋 I think I found this" : "🙋 This is mine") : null));

    const matchSection = el("section", {},
      el("div", { class: "section-head" },
        el("h2", { text: lost ? "Possible matches among found items" : "People who may have lost this" }),
        matches.length ? el("small", { class: "muted", text: "ranked by AI match score" }) : null),
      matches.length
        ? el("div", { class: "match-list" }, matches.map(m =>
            el("div", { class: "match" }, itemCard(m.item, { score: m.score }),
              el("ul", { class: "reasons" }, m.reasons.map(r => el("li", { text: r }))))))
        : emptyState(lost
            ? "No match yet. We'll keep checking every new found item" + (isNew ? ", and email you if you asked us to." : ".")
            : "No one has reported losing this yet. When they do, it'll show up here."));

    const owner = token ? ownerPanel(item, token) : null;
    const banner = isNew ? el("div", { class: "banner" },
      el("b", { text: "Posted! " }),
      lost ? "We matched your description against every found item." : "Rekognition tagged your photo. Thanks for helping out!",
      " You can manage this post from ", el("a", { href: "#/mine", text: "My posts" }), ".") : null;

    app.replaceChildren(...[banner, header, owner, matchSection].filter(Boolean));
  }

  function ownerPanel(item, token) {
    const list = el("div", { class: "responses" }, el("div", { class: "loading", text: "Loading responses…" }));
    const panel = el("section", { class: "card owner" },
      el("h2", { text: "Your post" }),
      el("p", { class: "muted", text: item.type === "found"
        ? "People claiming this item appear here. Hand it over only if their detail matches."
        : "People who think they found your item appear here." }),
      list,
      item.status !== "returned" ? el("button", {
        class: "btn btn-ghost btn-block",
        onclick: async ev => {
          ev.target.disabled = true;
          try {
            await api(`items/${item.id}/resolve`, { method: "POST", headers: { "X-Manage-Token": token } });
            toast("Marked as reunited 🎉");
            route();
          } catch (e) { toast(e.message, true); ev.target.disabled = false; }
        },
      }, "✅ Mark as returned") : null);
    api(`items/${item.id}/responses`, { headers: { "X-Manage-Token": token } }).then(({ responses }) => {
      list.replaceChildren(...(responses.length ? responses.map(r => el("div", { class: "response" },
        el("b", { text: r.name }), el("small", { text: timeAgo(r.createdAt) }),
        r.message ? el("p", { text: r.message }) : null,
        el("p", { class: "contact" }, "Contact: ", el("span", { text: r.contact }))))
        : [el("p", { class: "muted", text: "No responses yet." })]));
    }).catch(e => list.replaceChildren(el("p", { class: "muted", text: e.message })));
    return panel;
  }

  function respondModal(item) {
    const lost = item.type === "lost";
    modal(lost ? "I think I found this" : "Claim this item", [
      el("p", { class: "muted", text: lost
        ? "The owner will see your message and contact details, nobody else."
        : "To keep things safe, tell the finder something only the owner would know." }),
      el("label", { class: "field" }, el("span", { class: "label", text: "Your name" }),
        el("input", { name: "name", required: true, maxlength: 60, autocomplete: "name" })),
      el("label", { class: "field" }, el("span", { class: "label", text: "Phone, email or room number" }),
        el("input", { name: "contact", required: true, maxlength: 120 })),
      el("label", { class: "field" }, el("span", { class: "label", text: lost ? "Where is it now?" : "Proof it's yours" }),
        el("textarea", { name: "message", rows: 3, maxlength: 500, required: !lost,
          placeholder: lost ? "e.g. Handed it to the library desk" : "e.g. Has a Naruto sticker and my name inside the lid" })),
    ], lost ? "Send to owner" : "Send claim", async fd => {
      await api(`items/${item.id}/responses`, { method: "POST", body: Object.fromEntries(fd) });
      toast(lost ? "Sent! The owner has been notified." : "Claim sent! The finder will get in touch.");
    });
  }

  async function viewBrowse(query) {
    setTab("browse");
    const type = query.get("type") === "lost" ? "lost" : "found";
    const q = query.get("q") || "";
    const grid = el("div", { class: "grid" }, el("div", { class: "loading", text: "Loading…" }));
    const search = el("form", { class: "search", onsubmit: e => {
      e.preventDefault();
      const v = new FormData(e.target).get("q").trim();
      location.hash = `#/browse?type=${type}` + (v ? `&q=${encodeURIComponent(v)}` : "");
    } }, el("input", { name: "q", value: q, type: "search", placeholder: "Search: bottle, ID card, black umbrella…" }),
      el("button", { class: "btn btn-primary", type: "submit" }, "Search"));
    app.replaceChildren(el("section", {},
      el("h1", { text: "Browse" }),
      el("div", { class: "segmented" },
        el("a", { href: `#/browse?type=found${q ? "&q=" + encodeURIComponent(q) : ""}`, class: type === "found" ? "on" : "" }, "Found items"),
        el("a", { href: `#/browse?type=lost${q ? "&q=" + encodeURIComponent(q) : ""}`, class: type === "lost" ? "on" : "" }, "Lost reports")),
      search, grid));
    try {
      const { items } = await api(`items?type=${type}&q=${encodeURIComponent(q)}`);
      grid.replaceChildren(...(items.length ? items.map(i => itemCard(i))
        : [emptyState(q ? `Nothing matches “${q}” yet.` : "Nothing here yet.")]));
    } catch (e) { grid.replaceChildren(emptyState(e.message)); }
  }

  function viewMine() {
    setTab("mine");
    const posts = Object.entries(mine.all()).sort((a, b) => (b[1].createdAt || "").localeCompare(a[1].createdAt || ""));
    app.replaceChildren(el("section", {},
      el("h1", { text: "My posts" }),
      el("p", { class: "muted", text: "Saved on this device. Open a post to see responses or mark it returned." }),
      posts.length ? el("div", { class: "list" }, posts.map(([id, p]) =>
        el("a", { class: "list-row", href: `#/item/${id}` },
          el("span", { class: `pill ${p.type}`, text: p.type === "lost" ? "Lost" : "Found" }),
          el("b", { text: p.title }), el("small", { text: timeAgo(p.createdAt) }))))
        : emptyState("You haven't posted anything yet.", "#/found", "Post a found item")));
  }

  // ------------------------------------------------------------------ router
  function route() {
    const [path, qs] = (location.hash.slice(1) || "/").split("?");
    const query = new URLSearchParams(qs || "");
    const parts = path.split("/").filter(Boolean);
    if (!parts.length) return viewHome();
    if (parts[0] === "found") return viewFound();
    if (parts[0] === "lost") return viewLost();
    if (parts[0] === "browse") return viewBrowse(query);
    if (parts[0] === "mine") return viewMine();
    if (parts[0] === "item" && parts[1]) return viewItem(parts[1], query);
    location.hash = "#/";
  }

  window.addEventListener("hashchange", route);
  route();
})();
