---
icon: lucide/chart-spline
---

# Timelines

By default the brightness and color of your lights follow the sun, shaped by the options of a profile.
A **timeline** replaces that curve with moments you choose: _keyframes_.
Everything else about the profile stays the same, such as adapting lights the moment they turn on, manual control, `autoreset_control_seconds`, sleep mode and the switches for brightness and color.

Profiles without a timeline work exactly as before.

## The editor

Administrators find **Light timelines** in the sidebar.
Choose **Create timeline** for a profile to start with a timeline that looks like what it does now, including its `sleep_mode_scene`.
Nothing changes on your lights until you press **Save**.

- Drag a keyframe to change its time and brightness (on a phone: hold it for a moment first), or select it and use the arrow keys.
- Double-click an empty spot to add one.
- **Show on lights** shows the selected keyframe on the real lights while you edit it, **Play day on lights** a whole day in a minute. Both also turn on lights that are off, and return every light to how it was when you stop.
- In the overview, select a keyframe to change it together with the same moment in other rooms.

## Keyframes

| Setting | Meaning |
| --- | --- |
| Clock | A fixed time |
| Sun | Dawn, sunrise, solar noon, sunset, dusk or a height of the sun, with an offset |
| Seasons | 100 % follows the sun, 0 % is the same time all year |
| Limits | Never before or after a time |
| Blend | Changes gradually from the previous keyframe |
| Fade | Keeps the previous look, and changes in the last minutes |
| Turn on the lights | Also turns on lights that are off. Without it, only lights that are on change |

A keyframe sets a brightness and a color temperature or color, for all lights or for one light separately.

## Scenes

A keyframe can also start a Home Assistant scene or script.
It works like `sleep_mode_scene`: the scene keeps the lights until the next keyframe, is only applied to lights that are on, is checked and sent again if a light missed it (`sleep_mode_scene_verify_retries`), and skips manually controlled lights.
A light that turns on in the meantime gets its state in the scene.
A script always runs as a whole, and is not run by **Show on lights**.

While a profile follows a timeline, `transition_until_sleep` and `sleep_mode_scene` only apply to sleep mode.

## Days and automations

A profile can have several timelines, for example for the weekend; every day of the week belongs to one of them.
The `select` entity of a profile with timelines chooses between the days of the week, always the same timeline, or the sun curve:

```yaml
action: select.select_option
target:
  entity_id: select.adaptive_lighting_living_room_timeline
data:
  option: Weekend # or: Automatic, Sun curve
```

## Good to know

- A light can't be off in a keyframe. Use a scene for that.
- The `intensity` number of a profile also dims its timeline.
- If two keyframes would meet on some days of the year, the first one stays just before the second; the editor warns about it.
- After a scene, a blend takes at most 30 minutes, otherwise the scene would not be shown.
