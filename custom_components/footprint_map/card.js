// The live map as a dashboard card: `type: custom:footprint-map-card`, `height` in pixels (560 by default), `frigate`: the
// `client_id` of Frigate's MQTT settings ("frigate" by default), for the recordings of the cameras.
// The page of the map runs in a sandbox, without the login of Home Assistant: it asks this card for its files, and the
// card asks Home Assistant as the user logged in; what can be asked for is decided there (`PATHS`), for a card stays open
// on a phone after an update while its page is the new one. It also gives the page the colours of the dashboard.
const ASKED = /^api\/(\w+(?:\?[\w.=&-]*)?)$/; // a name and its question, no other way of Home Assistant
const FILM = /^(recorded|clip)\?camera=([\w-]+)&from=(\d+)&to=(\d+)$/; // what is asked of Frigate's own integration, not of the map
const LONGEST = 600; // seconds of a recording the page can ask for at once
// The page comes from the local network, without a password: it is shown recordings, and has no way to send them anywhere.
const ALONE = `<meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data:; media-src data:; form-action 'none'; base-uri 'none'">`;
// Nor can it leave for another site and take them along: only the page around it can forbid that, so there is one.
const around = page => `<!DOCTYPE html><meta http-equiv="Content-Security-Policy" content="frame-src 'none'"><style>html, body, iframe { display: block; width: 100%; height: 100%; margin: 0; border: 0 }</style><iframe title="Footprint Map" sandbox="allow-scripts" srcdoc="${page.replace(/&/g, "&amp;").replace(/"/g, "&quot;")}"></iframe>`;
const COLOURS = { bg: "primary-background-color", card: "card-background-color", ink: "primary-text-color", mute: "secondary-text-color", line: "divider-color", accent: "primary-color" };
const text = value => JSON.stringify(value).replace(/</g, "\\u003c"); // it cannot end the script it is written in
const inside = (language, { theme, style }) => `<script>{
  document.documentElement.dataset.theme = ${text(theme)}; document.documentElement.style.cssText = ${text(style)};
  Object.defineProperty(navigator, "language", { value: ${text(language)} });
  const waiting = new Map(); let n = 0;
  window.fetch = path => new Promise((ok, no) => { waiting.set(++n, [ok, no]); parent.parent.postMessage({ n, path }, "*") });
  addEventListener("message", e => {
    if (e.source !== parent.parent || !waiting.has(e.data.n)) return;
    const [ok, no] = waiting.get(e.data.n); waiting.delete(e.data.n);
    e.data.body === undefined ? no(new Error("no answer")) : ok(new Response(e.data.body));
  });
}</script>`;

class FootprintMapCard extends HTMLElement {
  setConfig(config) {
    if (config.height !== undefined && !(config.height >= 200)) throw new Error("height: 200 pixels or more");
    this.config = config;
    if (this.frame) this.frame.style.height = this.height;
  }
  set hass(hass) {
    const before = this._hass; this._hass = hass; this.open();
    if (before && (before.themes !== hass.themes || before.selectedTheme !== hass.selectedTheme)) // drawn first: the colours are read from the page
      requestAnimationFrame(() => this.inner?.postMessage(this.look, "*"));
  }
  get inner() { return this.frame?.contentWindow?.[0] } // the page of the map, in the one around it
  get look() {
    const css = getComputedStyle(this), style = Object.entries(COLOURS).map(([k, v]) => [k, css.getPropertyValue("--" + v).trim()]).filter(([, v]) => v).map(([k, v]) => `--${k}: ${v}`).join("; ");
    return { theme: this._hass.themes?.darkMode ? "dark" : "light", style };
  }
  get height() { return (this.config?.height ?? 560) + "px" }
  get language() { return /^[\w-]+$/.test(this._hass.language) ? this._hass.language : "en" }
  getCardSize() { return Math.ceil((this.config?.height ?? 560) / 50) }
  getGridOptions() { return { columns: "full", min_columns: 6 } }
  static getStubConfig() { return {} }

  connectedCallback() {
    this.heard ??= e => this.answer(e);
    addEventListener("message", this.heard);
    this.open();
  }
  disconnectedCallback() { // out of the page, the map no longer asks for anything
    removeEventListener("message", this.heard);
    clearTimeout(this.again);
    this.loading?.abort();
    this.replaceChildren();
    this.frame = null;
  }

  async ask(what) {
    const film = FILM.exec(what);
    if (film) return this.film(...film.slice(1));
    const r = await this._hass.fetchWithAuth("/api/footprint_map/" + what);
    if (!r.ok) throw new Error(r.status);
    return r.text();
  }
  // The recordings of the cameras, by the integration of Frigate: Home Assistant checks the login, Frigate is never reached
  // from here. `recorded`: the moments Frigate kept, null when it does not answer. `clip`: the film, one at a time.
  async film(what, camera, from, to) {
    const frigate = this.config?.frigate ?? "frigate";
    if (!(to - from > 0 && to - from <= LONGEST)) throw new Error("too long");
    if (!this._hass.config.components.includes("frigate")) throw new Error("no integration of Frigate");
    if (what === "recorded") try {
      const kept = await this._hass.callWS({ type: "frigate/recordings/get", instance_id: frigate, camera, after: +from, before: +to });
      return JSON.stringify((typeof kept === "string" ? JSON.parse(kept) : kept).map(r => [r.start_time, r.end_time]));
    } catch { return "null" }
    this.loading?.abort(); this.loading = new AbortController();
    const r = await this._hass.fetchWithAuth(`/api/frigate/${encodeURIComponent(frigate)}/recording/${camera}/start/${from}/end/${to}`, { signal: this.loading.signal });
    if (!r.ok) throw new Error(r.status);
    return r.arrayBuffer();
  }
  async open() {
    if (this.frame || !this._hass || !this.isConnected) return;
    const card = document.createElement("ha-card"), frame = this.frame = document.createElement("iframe");
    card.style.overflow = "hidden";
    frame.setAttribute("sandbox", "allow-scripts");
    frame.title = "Footprint Map";
    frame.style.cssText = `display:block;width:100%;border:0;height:${this.height}`;
    card.append(frame);
    this.replaceChildren(card);
    try {
      const page = await this.ask("page");
      if (this.frame === frame) frame.srcdoc = around("<!DOCTYPE html>" + ALONE + inside(this.language, this.look) + page); // first, whatever the page holds
    } catch {
      if (this.frame !== frame) return;
      card.textContent = this.language.startsWith("fr") ? "La carte ne répond pas" : "The map does not answer";
      card.style.padding = "16px";
      this.again = setTimeout(() => { this.frame = null; this.open() }, 10000);
    }
  }
  async answer(e) {
    if (!this.frame || e.source !== this.inner) return;
    const { n, path } = e.data, to = e.source;
    let body;
    const asked = ASKED.exec(path);
    try { if (asked) body = await this.ask(asked[1]) } catch { /* the page says that the map does not answer */ }
    to.postMessage({ n, body }, "*");
  }
}
customElements.define("footprint-map-card", FootprintMapCard);
(window.customCards ??= []).push({ type: "footprint-map-card", name: "Footprint Map", description: "The live map of footprint-map" });
