# GPX File Fixer: Merge GPX Files, Convert KML and FIT to GPX, Reduce GPX Points, Add Elevation

An open-source **AI agent skill for Claude, ChatGPT and Codex** that fixes, edits and converts GPS track files. Give your AI assistant a GPX, KML, KMZ, GeoJSON, TCX or Garmin FIT file and ask in plain words: merge these rides, make this file small enough for my GPS, add elevation, cut off the drive home, split this trip by day, turn it around, remove the GPS spikes, strip my timestamps before I share it.

**[GPX file fixer guide and FAQ on lorchlabs.com](https://lorchlabs.com/skills/gpx-file-fixer)**

A chat assistant can't reliably rewrite a file with 5,000 or 100,000 track points by hand. This skill gives it **tested, deterministic Python scripts** that do the work and report exactly what changed: points, distance and elevation gain before and after, and anything that could not be carried over.

Works with **Claude Code, Claude.ai, ChatGPT, OpenAI Codex, Cursor, GitHub Copilot, Gemini CLI** and any agent that supports the open [Agent Skills](https://agentskills.io) format. The scripts are plain Python 3.9+ with no dependencies.

**Quick install** for Claude Code, Codex, Cursor, GitHub Copilot, Gemini CLI and other agents:

```bash
npx skills add LorchZachery/gpx-file-fixer
```

The Claude Code plugin, Claude.ai and ChatGPT steps are under [Install](#install).

## Questions it answers

### How do I merge GPX files? How do I combine GPX files into one?
`merge.py` joins any number of files (GPX, FIT, TCX, KML, GeoJSON, even mixed) into one track, in time order when the files have timestamps. Keep each file as a segment, join everything into one continuous line, or keep separate tracks in one file. It reports the gap between files, warns about overlapping times (a duplicate file or a second device) and keeps every waypoint. It also combines the several tracks inside one file.

### How do I convert KML to GPX? Is there a FIT to GPX converter?
`convert.py` reads GPX 1.0 and 1.1, KML, KMZ, GeoJSON, TCX and Garmin FIT, and writes GPX 1.1, GeoJSON, KML or KMZ. FIT and TCX heart rate and cadence are kept as standard Garmin extensions in the GPX, and power as Garmin's `<gpxpx:PowerInWatts>` extension, so the GPX stays valid GPX 1.1 (the report says so, since some apps don't read power; `--power-tag strava` writes a bare `<power>` instead, which is not valid GPX 1.1). It also converts a route to a track and a track to a route.

### How do I reduce GPX points? My GPX file is too large
`simplify.py` uses the Ramer-Douglas-Peucker algorithm with a tolerance in meters (`--tolerance-m 5`) or a point budget (`--max-points 10000`), and tells you how many points it removed and the largest distance any removed point lies from the new line. Add `--precision 6 --strip-extensions` to reduce GPX file size further. Route turn instructions (named route points) are always kept.

### How do I add elevation to a GPX file?
`elevation.py` samples the free AWS Terrain Tiles dataset with bilinear interpolation, fills missing elevation or replaces noisy GPS elevation, and reports how far the new values are from the old ones. No API key. Without network access it stops with a clear message and writes nothing.

### How do I trim a GPX file?
`trim.py` cuts a distance off the start or end (with an exact interpolated end point), keeps a time window ("I forgot to stop my watch"), crops to a box, or keeps a range of points.

### How do I split a GPX file?
`split.py` splits by day (in the trip's time zone), at time gaps, every N km, at a waypoint ("split at the summit"), at the highest point, at a coordinate, at point numbers, or into one file per track or segment. Split points are shared so no distance is lost.

### How do I reverse a GPX route?
`reverse.py` reverses points, segments and tracks, and mirrors the timestamps so the reversed file still runs forward in time (or strips them).

### How do I remove GPS spikes, pauses and duplicate points?
`clean.py` removes out-and-back GPS spikes (implausible speed or jump), smooths elevation spikes, drops exact duplicates, and with `--pauses` thins out the points recorded while standing still, without changing the elapsed time.

### How do I remove timestamps and personal data from a GPX before sharing it?
`privacy.py` removes timestamps, author and device metadata, links and heart-rate/cadence extensions, removes dates and times from track, waypoint and file names (ISO, `18/08/2019`, Garmin `03-OCT-10`, `Oct 3, 2010`, `16:01`...), and with `--hide-ends-m 300` removes every point and waypoint within 300 m (straight line) of where you started and finished, so your home is not on the map, loops included. Use `--keep-times`, `--keep-metadata` or `--keep-extensions` to keep one of those.

### What's wrong with my GPX file?
`info.py` lists points, tracks, routes and segments, distance, elevation gain and loss, time span, time gaps, GPS spikes, duplicates, files that hold several lines, points beyond common device limits, and the command that fixes each problem. It also recovers the points from a damaged GPX (for example a recording cut off when the battery died).

A **GPX editor**, **GPX converter** and **GPX repair tool** your AI assistant can run.

## Example output

A real 11.4 km out-and-back hike (Mount Bierstadt, Colorado; 511 points), `simplify.py --tolerance-m 5`:

```text
|                           | Before             | After                       |
| Track points              | 511                | 247 (-264)                  |
| Distance                  | 11.42 km (7.09 mi) | 11.33 km (7.04 mi) (-91 m)  |
| Elevation gain (smoothed) | 862 m (2,829 ft)   | 865 m (2,837 ft) (+2 m)     |
| File size                 | 34.0 KB            | 16.8 KB (-50%)              |

- Removed 264 of 511 points (51.7%); kept 247.
- Largest distance from a removed point to the simplified line: 4.96 m.
```

Same file, `split.py --at-waypoint "summit"`:

```text
| Part | File                       | Points | Distance          |
| 1    | mount-bierstadt-part01.gpx | 255    | 5.68 km (3.53 mi) |
| 2    | mount-bierstadt-part02.gpx | 257    | 5.74 km (3.56 mi) |
```

## Install

### Claude Code, Codex, Cursor, GitHub Copilot, Gemini CLI and other agents

```bash
npx skills add LorchZachery/gpx-file-fixer
```

This uses the open-source [`skills`](https://github.com/vercel-labs/skills) installer (needs Node.js) and asks which agents to install for.

### Claude Code plugin

```text
/plugin marketplace add LorchZachery/gpx-file-fixer
/plugin install gpx-file-fixer@gpx-file-fixer
```

### Claude.ai and the Claude desktop app

1. Download `gpx-file-fixer.zip` from this repo's [Releases](https://github.com/LorchZachery/gpx-file-fixer/releases) page.
2. In Claude, open **Customize > Skills** (on some plans and versions this is under **Settings**), choose **Add**, then **Upload skill**, and select the zip.
3. Turn the skill on. Skills need code execution enabled; on Team and Enterprise plans an admin may need to allow uploads.

### ChatGPT

1. Download `gpx-file-fixer.zip` from [Releases](https://github.com/LorchZachery/gpx-file-fixer/releases).
2. In ChatGPT, open **Skills** (at the time of writing: **Plugins** in the sidebar, then the **Skills** tab), choose **Add**, then **Upload from your computer**.
3. Skills in ChatGPT are currently available on Business, Enterprise, Healthcare and Edu workspaces, and a workspace admin may need to enable skill uploads. Menu names change; check OpenAI's help center if yours differ.

### Remote MCP server: ChatGPT, Claude and other apps, nothing to install

The same scripts also run as a free remote MCP server. No account, no sign-in:

```text
https://gpx-mcp.lorchlabs.com/mcp
```

- **ChatGPT**: open **Plugins**, choose **+**, then **Add custom MCP server**, paste the URL and pick **No authentication**.
- **Claude**: **Customize > Connectors > Add custom connector**, paste the URL, choose **No sign-in**.
- **Claude Code**: `claude mcp add --transport http gpx-file-fixer https://gpx-mcp.lorchlabs.com/mcp`
- **Codex**: `codex mcp add gpx-file-fixer --url https://gpx-mcp.lorchlabs.com/mcp`

Files are processed in memory and deleted when the tool finishes. Setup for VS Code, Cursor and other clients: [lorchlabs.com/mcp](https://lorchlabs.com/mcp).

### Manual install

Copy the `skills/gpx-file-fixer` folder into your agent's skills folder (for example `~/.claude/skills/` for Claude Code).

## How to use it

Attach or point to your file and just ask, for example:

- "Merge these three GPX files from my bike trip into one track."
- "My Garmin only shows half of this route. Make it fit."
- "Convert this KML from Google My Maps to GPX."
- "Add elevation to this GPX, the climbing numbers look wrong."
- "I forgot to stop my watch after the run. Cut everything after 7:45."
- "Split this week-long hike into one file per day."
- "Remove the timestamps and my start and end point, I want to post this route."

## The scripts

All in `skills/gpx-file-fixer/scripts/`, Python 3.9+ standard library only, each with `--help`, a markdown report by default and `--json`:

| Script | What it does |
|---|---|
| `info.py` | Inspect files: points, tracks, segments, distance, gain/loss, time span, gaps, spikes, duplicates, multiple lines; suggests fixes |
| `merge.py` | Merge or combine GPX files (and tracks within a file), in time or given order, as segments, one segment or separate tracks |
| `split.py` | Split by day, time gap, distance, waypoint, highest point, coordinate, point number, track or segment |
| `trim.py` | Cut distance from the start/end, keep a time window, crop to a box, keep a point range |
| `reverse.py` | Reverse a route or track, mirroring or stripping timestamps |
| `simplify.py` | Reduce points (Ramer-Douglas-Peucker by tolerance or point count) and file size |
| `clean.py` | Remove GPS spikes, elevation spikes, duplicates and pauses |
| `convert.py` | Convert between GPX, KML, KMZ, GeoJSON, TCX and FIT (FIT/TCX read-only); route to track and back |
| `elevation.py` | Add, replace or strip elevation from AWS Terrain Tiles |
| `privacy.py` | Strip timestamps, personal metadata, extensions and names; hide the start and end |

Every script writes a new file and never overwrites its input unless you pass `--overwrite-input`. Exit code 1 means bad input, 2 means the elevation tiles could not be downloaded.

Run the tests with `python3 -m pytest -q` (or `python3 -m unittest discover -s tests`). They cover every reader (including a generated FIT file with compressed timestamps, developer fields and a CRC check), every operation, damaged and empty files, single points, missing elevation and time, the 180th meridian, multiple segments and a 100,000-point file. No network needed: terrain tiles are mocked.

## FAQ

**Does it change my original file?**
No. Each script writes a new file (for example `ride-simplified.gpx`) and refuses to overwrite an input unless told to.

**What gets lost when converting?**
Nothing silently. GPX output keeps waypoints, segments, metadata, links and extensions (heart rate, cadence, power from other apps). GeoJSON and KML can't hold extensions, GPX 1.0 `speed` and `course` fields don't exist in GPX 1.1, and FIT/TCX power is written as a Garmin `PowerInWatts` extension that some apps ignore: in each case the report says so. The "after" numbers in every report are read back from the file that was written, so they show what really ended up on disk.

**How many points can my GPS device handle?**
It depends on the model and firmware. `references/device-limits.md` lists commonly cited figures, each marked unverified, and how to check yours. Older handheld units are often quoted at about 10,000 track points and 250 points per route (unverified; check your manual).

**How accurate is the added elevation?**
It is ground elevation from a public digital elevation model (AWS Terrain Tiles, built from SRTM, USGS 3DEP and other sources), sampled from pixels of about 10 m at the equator (smaller toward the poles) by default. It has none of the jitter of GPS elevation, but it is ground level: it can be off on bridges, in tunnels, near cliffs and in steep, narrow terrain.

**Does it need an API key or an account?**
No. Only adding elevation uses the network, to download free public terrain tiles. No personal data is sent.

**Can it fix a corrupted GPX file?**
If the file was cut off mid-write (common when a device dies), yes: the readable points are recovered and the report says what was lost. Run `convert.py broken.gpx -o fixed.gpx`.

**Is a simplified or converted file safe to navigate with?**
It is as good as the data it came from. This skill edits files; it does not check that a route is passable or current. Carry a map and check local conditions.

## License

[MIT](LICENSE)

More free skills from Lorch Labs: [Backcountry trip planner (hiking time calculator)](https://github.com/LorchZachery/backcountry-trip-planner) · [Printable topo map (GPX to PDF map)](https://github.com/LorchZachery/printable-topo-map) · [App store age verification (Texas SB 2420, California AB 1043)](https://github.com/LorchZachery/app-store-age-verification) · [App business review (legal review and launch checklist)](https://github.com/LorchZachery/app-business-review) · [Android developer verification (package name and signing key)](https://github.com/LorchZachery/android-developer-verification)

<sub>Made by Lorch Labs LLC · [lorchlabs.com](https://lorchlabs.com) · [admin@lorchlabs.com](mailto:admin@lorchlabs.com)</sub>
