<h1 align="center">
  <img src="assets/header.png" width="720" alt="Southern Thermostat Timer: fan timer and hourly minimum runtime for Home Assistant thermostats">
</h1>

A Home Assistant integration that adds a fan timer to any thermostat.

Pick a thermostat you already have in Home Assistant, and Southern Thermostat Timer adds a new thermostat that controls it, plus a fan timer. Start the timer and the fan runs for as long as you choose. When the timer ends, the fan goes back to the mode it was in before, such as Auto.

You no longer need a timer helper and automations for each thermostat.

## What you get

For each thermostat you add:

| Entity | What it does |
| --- | --- |
| Thermostat (`climate`) | Shows and controls the original thermostat: modes, temperatures, fan and presets. Its attributes show whether the fan timer runs, when it ends, and the fan mode it goes back to. |
| Fan timer (`switch`) | Turn on to run the fan for the set duration. Turn off to stop early and put the fan mode back now. |
| Fan timer duration (`number`) | How many minutes the fan runs when you turn on the Fan timer switch. |
| Fan timer ends (`sensor`) | When the running timer ends. |
| Minimum runtime per hour (`number`) | Minutes per hour the system should move air. 0 turns it off. See [Minimum runtime per hour](#minimum-runtime-per-hour). |
| Runtime this hour (`sensor`) | Minutes the heating, cooling or fan has run since the start of the hour. |

These show up on the original thermostat's device page.

## How the timer behaves

- **Start:** remembers the current fan mode, then sets the fan mode that runs the fan (for example On, or Low on Z-Wave thermostats whose modes are Auto low and Low). Setup suggests one based on your thermostat's fan modes.
- **End:** puts the fan mode back to what it was before the timer started.
- **Start again while it runs:** restarts the timer with the new duration, and still goes back to the fan mode from before the first start.
- **Change the fan mode yourself while it runs** (in Home Assistant or at the thermostat): the timer stops and leaves the fan as you set it.
- **Home Assistant restarts:** the timer carries on. If it ran out while Home Assistant was stopped, the fan mode is put back as soon as Home Assistant starts.
- **Thermostat offline when the timer ends:** the fan mode is put back when it comes back online.

## Minimum runtime per hour

Set **Minimum runtime per hour** to keep air moving, for example to even out temperatures between rooms or to keep air filtered. At the start of each hour, if the thermostat ran for less than that many minutes in the past hour, the fan timer runs the fan for that many minutes. Then the fan goes back to the mode it was in before, as with any fan timer.

What counts as running:

- Heating, cooling, or anything else the thermostat reports as running in its HVAC action.
- The fan running because its fan mode is set to run it (for example Low), including a fan timer you started.

A make-up run at the start of an hour counts toward the hour that fell short, not the hour it runs in. So with a 10 minute minimum and a quiet system, the fan runs for the first 10 minutes of every hour. Heating or cooling during a make-up run still counts toward the new hour.

While the thermostat's mode is Off, the minimum is skipped unless you check **Run the minimum while the thermostat is off** (during setup, or with **Configure** on the helper). Fan timers you start yourself run either way.

If a fan timer you started is running at the top of the hour, it is left alone. Runtime carries across Home Assistant restarts within the same hour.

## Install

### With HACS

1. In HACS, open the menu in the top right and choose **Custom repositories**.
2. Add `https://github.com/jlusky/app-southernthermostattimer` with the type **Integration**.
3. Find **Southern Thermostat Timer** in HACS and download it.
4. Restart Home Assistant.

### Manually

Copy `custom_components/southern_thermostat_timer` into the `custom_components` folder of your Home Assistant configuration, then restart Home Assistant.

## Set up

1. Go to **Settings > Devices & services > Helpers**, select **Create helper**, and choose **Southern Thermostat Timer**.
2. Pick the thermostat to add a fan timer to. Its fan must support fan modes.
3. Choose the fan mode that runs the fan, the default timer duration, and optionally a minimum runtime per hour.

By default, the original thermostat entity is hidden so that only the new one shows on dashboards. It keeps working, and it is unhidden if you delete the Southern Thermostat Timer. To change this, or the fan mode the timer uses, select **Configure** on the Southern Thermostat Timer helper.

Repeat for each thermostat.

## Actions

### `southern_thermostat_timer.start_fan_timer`

| Field | Required | Description |
| --- | --- | --- |
| `duration` | No | How long the fan runs. Defaults to the Fan timer duration entity. |
| `fan_mode` | No | Fan mode to run in. Defaults to the one chosen during setup. |

```yaml
action: southern_thermostat_timer.start_fan_timer
target:
  entity_id: climate.upstairs_thermostat
data:
  duration: "00:45:00"
```

### `southern_thermostat_timer.cancel_fan_timer`

| Field | Required | Description |
| --- | --- | --- |
| `restore` | No | Put the fan mode back now. Defaults to true. Set to false to leave the fan as it is. |

## Dashboard example

```yaml
type: thermostat
entity: climate.upstairs_thermostat
features:
  - type: climate-fan-modes
```

Buttons for common durations:

```yaml
type: horizontal-stack
cards:
  - type: button
    name: 15 min
    icon: mdi:fan-clock
    tap_action:
      action: perform-action
      perform_action: southern_thermostat_timer.start_fan_timer
      target:
        entity_id: climate.upstairs_thermostat
      data:
        duration: "00:15:00"
  - type: button
    name: 2 hours
    icon: mdi:fan-clock
    tap_action:
      action: perform-action
      perform_action: southern_thermostat_timer.start_fan_timer
      target:
        entity_id: climate.upstairs_thermostat
      data:
        duration: "02:00:00"
  - type: button
    name: Stop
    icon: mdi:fan-off
    tap_action:
      action: perform-action
      perform_action: southern_thermostat_timer.cancel_fan_timer
      target:
        entity_id: climate.upstairs_thermostat
```

The timer entities:

```yaml
type: entities
entities:
  - switch.upstairs_thermostat_fan_timer
  - number.upstairs_thermostat_fan_timer_duration
  - sensor.upstairs_thermostat_fan_timer_ends
  - number.upstairs_thermostat_minimum_runtime_per_hour
  - sensor.upstairs_thermostat_runtime_this_hour
```

## Development

The logo source is `assets/logo.svg`, and the README banner source is `assets/header.svg`. After editing either, render the PNGs with:

```bash
npm install --no-save @resvg/resvg-js
node scripts/render-logo.mjs
```

Tests use [pytest-homeassistant-custom-component](https://github.com/MatthewFlamm/pytest-homeassistant-custom-component) and run on Linux or macOS:

```bash
pip install -r requirements_test.txt
pytest
```
