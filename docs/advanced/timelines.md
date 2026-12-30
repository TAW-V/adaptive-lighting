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
- When points are on top of each other, the one nearest to the pointer is selected.
- **Add** or a double-click on an empty spot adds a point.
- **Show on lights** shows the selected point on the real lights while you edit it, **Play day on lights** a whole day in a minute. Both also turn on lights that are off, and return every light to how it was when you stop.
- In the overview, select a point to change it together with the same point in other rooms.

## Points

A line always runs from one point to the next, so wherever the lights start or stop changing there is a point.
A new timeline has names such as *Evening starts* and *Evening* for the two ends of a change.
Click a point to change it:

| Setting | Meaning |
| --- | --- |
| Based on | A clock time, the sunrise, the sunset or another point, and how many minutes before or after it. The list also has halfway between two points (or another percentage of the way), dawn, dusk, the middle of the day or night, and a height of the sun |
| Brightness or Color | *Own value*, for all lights or different per light, or *Goes on from* the point before it. A point where a change starts goes on by default, so it follows when you change the point before it |
| Line to this point | The shape of the line from the point before it |

Dragging a point changes its minutes; what it is based on stays the same. A point that is based on another one moves along with it. Nothing else moves: when you move the end of a change, its start stays where it is.

**More** has what is rarely needed:

| Setting | Meaning |
| --- | --- |
| Limits | Not earlier or later than a time. The form says when a limit holds the point today |
| Moves with the seasons | 100 % follows the sun, 0 % is the same time all year |
| Turn on lights that are off | Without it, only lights that are on change |

### Points that are not used today

Points that follow the sun can come after the next point in some part of the year. For example, in summer the lights can already be dimming for the night when the sun sets. The point that would be too late is then left out for that day. The editor lists it below the chart, and says which point comes first.

### Like Adaptive Lighting

This shape is the line that the options of the profile give between the two moments. All lines of a new timeline have it, which is why it does exactly the same as before on every day of the year.

- Give a point another value, and the line keeps its form but goes to that value.
- Move a point, and the lines next to it change to the ordinary shape that looks most like it. You see that in the form.

## Scenes

A scene sets both the brightness and the color, so it has its own bar below the charts, with a start and an end. The slope at the start is the time in which it fades in: drag the round handle to change when it is fully on. It can also be a script.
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

- A new timeline copies the options of the profile into its points. If you change those options later, use **Start over** to copy them again.
- A light can't be off at a point. Use a scene for that.
- The `intensity` number of a profile also dims its timeline.
- Timelines of earlier versions are converted automatically. If you had not changed the points, the timeline still does exactly the same. A line that began some minutes before its point gets a point for its start; after own changes the result is close, so have a look at it. The old file is kept as it was, so an older version still finds it, without later changes.
