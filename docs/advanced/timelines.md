---
icon: lucide/chart-spline
---

# Timelines

By default the brightness and color of your lights follow the sun, shaped by the options of a profile.
A **timeline** shows the same day as a few points that you can move.
Everything else about the profile stays the same, such as adapting lights the moment they turn on, manual control, `autoreset_control_seconds`, sleep mode and the switches for brightness and color.

Profiles without a timeline work exactly as before.

## The editor

Administrators find **Light timelines** in the sidebar.
Choose **Create timeline** for a profile and press **Save**: that gives a timeline that does the same as before, including the evening and the `sleep_mode_scene`.
Nothing changes on your lights until you press **Save**.

- The brightness, the temperature and the scenes each have their own points. Changing one never changes the others, unless you base a point on one of them yourself.
- Drag a point sideways to change its time and up or down to change its value. It keeps to one direction until you clearly go the other way too. On a phone, hold a point for a moment first; a selected point moves at once. The arrow keys work too (with Shift: smaller steps).
- A point can't pass the next one by dragging. To put it somewhere else in the order, choose its time in the form.
- **Add** or a double-click on an empty spot adds a point.
- **Show on lights** shows the selected point on the real lights while you edit it, **Play day on lights** a whole day in a minute. Both also turn on lights that are off, and return every light to how it was when you stop.
- In the overview, select a point to change it together with the same point in other rooms.

## Points

Click a point to change it:

| Setting | Meaning |
| --- | --- |
| Based on | A clock time, the sunrise, the sunset or another point, and how many minutes before or after it. The list also has dawn, dusk, the middle of the day or night, a height of the sun, and halfway two points |
| Brightness or Color | For all lights, or different per light |
| Line to this point | Its shape, and whether it comes all the way from the previous point or takes some minutes |

Dragging a point changes its minutes; what it is based on stays the same. A point that is based on another one moves along with it.

**More** has what is rarely needed:

| Setting | Meaning |
| --- | --- |
| Limits | Not earlier or later than a time. The form says when a limit holds the point today |
| Moves with the seasons | 100 % follows the sun, 0 % is the same time all year |
| Line comes from | Lets the line start from an earlier point. The lights stay at the points in between until the line gets there, like the evening of a profile that lasts until it gets dimmer than that |
| Turn on lights that are off | Without it, only lights that are on change |

## Scenes

A scene sets both the brightness and the color, so it has its own bar below the charts, with a start and an end. It can also be a script.
It works like `sleep_mode_scene`: it is only applied to lights that are on, is checked and sent again if a light missed it (`sleep_mode_scene_verify_retries`), and skips manually controlled lights. At its end the lights return to the points and manual control is released.
A light that turns on in the meantime gets its state in the scene.
A script always runs as a whole, and is not run by **Show on lights**.

While the lights follow a timeline, `transition_until_sleep` and `sleep_mode_scene` only apply to sleep mode.

## Days and automations

A profile can have several timelines, for example for the weekend; every day of the week belongs to one of them.
The `select` entity of a profile with timelines chooses between the days of the week, always the same timeline, or the sun curve of the settings:

```yaml
action: select.select_option
target:
  entity_id: select.adaptive_lighting_living_room_timeline
data:
  option: Weekend # or: Automatic, Sun curve
```

## Good to know

- A new timeline copies the options of the profile. If you change those later, use **Start over** to copy them again.
- A few combinations of options can't be copied exactly; the editor says so when you create the timeline. These are the `default` brightness mode with an evening brightness (different during the night), and `transition_until_sleep` without a `sleep_mode_scene` together with another color temperature mode than `default` or with `transition_until_sleep_after_ramp`.
- A light can't be off at a point. Use a scene for that.
- The `intensity` number of a profile also dims its timeline.
- If a point would come before the previous one on some days of the year, it waits for that one.
- Timelines of earlier versions are converted automatically. One that was only the sun curve does the same as before; with own keyframes it is close, so have a look at it. Their file is kept as it was, so an older version still finds it, without later changes.
