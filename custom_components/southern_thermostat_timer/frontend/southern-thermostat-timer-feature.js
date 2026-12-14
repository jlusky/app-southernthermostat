// Southern Thermostat Timer: a card feature for the thermostat and tile cards.
//
// When no fan timer runs it shows one button per timer duration. While a timer
// runs it shows the fan mode, the time left and a Stop button. The integration
// loads this file into the frontend itself, so no dashboard resource is needed.
//
// Add it to a thermostat or tile card for a Southern Thermostat Timer entity:
//
//   features:
//     - type: custom:southern-thermostat-timer-feature

const DOMAIN = "southern_thermostat_timer";
const TAG = "southern-thermostat-timer-feature";

function stateOf(hass, context) {
  const entityId = context && context.entity_id;
  if (!hass || !entityId || !entityId.startsWith("climate.")) {
    return undefined;
  }
  return hass.states[entityId];
}

function isSupported(hass, context) {
  const stateObj = stateOf(hass, context);
  return !!stateObj && Array.isArray(stateObj.attributes.fan_timer_durations);
}

function durationLabel(minutes) {
  if (minutes >= 60 && minutes % 60 === 0) {
    return `${minutes / 60}h`;
  }
  if (minutes > 60) {
    return `${Math.floor(minutes / 60)}h ${minutes % 60}m`;
  }
  return `${minutes}m`;
}

function timeLeft(endsAt) {
  const seconds = Math.max(0, Math.round((Date.parse(endsAt) - Date.now()) / 1000));
  const h = Math.floor(seconds / 3600);
  const m = Math.floor((seconds % 3600) / 60);
  const s = seconds % 60;
  const pad = (n) => String(n).padStart(2, "0");
  return h > 0 ? `${h}:${pad(m)}:${pad(s)}` : `${m}:${pad(s)}`;
}

const STYLE = `
  :host {
    display: block;
  }
  .row {
    display: flex;
    gap: var(--feature-button-spacing, 12px);
    height: var(--feature-height, 42px);
  }
  button {
    flex: 1 1 0;
    min-width: 0;
    display: flex;
    align-items: center;
    justify-content: center;
    gap: 6px;
    padding: 0 8px;
    border: none;
    border-radius: var(--feature-border-radius, 12px);
    background: color-mix(in srgb, var(--primary-text-color) 8%, transparent);
    color: var(--primary-text-color);
    font: inherit;
    font-size: 14px;
    font-weight: 500;
    cursor: pointer;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }
  button:hover {
    background: color-mix(in srgb, var(--primary-text-color) 14%, transparent);
  }
  button:focus-visible {
    outline: 2px solid var(--primary-color);
    outline-offset: 2px;
  }
  .icon {
    flex: 0 0 auto;
    display: flex;
    align-items: center;
    justify-content: center;
    width: 32px;
    color: var(--secondary-text-color);
    --mdc-icon-size: 20px;
  }
  .status {
    flex: 3 1 0;
    cursor: default;
    justify-content: flex-start;
    padding: 0 12px;
    background: color-mix(
      in srgb,
      var(--state-climate-fan_only-color, var(--primary-color)) 20%,
      transparent
    );
  }
  .status:hover {
    background: color-mix(
      in srgb,
      var(--state-climate-fan_only-color, var(--primary-color)) 20%,
      transparent
    );
  }
  .status ha-icon {
    color: var(--state-climate-fan_only-color, var(--primary-color));
    --mdc-icon-size: 20px;
  }
  .time {
    font-variant-numeric: tabular-nums;
  }
  .stop {
    flex: 1 1 0;
  }
  ha-icon {
    --mdc-icon-size: 18px;
  }
`;

class SouthernThermostatTimerFeature extends HTMLElement {
  static getStubConfig() {
    return { type: `custom:${TAG}` };
  }

  setConfig(config) {
    if (!config) {
      throw new Error("Invalid configuration");
    }
    this._config = config;
    this._render();
  }

  set hass(hass) {
    this._hass = hass;
    this._render();
  }

  set context(context) {
    this._context = context;
    this._render();
  }

  // Older frontends pass the entity state instead of a context.
  set stateObj(stateObj) {
    if (stateObj && !this._context) {
      this._context = { entity_id: stateObj.entity_id };
      this._render();
    }
  }

  connectedCallback() {
    this._timer = setInterval(() => this._updateTimeLeft(), 1000);
    this._render();
  }

  disconnectedCallback() {
    clearInterval(this._timer);
  }

  _call(service, data) {
    this._hass.callService(DOMAIN, service, {
      entity_id: this._context.entity_id,
      ...data,
    });
  }

  _render() {
    if (!this._config || !this._hass || !this._context) {
      return;
    }
    const stateObj = stateOf(this._hass, this._context);
    if (!stateObj || !isSupported(this._hass, this._context)) {
      if (this.shadowRoot) {
        this.shadowRoot.innerHTML = "";
      }
      this._key = undefined;
      return;
    }
    if (!this.shadowRoot) {
      this.attachShadow({ mode: "open" });
    }
    const attrs = stateObj.attributes;
    const active = !!attrs.fan_timer_active && !!attrs.fan_timer_ends_at;
    const durations = attrs.fan_timer_durations;
    const key = JSON.stringify([active, attrs.fan_mode, attrs.fan_timer_ends_at, durations]);
    if (key === this._key) {
      return;
    }
    this._key = key;
    this._endsAt = active ? attrs.fan_timer_ends_at : undefined;

    const root = this.shadowRoot;
    root.innerHTML = `<style>${STYLE}</style><div class="row"></div>`;
    const row = root.querySelector(".row");

    if (active) {
      const status = document.createElement("button");
      status.className = "status";
      status.tabIndex = -1;
      status.innerHTML = `<ha-icon icon="mdi:fan"></ha-icon><span class="text"></span>`;
      status.querySelector(".text").textContent = `${attrs.fan_mode || "Fan"}, `;
      const time = document.createElement("span");
      time.className = "time";
      status.querySelector(".text").append(time, document.createTextNode(" left"));
      status.addEventListener("click", (ev) => ev.stopPropagation());
      row.append(status);

      const stop = document.createElement("button");
      stop.className = "stop";
      stop.title = "Stop the fan timer and put the fan mode back";
      stop.innerHTML = `<ha-icon icon="mdi:stop"></ha-icon><span>Stop</span>`;
      stop.addEventListener("click", (ev) => {
        ev.stopPropagation();
        this._call("cancel_fan_timer", {});
      });
      row.append(stop);
      this._updateTimeLeft();
      return;
    }

    const icon = document.createElement("div");
    icon.className = "icon";
    icon.innerHTML = `<ha-icon icon="mdi:fan-clock"></ha-icon>`;
    row.append(icon);
    for (const minutes of durations) {
      const button = document.createElement("button");
      button.textContent = durationLabel(minutes);
      button.title = `Run the fan for ${durationLabel(minutes)}`;
      button.addEventListener("click", (ev) => {
        ev.stopPropagation();
        this._call("start_fan_timer", { duration: { minutes } });
      });
      row.append(button);
    }
  }

  _updateTimeLeft() {
    const time = this.shadowRoot && this.shadowRoot.querySelector(".time");
    if (time && this._endsAt) {
      time.textContent = timeLeft(this._endsAt);
    }
  }
}

if (!customElements.get(TAG)) {
  customElements.define(TAG, SouthernThermostatTimerFeature);
}

window.customCardFeatures = window.customCardFeatures || [];
if (!window.customCardFeatures.some((feature) => feature.type === TAG)) {
  window.customCardFeatures.push({
    type: TAG,
    name: "Southern Thermostat Timer",
    isSupported,
    // For older frontends that check the entity state.
    supported: (stateObj) =>
      !!stateObj && Array.isArray(stateObj.attributes.fan_timer_durations),
    configurable: false,
  });
}
