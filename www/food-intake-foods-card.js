// Custom foods of Food Intake: list, edit, delete, and add from a label photo, the database or components.
// Uses food_intake.list_foods / save_food / delete_food / search_food / off_draft and POST /api/food_intake/label.
const COLORS = { green: "#4caf50", yellow: "#ffc107", orange: "#ff7043" };
const NUTRIENTS = [
  ["kcal", "kcal"], ["protein_g", "Protein g"], ["carbs_g", "Carbs g"], ["sugar_g", "Sugar g"],
  ["fat_g", "Fat g"], ["sat_fat_g", "Sat. fat g"], ["fiber_g", "Fibre g"], ["salt_g", "Salt g"],
];
const esc = (v) => String(v ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);
const num = (v) => (v === "" || v === null || v === undefined || isNaN(Number(v)) ? null : Number(v));

class FoodIntakeFoodsCard extends HTMLElement {
  setConfig(config) {
    this._config = config || {};
    this._foods = [];
    this._thumbs = {};
    this._dlg = null; // the open dialog: {mode, draft, busy, error, results}
    this._error = "";
    if (!this.shadowRoot) {
      this.attachShadow({ mode: "open" });
      this.shadowRoot.addEventListener("click", (e) => this._click(e));
      this.shadowRoot.addEventListener("input", (e) => this._input(e));
      this.shadowRoot.addEventListener("change", (e) => this._input(e));
    }
  }

  set hass(hass) {
    const first = !this._hass;
    this._hass = hass;
    if (first) this._load();
  }

  getCardSize() {
    return 3 + this._foods.length;
  }

  async _service(name, data) {
    const res = await this._hass.callService("food_intake", name, data, undefined, false, true);
    return res.response || {};
  }

  async _load() {
    try {
      this._foods = (await this._service("list_foods", {})).foods || [];
      this._error = "";
    } catch (e) {
      this._error = `Could not load foods: ${this._msg(e)}`;
    }
    this._render();
    this._foods.forEach((f) => this._thumb((f.ref_photos || [])[0] || f.label_photo));
  }

  _msg(e) {
    return (e && (e.message || e.error)) || String(e);
  }

  async _thumb(id) {
    if (!id || this._thumbs[id] !== undefined) return;
    this._thumbs[id] = "";
    try {
      const res = await this._hass.callWS({ type: "media_source/resolve_media", media_content_id: id });
      this._thumbs[id] = res.url;
      this._render();
    } catch (e) {
      /* no thumbnail */
    }
  }

  _blank(mode) {
    return {
      mode, busy: false, error: "", results: [], query: "",
      draft: {
        key: "", name: "", aliases: [], per_100: {}, basis: "g", serving_amount: "", serving_unit: "g",
        visual_description: "", label_photo: null, ref_photos: [], source: { type: mode === "off" ? "off" : "label" },
        components: [], total_amount: "", total_unit: "g",
      },
    };
  }

  _fromFood(f) {
    const d = this._blank(f.components ? "composite" : f.source && f.source.type === "off" ? "off" : "label");
    Object.assign(d.draft, {
      key: f.key, name: f.name, aliases: f.aliases || [], per_100: { ...(f.per_100 || {}) }, basis: f.basis || "g",
      serving_amount: f.serving ? f.serving.amount : "", serving_unit: f.serving ? f.serving.unit : f.basis || "g",
      visual_description: f.visual_description || "", label_photo: f.label_photo, ref_photos: f.ref_photos || [],
      source: f.source || { type: "label" }, components: (f.components || []).map((c) => ({ ...c })),
      total_amount: f.total ? f.total.amount : "", total_unit: f.total ? f.total.unit : "g",
    });
    return d;
  }

  _fill(draft) {
    const d = this._dlg.draft;
    d.name = d.name || draft.name || "";
    d.per_100 = { ...draft.per_100 };
    d.basis = draft.basis;
    d.serving_amount = draft.serving ? draft.serving.amount : "";
    d.serving_unit = draft.serving ? draft.serving.unit : draft.basis;
    d.visual_description = draft.visual_description || d.visual_description;
    d.label_photo = draft.label_photo || d.label_photo;
    d.ref_photos = draft.ref_photos && draft.ref_photos.length ? draft.ref_photos : d.ref_photos;
    d.source = draft.source;
  }

  async _click(e) {
    const el = e.target.closest("[data-action]");
    if (!el) return;
    const { action, key, index } = el.dataset;
    const dlg = this._dlg;
    try {
      if (action === "add") this._dlg = this._blank(el.dataset.mode || "label");
      else if (action === "edit") this._dlg = this._fromFood(this._foods.find((f) => f.key === key));
      else if (action === "close") this._dlg = null;
      else if (action === "delete") {
        if (this._confirm !== key) this._confirm = key;
        else {
          this._confirm = null;
          await this._service("delete_food", { key });
          await this._load();
        }
      } else if (action === "read") await this._read();
      else if (action === "search") await this._search();
      else if (action === "pick") await this._pick(Number(index));
      else if (action === "addcustom") this._addCustom(el.dataset.key);
      else if (action === "rmcomp") dlg.draft.components.splice(Number(index), 1);
      else if (action === "save") await this._save();
      else if (action === "mode") this._dlg = { ...this._blank(el.dataset.mode), draft: { ...dlg.draft, source: this._blank(el.dataset.mode).draft.source } };
      this._error = "";
    } catch (err) {
      if (this._dlg) this._dlg.error = this._msg(err);
      else this._error = this._msg(err);
      if (this._dlg) this._dlg.busy = false;
    }
    this._render();
  }

  _input(e) {
    const el = e.target;
    const dlg = this._dlg;
    if (!dlg || !el.dataset.field) return;
    const d = dlg.draft;
    const f = el.dataset.field;
    if (f === "query") dlg.query = el.value;
    else if (f.startsWith("n:")) d.per_100[f.slice(2)] = el.value;
    else if (f === "aliases") d.aliases = el.value.split(",").map((s) => s.trim()).filter(Boolean);
    else if (f.startsWith("c:")) d.components[Number(el.dataset.index)][f.slice(2)] = f === "c:amount" ? Number(el.value) : el.value;
    else if (f === "label" || f === "prepared") dlg[f] = el.files[0] || null;
    else d[f] = el.value;
    if (f.startsWith("c:") || f.startsWith("total")) this._totalsOnly();
  }

  async _read() {
    const dlg = this._dlg;
    if (!dlg.label) throw new Error("Pick the label photo first");
    dlg.busy = true;
    this._render();
    const body = new FormData();
    body.append("label", dlg.label);
    if (dlg.prepared) body.append("prepared", dlg.prepared);
    const res = await this._hass.fetchWithAuth("/api/food_intake/label", { method: "POST", body });
    const json = await res.json();
    if (!res.ok) throw new Error(json.error || json.message || `HTTP ${res.status}`);
    this._fill(json.draft);
    dlg.busy = false;
  }

  async _search() {
    const dlg = this._dlg;
    if (!dlg.query.trim()) return;
    const res = await this._service("search_food", { query: dlg.query.trim() });
    dlg.results = res.candidates || [];
    if (res.error) dlg.error = res.error;
  }

  async _pick(i) {
    const dlg = this._dlg;
    const hit = dlg.results[i];
    const draft = (await this._service("off_draft", { code: hit.code })).draft;
    if (dlg.mode === "composite") {
      dlg.draft.components.push({
        ref_type: "off", ref: hit.code, name: draft.name, amount: 100, unit: draft.basis,
        _per_100: draft.per_100, _serving_g: draft.serving ? draft.serving.amount : null,
      });
      dlg.results = [];
    } else this._fill(draft);
  }

  _addCustom(key) {
    if (!key) return;
    const f = this._foods.find((x) => x.key === key);
    this._dlg.draft.components.push({ ref_type: "custom", ref: key, name: f.name, amount: 1, unit: f.per_100 ? f.basis : "serving" });
  }

  _totals() {
    const sum = Object.fromEntries(NUTRIENTS.map(([k]) => [k, 0]));
    for (const c of this._dlg.draft.components) {
      const food = c.ref_type === "custom" ? this._foods.find((f) => f.key === c.ref) : null;
      const per100 = c.ref_type === "off" ? c._per_100 || c.per_100 : food && food.per_100;
      const servG = c.ref_type === "off" ? c._serving_g || c.serving_g : food && food.serving && food.serving.amount;
      let values = null;
      if (per100) {
        const q = c.unit === "g" || c.unit === "ml" ? c.amount : servG ? c.amount * servG : null;
        if (q !== null) values = Object.fromEntries(NUTRIENTS.map(([k]) => [k, ((per100[k] || 0) * q) / 100]));
      } else if (food && food.per_serving) values = Object.fromEntries(NUTRIENTS.map(([k]) => [k, (food.per_serving[k] || 0) * c.amount]));
      if (values) for (const [k] of NUTRIENTS) sum[k] += values[k];
    }
    return NUTRIENTS.map(([k, label]) => `${label} ${Math.round(sum[k] * 10) / 10}`).join(" · ");
  }

  _totalsOnly() {
    const el = this.shadowRoot.getElementById("totals");
    if (el) el.textContent = this._totals();
  }

  async _save() {
    const dlg = this._dlg;
    const d = dlg.draft;
    if (!d.name.trim()) throw new Error("Give the food a name");
    const data = { name: d.name.trim(), aliases: d.aliases, ref_photos: d.ref_photos, source: d.source };
    if (d.key) data.key = d.key;
    if (d.label_photo) data.label_photo = d.label_photo;
    if (d.visual_description) data.visual_description = d.visual_description;
    if (dlg.mode === "composite") {
      if (!d.components.length) throw new Error("Add at least one component");
      data.components = d.components.map((c) => ({ ref_type: c.ref_type, ref: c.ref, name: c.name, amount: c.amount, unit: c.unit }));
      data.source = { type: "composite" };
      const total = num(d.total_amount);
      data.total = total ? { amount: total, unit: d.total_unit } : null;
    } else {
      if (num(d.per_100.kcal) === null) throw new Error("kcal is required");
      data.per_100 = Object.fromEntries(NUTRIENTS.map(([k]) => [k, num(d.per_100[k])]).filter(([, v]) => v !== null));
      data.basis = d.basis;
      const s = num(d.serving_amount);
      data.serving = s ? { amount: s, unit: d.serving_unit } : null;
    }
    dlg.busy = true;
    await this._service("save_food", data);
    this._dlg = null;
    await this._load();
  }

  _row(f) {
    const thumb = this._thumbs[(f.ref_photos || [])[0] || f.label_photo];
    const kcal = f.per_100 ? `${f.per_100.kcal} kcal per 100 ${f.basis}` : `${f.per_serving.kcal} kcal per serving`;
    const protein = f.per_100 ? f.per_100.protein_g : f.per_serving.protein_g;
    const serving = f.serving ? ` · serving ${f.serving.amount} ${f.serving.unit}` : "";
    return `<div class="row">
      ${thumb ? `<img src="${esc(thumb)}">` : `<div class="img"></div>`}
      <div class="grow"><b>${esc(f.name)}</b>${f.components ? " (composite)" : ""}<br>
        <span class="sub">${esc(kcal)}${protein != null ? ` · ${protein} g protein` : ""}${esc(serving)}</span></div>
      <button data-action="edit" data-key="${esc(f.key)}">Edit</button>
      <button class="del" data-action="delete" data-key="${esc(f.key)}">${this._confirm === f.key ? "Sure?" : "Delete"}</button>
    </div>`;
  }

  _dialog() {
    const dlg = this._dlg;
    const d = dlg.draft;
    const field = (k, label, value, extra = "") => `<label>${label}<input data-field="${k}" value="${esc(value)}" ${extra}></label>`;
    const modes = ["label", "off", "composite"]
      .map((m) => `<button class="${dlg.mode === m ? "on" : ""}" data-action="mode" data-mode="${m}">${{ label: "Label photo", off: "Database", composite: "Composite" }[m]}</button>`)
      .join("");
    let body = "";
    if (dlg.mode === "label") {
      body += `<label>Label photo<input type="file" accept="image/*" capture="environment" data-field="label"></label>
        <label>Prepared food photo (optional)<input type="file" accept="image/*" capture="environment" data-field="prepared"></label>
        <button data-action="read" ${dlg.busy ? "disabled" : ""}>${dlg.busy ? "Reading..." : "Read label"}</button>`;
    }
    const search = `<div class="line"><input data-field="query" placeholder="Search the database" value="${esc(dlg.query)}"><button data-action="search">Search</button></div>
      ${dlg.results.map((r, i) => `<div class="hit" data-action="pick" data-index="${i}">${esc(`${r.brand} ${r.name}`.trim())} · ${r.kcal_100g ?? "?"} kcal</div>`).join("")}`;
    if (dlg.mode === "off") body += search;
    body += field("name", "Name (required)", d.name) + field("aliases", "Other names, comma separated", d.aliases.join(", "));
    if (dlg.mode === "composite") {
      const customs = this._foods.filter((f) => f.key !== d.key);
      body += d.components.map((c, i) => `<div class="line">
          <span class="grow">${esc(c.name)}</span>
          <input class="amt" type="number" step="any" data-field="c:amount" data-index="${i}" value="${esc(c.amount)}">
          <select data-field="c:unit" data-index="${i}">${["g", "ml", "piece", "serving"].map((u) => `<option ${u === c.unit ? "selected" : ""}>${u}</option>`).join("")}</select>
          <button data-action="rmcomp" data-index="${i}">x</button></div>`).join("");
      body += `<select data-field="pickcustom" onchange="">${`<option value="">Add one of my foods...</option>` + customs.map((f) => `<option value="${esc(f.key)}">${esc(f.name)}</option>`).join("")}</select>
        <button data-action="addcustom" data-key="">Add</button>${search}
        <div class="line">${field("total_amount", "Total weight or volume (optional)", d.total_amount, 'type="number"')}
        <select data-field="total_unit">${["g", "ml"].map((u) => `<option ${u === d.total_unit ? "selected" : ""}>${u}</option>`).join("")}</select></div>
        <div class="sub" id="totals">${esc(this._totals())}</div>`;
    } else {
      body += `<div class="grid">${NUTRIENTS.map(([k, l]) => field(`n:${k}`, `${l} per 100`, d.per_100[k] ?? "", 'type="number" step="any"')).join("")}</div>
        <div class="line"><label>Per 100<select data-field="basis">${["g", "ml"].map((u) => `<option ${u === d.basis ? "selected" : ""}>${u}</option>`).join("")}</select></label>
        ${field("serving_amount", "Serving", d.serving_amount, 'type="number" step="any"')}
        <label>Unit<select data-field="serving_unit">${["g", "ml"].map((u) => `<option ${u === d.serving_unit ? "selected" : ""}>${u}</option>`).join("")}</select></label></div>`;
    }
    body += field("visual_description", "What the prepared food looks like", d.visual_description);
    return `<div class="overlay"><div class="dialog">
      <div class="line">${modes}</div>${body}
      ${dlg.error ? `<div class="err">${esc(dlg.error)}</div>` : ""}
      <div class="line"><button data-action="save" ${dlg.busy ? "disabled" : ""}>Save</button><button data-action="close">Cancel</button></div>
    </div></div>`;
  }

  _render() {
    if (!this.shadowRoot) return;
    this.shadowRoot.innerHTML = `<style>
      ha-card { padding: 12px; position: relative; }
      .row, .line { display: flex; gap: 8px; align-items: center; margin: 6px 0; }
      .grow { flex: 1; } .sub { color: var(--secondary-text-color); font-size: 0.85em; }
      img, .img { width: 44px; height: 44px; border-radius: 6px; object-fit: cover; background: ${COLORS.green}33; }
      button { border: 1px solid ${COLORS.green}; background: transparent; color: var(--primary-text-color); border-radius: 6px; padding: 6px 10px; cursor: pointer; }
      button.on, button[data-action=save], button[data-action=add] { background: ${COLORS.green}; color: #fff; }
      button.del { border-color: ${COLORS.orange}; } .err { color: ${COLORS.orange}; margin: 6px 0; }
      .overlay { position: fixed; inset: 0; background: #0008; display: flex; align-items: center; justify-content: center; z-index: 10; }
      .dialog { background: var(--card-background-color, #fff); padding: 16px; border-radius: 12px; width: min(560px, 94vw); max-height: 90vh; overflow: auto; }
      label { display: block; margin: 6px 0; font-size: 0.85em; } input, select { width: 100%; box-sizing: border-box; padding: 6px; }
      .amt { width: 80px; } .grid { display: grid; grid-template-columns: 1fr 1fr; gap: 0 8px; }
      .hit { padding: 6px; border-bottom: 1px solid ${COLORS.yellow}66; cursor: pointer; }
    </style><ha-card>
      <div class="line"><b class="grow">My foods</b><button data-action="add" data-mode="label">Add food</button></div>
      ${this._error ? `<div class="err">${esc(this._error)}</div>` : ""}
      ${this._foods.length ? this._foods.map((f) => this._row(f)).join("") : `<div class="sub">No custom foods yet.</div>`}
      ${this._dlg ? this._dialog() : ""}
    </ha-card>`;
    const pick = this.shadowRoot.querySelector('[data-field="pickcustom"]');
    if (pick) pick.onchange = () => { const b = this.shadowRoot.querySelector('[data-action="addcustom"]'); b.dataset.key = pick.value; };
  }
}

customElements.define("food-intake-foods-card", FoodIntakeFoodsCard);
window.customCards = window.customCards || [];
window.customCards.push({ type: "food-intake-foods-card", name: "Food Intake foods", description: "Custom foods from labels, the database or components" });
