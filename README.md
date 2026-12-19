# Kart Overlay

Adds your race position and your lap times to kart videos, F1 style, as a transparent video for DaVinci Resolve.
Everything runs on your own computer.

## Download
**[Get the newest version](../../releases/latest)**, no Python needed.
- Windows 10 or 11: `Kart-Overlay-Windows.exe`. At the blue warning: **More info**, then **Run anyway**.
- Mac with an Apple chip (M1 or newer) and macOS 14 or later: `Kart-Overlay-Mac-Apple.dmg`. Intel Macs do not work yet.
  After the warning: System Settings > Privacy & Security > **Open Anyway**.

The app starts with three choices: **Position**, **Lap Timer** and **Record live timing**.

## Position
1. Choose the **race video** and type your **starting position**.
2. If you know it, type your **finishing position** from the official result.
3. Press **Find overtakes** (about 7 minutes for a 16 minute race on the RTX 3050, offline).
4. Compare the final position. If it is off, either
   - **Correct it in the opening laps**: makes the total right by changing the least
     certain moments of the first 100 seconds. Which passes it changes is a guess.
   - **Check overtakes / change look...**: opens the editor. Press `N` to step through the
     moments, then Gain / Loss / No change. Font, corner and badge size are there too.
5. **Export animation** - a transparent 4K MOV as long as the race. Put it on the track above it.

### Check every lap (optional)
Press **Choose PDFs** and pick the two Apex Timing files of the race: **Lap time records** and **Results** (hold
Ctrl to pick both). When they are in one folder with their usual names, the first is enough.
The app starts from the official gaps at the finish, takes off the penalties, and goes back lap by lap. So it
knows the order at every passage of the line.
- Green is right, red is not. Double-click a lap to see it in the editor.
- **Start from P..** appears when your overtakes are right but the starting position is not.
- **Correct it lap by lap** changes the red laps. It asks before removing overtakes you set yourself.
- Drivers who were lapped or retired have no gap in the results, so some laps can show a range, such as P15 (15 to 16).
- Without the results PDF the app only estimates the positions, and can be a place or two off.
- The line is taken from the Lap Timer app when you used it for this video, otherwise it is searched (40 s).
- **Show the names around me** adds a bar under the badge. The order is right at every passage of the line. In
  between, each overtake swaps you with the next name. The export then takes about 5 minutes.
- **Show penalties that change my position**: one second after the finish the badge changes to the official
  position, with a PENALTY banner at the top. The video must run a few seconds after the finish to show it.

### Projects
- Your work is saved as you go. Choosing the same video brings back the last project used with it.
- **Save as...** stores it under a name, or makes a second version. Later changes go to that new file.
- **Open...** brings a project back: positions, corrected overtakes, font and look, export path.
- If the video was moved, the app asks where it is. Projects hold no video, so keep the video file.
- **Find overtakes again** starts the automatic list over. Use Save as... first to keep the old one.

Use **Font file...** in the editor for any other font.

### What the detection cannot know
- Lapped karts: passing a backmarker looks like gaining a place. Mark it "No change".
- Passes while you are tucked behind the wheel, off camera, or in the pits.
- Who is who in a tight pack, such as lap 1.

## Lap Timer
Tabs, left to right:
1. **Video and times**: choose the race video, the Apex Timing PDF, and your name. Check your times.
2. **Edit times**: correct, add or remove laps.
3. **Start/finish line**: found automatically (about 40 s). The official lap times fix the distance
   between passages, so only the first one has to be found. Check with **See all passages side by side**.
   If it is wrong: **try next guess**, or go to the line in any lap and press **The line is here**.
   Single passages can be added, moved or deleted.
4. **Look and export**: font, size, corner, then export (about 5 minutes, 130 MB for 16 minutes in 4K).

- Green = your new best, with a banner at the top. Purple = also faster than everyone in the PDF up to that lap.
  Slower laps show the gap to your best so far. Lap 1 is never announced as a best lap unless it is purple.
- The video must include the start. A missing finish is fine, but with a missing start the line is not found
  reliably.
- Work is saved per video; **Save as...** and **Open...** work like in the other app.

## Record live timing
For races without the PDFs. Many circuits show the timing live on a web page, but keep only the last few
sessions. The recorder saves every session while it runs. It reads two systems: **Apex Timing** and
**MYLAPS Speedhive** (the live page of circuits with MYLAPS Orbits).
1. Before race day, at home, press **Find and test...** and type the circuit's name, its website, or the address
   of its live timing page. It finds the page and listens to it for 90 seconds, then says whether lap times and
   the race clock arrive. Press **Use this page**. The default page is Palmela's.
2. On race day, before the first session, press **Start recording** and leave the computer on.
3. Every session gets its own file, named after its start time and the circuit's session name ("Race 27").
4. Later, press **Recording...** where you would choose the PDF, in both apps. The session filmed at the
   same time as your video is marked.

- Positions are exact: the race clock of every kart at every passage is in the recording, lapped karts too.
- Start recording before the race starts. A race recorded from the middle gives lap times, but no positions.
- If the internet drops, the recorder connects again by itself. Laps that ended during the break are missing,
  and the app says so.
- Penalties given after the race are not in the live timing.
- Speedhive: circuits that make a new event every month (Campera does) are followed to the newest one.
- It reads the live pages the way your browser does. If they change, the recorder needs an update.
- Lap times PDFs: the Apex Timing sheet and the MYLAPS Orbits sheet (lap times in columns, one block per kart).

## Where your work is kept
- Windows: `%APPDATA%\Kart Overlay`. Mac: `~/Library/Application Support/Kart Overlay`. Projects are in `projects`,
  live timing recordings in `recordings`.
- From the source code: the `projects` and `recordings` folders here. Git ignores them: they hold names and lap times.

## From the source code
    uv venv --python 3.11 .venv
    uv pip install --python .venv/Scripts/python.exe -r requirements.txt

Start with **Start Kart Overlay.bat**, or `python main.py`. `python main.py selftest` tries everything once.

Every push to `main` makes GitHub build the Windows and Mac apps, try them, and publish them under Releases
(`.github/workflows/release.yml`). Changes to only `docs/` or `.md` files do not. The download page is `docs/index.html`.

Other people's work used here: [THIRD-PARTY.md](THIRD-PARTY.md).
