# Commands for AI agents: design

Date: 2026-12-09. Builds on `2026-12-08-image-video-tool-design.md`.

## Intent

Niraj will ask Claude or Codex, at a terminal on his Mac or on Dad's Windows PC, to do photo and video jobs with this
app, in plain words: "stamp the photos in this folder with Lonavala and make them smaller", "cut the first 5 seconds
of these clips and join them with a title card between". The agent does the job by running the app's commands, not
by clicking the window. So every transform the app's two tabs offer must be reachable from a command, in the
installed app, on both systems, with output an agent can read.

## Goals

- Every transform the Photos and Videos tabs offer has a command or a flag.
- The commands ship inside the installed app on Windows and macOS and arrive with its automatic updates.
- An agent can look before it acts: read each photo's date, place and stamp lines, preview one processed photo as an
  image, read each video's length and size, and grab a video frame as an image to choose trim and crop points.
- Every command can answer in JSON, and exit codes mean the same thing everywhere.
- `ivet guide` prints a short manual written for an agent: what the app does, the commands, and worked examples.

## Non-goals

- An MCP server or a Python API.
- Any change to the app's window beyond honouring the shared run lock (below).
- Writing skill or instruction files into Claude's or Codex's own settings on either machine. Niraj can point an
  agent at `ivet guide`.

## Anti-goals (would make this a failure even if it works)

- A command that changes an original photo or video. The command line keeps the app's rule: originals are only read.
- Results that differ from the window's for the same settings. The commands call the same engine code as the window
  (`app.jobs` for photos, `app.video.render.render` for videos); they add no second implementation.
- A video edit saved through several re-encodes. One edit is one `render` call, as in the Videos tab.
- GPS sent online without being asked: `--online-places` stays off unless given.

## Constraints

- On Windows the app's `ImageVideoTool.exe` is a windowed program: it has no console, so it cannot print to a
  terminal, and shells don't wait for it. The commands need their own console program, `ivet.exe`.
- Velopack's install, update and uninstall hooks exist on Windows only (`on_after_install_fast_callback`,
  `on_before_uninstall_fast_callback`, checked in velopack 1.2.161). The Mac has no install hook.
- Velopack installs Windows into `%LocalAppData%\ImageVideoTool\`; an update replaces the files in `current\` but the
  folder keeps its path.
- Dad's PC is old and low on memory: photo batches keep the scheduler's memory budget, as in the window.
- The window and a command share the app's data folder: caches, the owner text, and the places, dates, captions
  and owners set per photo or folder (`OverrideStore`, `prefs.json`). Both stores are saved by rewriting the whole
  file from memory.
- The window runs one batch at a time, photos or videos, because old PCs lack the memory for two.

## Remembered choices and one run at a time

- **Remembered choices.** The photo commands read what the window remembers: the owner text, and the place, date,
  caption and owner set for a photo or folder. Re-processing a folder Dad fixed by hand gives his places, as the
  window would. Flags such as `--place`, `--place-for` and `--owner` apply on top, for that run only. The commands
  never write those files, so the window's own saves can't conflict with them.
- **One run at a time.** Every photo or video run, from the window or a command, holds a run lock in the app's data
  folder. A command that finds the lock held exits with code 3 and `ivet: another run is in progress`; `--wait`
  makes it wait instead. While a command holds the lock, the window's Start says a command-line run is in
  progress and waits for it. Commands that only read (`inspect`, `preview`, `frame`, `guide`) take no lock.

## Approaches

| Approach | What it takes | Why it was or wasn't picked |
|---|---|---|
| **`ivet` command line inside the app** (picked) | A console `ivet` program in both installers, photo and video commands, JSON output, `ivet guide` | Works in Claude Code, Codex and any shell, with nothing to configure; updates with the app. |
| MCP server | A tool server plus MCP settings in Claude's and Codex's configs on each machine | Typed tools, but needs setup on Dad's PC and a server kept running. |
| Python library | The agent writes Python against the app's modules | Works only from the source checkout, never from the installed app. |

Niraj chose photos and videos together (not photos only) and asked for commands, so the command line was the call.

## The commands

`ivet process` today covers most photo settings and has no video commands. It becomes `ivet photos process`; the
selftest and tests move to the new name (nothing outside this repo calls it).

```
ivet --version
ivet guide

ivet photos inspect INPUT...                 what each photo would get: date, place, stamp lines, and why
ivet photos preview INPUT... --photo PATH --out FILE.png
                                             one photo of the batch as it will be saved, as an image
ivet photos process INPUT... [--out DIR]     the batch, as the window's Start does

ivet videos inspect VIDEO...                 length, size, frame rate, rotation, HDR, audio
ivet videos frame VIDEO --at TIME --out FILE.jpg [--crop X,Y,W,H]
ivet videos save --out FILE.mp4 VIDEO [--from TIME] [--to TIME] [--crop X,Y,W,H] [video options]
ivet videos save --out FILE.mp4 --edit EDIT.json [video options]
```

**Inputs.** `INPUT` is a photo or a folder, searched recursively, as now. `TIME` is seconds (`12.5`) or `m:ss`
(`1:05.5`). `--crop` is in the video's display pixels after rotation, like the Videos tab.

**Photo options.** `inspect`, `preview` and `process` take the same inputs and photo options, so what `preview`
shows is what `process` saves: a photo's place can come from the rest of its batch (a nearby photo's GPS, the
batch's home country), so `preview` scans the same inputs and draws the one `--photo` names. They start from the window's defaults: the default preset, "Google Photos". `--preset NAME` picks
another of the window's presets, and every other flag then overrides it. Every setting in the Photos tab, including
"More settings" and "Edit lines", has a flag named after the label the window shows. The existing flags keep their
names and meanings.

**Video options.** `--codec h264|hevc` (default `h264`); `--quality auto|high|balanced|small`, the Videos tab's four
words with its CRFs (default `auto`); `--size same|own`: on a join, "same" makes every clip fill one frame, "own"
keeps each clip's pixels, centred (the tab's switch; default `same`); `--fade SECONDS` around title cards (default
0.5). One `videos save` with `--from`, `--to` and `--crop` is one video trimmed and cropped; a join needs the edit
file.

**The edit file.** The Videos tab's list of items, in order:

```json
{
  "items": [
    {"clip": "IMG_0412.MOV", "from": "0:05", "to": "0:40", "crop": [0, 0, 1080, 1440]},
    {"card": "Day 2", "subtitle": "Lonavala", "seconds": 3},
    {"clip": "IMG_0419.MOV"}
  ]
}
```

Clip paths are relative to the edit file. `from`, `to`, `crop`, `subtitle` and `seconds` are optional, with the
tab's defaults. A malformed file is a usage error (exit 2) that names the item and the field.

**Output names.** `photos process` writes where the window would. `videos save` never replaces a file: if `--out`
exists it saves as "name (2).mp4", as the tab does, and reports the path it used.

## What the agent reads back

- With `--json`, stdout holds exactly one JSON document, printed when the command ends; progress lines go to
  stderr in both modes. Without `--json`, stdout holds the plain summary people read today.
- `photos inspect`: per photo, the source path, date and where it came from, place and where it came from (GPS,
  online, file, your override), owner, the stamp lines as they will be drawn, whether it would be skipped and why.
- `photos process`: the counts the summary prints today, the report path, and per file: source, output, status,
  mode, bytes in and out, date and place with their sources, and warnings.
- `videos inspect`: per video, duration in seconds, display width and height, frame rate, rotation, HDR or not,
  audio or not.
- `videos save`: the output path, the CRF used, the VMAF score when Auto chose it, bytes in and out, seconds taken,
  and warnings.
- Exit codes: 0 done; 1 done, but some files failed; 2 usage error or nothing to do; 3 another run holds the
  lock; 130 stopped by Ctrl+C.
  Messages on stderr start with `ivet:` and say what to change, in the app's own words.

## How an agent finds `ivet`

- **Windows.** `ivet.exe`, a console program, sits beside `ImageVideoTool.exe` in
  `%LocalAppData%\ImageVideoTool\current\`. The install hook adds that folder to the user's PATH (the user's own
  `Path` in `HKCU\Environment`, announced to running programs); the uninstall hook takes it out again. A terminal
  opened after the install finds `ivet`.
- **macOS.** `ivet` sits beside the app's own program in `ImageVideoTool.app/Contents/MacOS/`. There is no install
  hook, so the README and `ivet guide` give that full path, plus a one-line `ln -s` for anyone who wants plain `ivet`.
- Both systems: `ivet --version` prints the app's version, so an agent can tell which app it is driving.
- Agents run in the system's own shells: PowerShell, Command Prompt or Git Bash on Windows, zsh on the Mac. WSL is
  not supported: a Windows program can't open `/mnt/c/...` paths.

## The guide

`ivet guide` prints plain text for an agent, short enough to read in one go: what the app does to photos and videos,
the rule that originals are never changed, each command with one example, the edit file, the JSON fields, and three
worked jobs: stamp and shrink a folder of photos; check a place by previewing one photo, then fix it with
`--place-for`; trim two clips and join them with a title card between. The README's new section says to tell an
agent "run `ivet guide` first".

## Packaging and checks

- PyInstaller builds both programs into one folder, sharing its libraries: the windowed `ImageVideoTool` and the
  console `ivet`, from a second entry script that calls `multiprocessing.freeze_support()` before anything else.
  On macOS both programs go into the one `.app`; vpk signs the bundle as it does now.
- The packaged selftest also runs the packaged `ivet`: `--version`, `guide`, `photos inspect` and `photos process`
  on its test photo, and `videos save` on its test clip, each with `--json`, and checks the JSON.
- The Windows installer test checks that, after the install, the user's PATH holds the `current` folder and a new
  shell finds `ivet`; and that after the uninstall the PATH no longer does.

## Decided here (Claude's calls, open to Niraj's correction)

- `ivet process` is renamed `ivet photos process` with no alias, since nothing outside the repo uses it.
- Photo commands start from the window's default preset, so an agent's result matches the window's out of the box.
- No skill or instruction files are written into Claude's or Codex's settings; `ivet guide` is the entry point.
- On the Mac `ivet` is reached by its full path, because there is no install hook to put it on the PATH.
- The commands read the window's remembered choices and never write them; writing would need both programs to
  merge each other's saves.
- One run at a time across the window and the commands, through a lock file; a busy command exits with 3 unless
  `--wait` is given.
- `photos preview` scans the same inputs as `process`, because a photo's place can depend on its batch.
- Native Windows shells only, no WSL.

## Left to the builder

- The exact flag for each photo setting, following the window's labels.
- How the edit file's errors are worded, within "name the item and the field".
- How progress lines look on stderr.

## Review focus

- An agent passes a folder of 2,000 photos on Dad's PC: memory stays inside the scheduler's budget, and Ctrl+C
  stops after the photos in progress, as the window's Stop does.
- The window is open while `ivet` runs: the run lock keeps them from processing at once, and neither corrupts the
  shared caches. A lock left by a crashed run doesn't block the next one.
- A path with spaces, Devanagari or an apostrophe ("Aaji's house"), on both systems.
- A video edit whose clip is missing, unreadable, or HDR mixed with normal video: a clear `ivet:` error, exit 2,
  no partial output left behind.
- Windows PATH: a PATH already holding the folder isn't doubled by a reinstall, and an uninstall removes only that
  folder from it.
