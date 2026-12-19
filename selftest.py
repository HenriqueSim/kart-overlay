"""Goes through the whole app once with a made-up race.

GitHub runs this inside every finished Windows and Mac app, and publishes only what passes.
"""
import math
import subprocess
import sys
import tempfile
import time
import traceback
from pathlib import Path

LAPS = {"7 - TEST DRIVER": [3.1, 2.9, 3.0], "12 - SECOND KART": [3.0, 3.1, 3.3], "30 - THIRD KART": [3.4, 3.2, 3.2]}
FIRST = 1.0                 # s, when the test driver first crosses the line


def _pdf(path, lines):
    """A one page PDF with these lines of text."""
    text = "BT /F1 9 Tf 40 800 Td 12 TL " + " ".join(f"({x}) Tj T*" for x in lines) + " ET"
    parts = ["<</Type/Catalog/Pages 2 0 R>>", "<</Type/Pages/Kids[3 0 R]/Count 1>>",
             "<</Type/Page/Parent 2 0 R/MediaBox[0 0 595 842]/Contents 4 0 R/Resources<</Font<</F1 5 0 R>>>>>>",
             f"<</Length {len(text)}>>\nstream\n{text}\nendstream", "<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>"]
    out, at = "%PDF-1.4\n", []
    for i, p in enumerate(parts, 1):
        at.append(len(out))
        out += f"{i} 0 obj\n{p}\nendobj\n"
    table = "".join(f"{a:010d} 00000 n \n" for a in at)
    out += (f"xref\n0 {len(parts) + 1}\n0000000000 65535 f \n{table}trailer\n"
            f"<</Size {len(parts) + 1}/Root 1 0 R>>\nstartxref\n{len(out)}\n%%EOF")
    Path(path).write_bytes(out.encode("latin-1"))


def _live(tmp, say):
    """Records a made-up race from a pretend live timing server, and reads it back."""
    import asyncio
    import threading

    import websockets

    from kartpos import laps, live
    head = ('<tr data-id="r0" class="head" data-pos="0"><td data-id="c3" data-type="rk">Rnk</td>'
            '<td data-id="c4" data-type="no">Kart</td><td data-id="c5" data-type="dr">Driver</td>'
            '<td data-id="c9" data-type="">Time</td><td data-id="c11" data-type="llp">Last lap</td></tr>')
    def table(first, third):
        return "".join(f'<tr data-id="r{first + n}" data-pos="{n}"><td class="no"><div data-id="r{first + n}c4" '
                       f'class="no1">{k}</div></td><td data-id="r{first + n}c5" class="dr">{name}</td>'
                       f'<td data-id="r{first + n}c9" class=""></td><td data-id="r{first + n}c11" class=""></td></tr>'
                       for n, (k, name) in enumerate([("7", "TEST D."), ("12", "SECOND K."), ("30", third)], 1))
    rows = table(0, "KART 30")                  # the third driver's name is typed in later
    total = {1: 0.0, 2: 0.0, 3: 0.0}
    # karts 1 and 2 swap places in lap 2; kart 3 is lapped at the end
    passes = [(1, 5.0, None), (2, 5.4, None), (3, 6.0, None), (1, 60.0, 60.0), (2, 59.9, 59.9), (3, 70, 70),
              (2, 60.1, 60.1), (1, 60.8, 60.8), (2, 61.0, 61.0), (1, 60.0, 60.0), (3, 75, 75)]

    async def serve(ws):
        if not hasattr(serve, "once"):
            serve.once = True
            await ws.send(f"init|r|\ntitle2||Race 1\ntrack||TEST (1000m)\ngrid||<tbody>{head}{rows}</tbody>")
            for n, (row, seconds, lap) in enumerate(passes):
                total[row] += seconds
                cells = f"r{row}c9||{laps.show(total[row])}\n" + (f"r{row}c11|ti|{laps.show(lap)}\n" if lap else "")
                await ws.send(cells + f"r{row}|*|{int(seconds * 1000)}|0\n")
                if n == 6:
                    break                       # the connection drops: the recorder must come back
            return
        # reconnected, and the table comes again with new row numbers and the third driver's name
        await ws.send(f"init|r|\ntitle2||Race 1\ngrid||<tbody>{head}{table(10, 'THIRD K.')}</tbody>")
        for row, seconds, lap in passes[7:]:
            total[row] += seconds
            r = row + 10
            await ws.send(f"r{r}c9||{laps.show(total[row])}\nr{r}c11|ti|{laps.show(lap)}\nr{r}|*|0|0\n"
                          + ("r11|#|1\nr12|#|2\nr13|#|3\n" if row == 3 else ""))
        await ws.send("init|r|\ntitle2||Race 2\ngrid||<tbody></tbody>")       # the next session, nobody drove
        await asyncio.sleep(30)

    ready, stop = threading.Event(), threading.Event()

    def server():
        async def run():
            async with websockets.serve(serve, "127.0.0.1", 0) as s:
                server.port = s.sockets[0].getsockname()[1]
                ready.set()
                while not stop.is_set():
                    await asyncio.sleep(0.1)
        asyncio.run(run())
    threading.Thread(target=server, daemon=True).start()
    ready.wait(10)
    news = []
    rec = live.Recorder("https://live.apex-timing.com/test/", lambda text, saved: news.append((text, saved)),
                        folder=tmp / "live", feed=f"ws://127.0.0.1:{server.port}/", awake=True)
    rec.start()
    began = time.time()
    while time.time() - began < 25 and not (news and news[-1][1]):
        time.sleep(0.2)
    rec.stop()
    stop.set()
    files = list((tmp / "live").glob("*" + live.SUFFIX))
    say(f"live timing recorded: {len(files)} file(s), last status: {news[-1][0] if news else 'none'}")
    assert len(files) == 1, files
    session = live.read(files[0])
    drivers = session.drivers()
    assert session.title == "Race 1" and session.lost, (session.title, session.lost)
    assert [d["name"] for d in drivers] == ["TEST D.", "SECOND K.", "THIRD K."], drivers
    assert drivers[0]["laps"] == [60.0, 60.8, 60.0] and drivers[2]["laps"] == [70, 75], drivers
    assert laps.read_pdf(files[0]) == drivers
    chart = session.chart(0)
    assert [p.best for p in chart.places] == [1, 1, 2, 1], [p.best for p in chart.places]
    assert chart.official["rank"] == 1
    say("live timing read back: lap times and positions right")


def _speedhive(tmp, say):
    """Records a made-up Speedhive race, from its grid to the next session, and reads it back."""
    from kartpos import laps, live
    event = {"id": "TESTEVNT-1234567", "n": "Test", "dt": "18-12-2026 00:00:00.000", "u": "timer@test",
             "t": {"n": "Test Track"}, "l": {"ct": "Test", "c": "Nowhere"}}
    # the first passage is the way from the grid to the line: a total time, 0 laps, no lap time
    karts = {"1": ["7", "TEST D.", [2.0, 61.0, 60.8, 60.0]], "2": ["12", "SECOND K.", [2.3, 60.5, 61.5, 61.0]],
             "3": ["30", "THIRD K.", [2.6, 70.0, 75.0]]}
    done = {i: [] for i in karts}               # passages so far
    passes = sorted((sum(k[2][:n + 1]), i) for i, k in karts.items() for n in range(len(k[2])))

    def table(sid, name, moving=True):
        order = sorted(karts, key=lambda i: (-len(done[i]), sum(done[i]), i)) if moving else list(karts)
        return {"id": sid, "rnNam": name, "gNam": "Final", "rnTp": 0, "l": [
            {"id": i, "no": karts[i][0], "nam": karts[i][1], "ls": max(0, len(done[i]) - 1) if moving else 0,
             "lsTm": laps.show(done[i][-1]) if moving and len(done[i]) > 1 else None,
             "tTm": laps.show(sum(done[i])) if moving and done[i] else None, "pos": str(order.index(i) + 1)}
            for i in karts]}
    script = [table("S1", "Race"), table("S1", "Race")]        # the grid, shown twice
    for n, (_, i) in enumerate(passes):
        done[i].append(karts[i][2][len(done[i])])
        script.append(table("S1", "Race"))
        if n == 3:
            script.append(OSError("the internet went away"))
    script.append(table("S2", "Race 2", moving=False))          # the next session: nobody drove
    calls = []

    def fake(path):
        if path.startswith("events?"):
            return {"LiveEvents": [event]}
        if not path.endswith("/active"):
            return event
        answer = script[min(len(calls), len(script) - 1)]
        calls.append(path)
        if isinstance(answer, Exception):
            raise answer
        return answer
    real, live._speedhive = live._speedhive, fake
    try:
        news = []
        rec = live.Recorder("https://speedhive.mylaps.com/livetiming/TESTEVNT-1234567",
                            lambda text, saved: news.append((text, saved)), folder=tmp / "speedhive", every=0.05)
        rec.start()
        began = time.time()
        while time.time() - began < 30 and not (news and news[-1][1]):
            time.sleep(0.2)
        rec.stop()
    finally:
        live._speedhive = real
    files = list((tmp / "speedhive").glob("*" + live.SUFFIX))
    say(f"speedhive recorded: {len(files)} file(s), last status: {news[-1][0] if news else 'none'}")
    assert len(files) == 1 and "Final Race" in files[0].name, files
    session = live.read(files[0])
    drivers = session.drivers()
    assert session.race and session.track == "Test Track" and session.lost, (session.kind, session.track, session.lost)
    assert [d["name"] for d in drivers] == ["TEST D.", "SECOND K.", "THIRD K."], drivers
    assert [d["laps"] for d in drivers] == [k[2][1:] for k in karts.values()], drivers
    places = [p.best for p in session.chart(0).places]
    assert places == [1, 2, 1, 1], places
    assert [p.best for p in session.chart(1).places] == [2, 1, 2, 2]
    say("speedhive read back: lap times and positions right")


def steps(tmp, say):
    import cv2
    import numpy as np

    from kartpos import chart, laps, line, overlay, project, system, timer_art, tower
    from kartpos.analyzer import Event, find_events, scan_video
    from kartpos.detector import MODEL, Detector
    project.FOLDER, laps.FOLDER = tmp / "projects", tmp / "projects" / "laps"

    say(f"font {system.DEFAULT_FONT}")
    assert system.DEFAULT_FONT.is_file() and len(system.fonts()) > 1

    video = tmp / "race.mp4"
    subprocess.run([overlay.FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=640x360:r=30:d=12",
                    "-pix_fmt", "yuv420p", str(video)], check=True, creationflags=overlay.NO_WINDOW)

    began = time.time()
    detector = Detector(MODEL)
    say(f"detector on the {detector.device}, ready in {time.time() - began:.1f} s")
    began, frame = time.time(), np.full((720, 1280, 3), 90, np.uint8)
    for _ in range(5):
        detector.scan(frame)
    say(f"one look takes {(time.time() - began) * 200:.0f} ms")
    samples = scan_video(video, detector)
    find_events(samples)
    say(f"video looked at {len(samples)} times")
    assert len(samples) > 10

    times, results = tmp / "Lap time records.pdf", tmp / "Results.pdf"
    _pdf(times, [x for name, t in LAPS.items() for x in (name, "Laps 1 2 3", " ".join(map(laps.show, t)))])
    _pdf(results, ["1 7 TEST DRIVER 3 1.000 1.000 0.900 0:02.900 60.00", "2 12 SECOND KART 3 0.500 1.000 1.000 1.000 0:03.000 59.00",
                   "3 30 THIRD KART 3 2.000 1.000 1.000 1.200 0:03.200 58.00",
                   "Penalties", "00:01 SECOND KART 5.000 Test"])
    drivers, result = laps.read_pdf(times), laps.read_results(results)
    assert [d["laps"] for d in drivers] == list(LAPS.values()) and laps.same_race(drivers, result)
    official = chart.exact(drivers, 0, result)
    assert official.places[-1].best == 2 and official.official["rank"] == 1 and official.official["penalties"]
    chart.solve(drivers, 0, 2, 1, steps=200)
    assert line.find(video, drivers[0]["laps"])
    say("PDFs read, positions worked out")

    _live(tmp, say)
    _speedhive(tmp, say)

    passages = [FIRST + t for t in laps.starts(drivers[0]["laps"])]
    sheet = {"pdf": str(times), "drivers": drivers, "driver": 0, "passages": passages, "results": result,
             "chart": {"for": [2, None, True], "order": official.order, "official": official.official,
                       "places": [[p.best, p.low, p.high, p.slack] for p in official.places]}}
    events = [Event(3.0, 1, 1.0, "L", "manual"), Event(6.0, -1, 1.0, "L", "manual")]
    positions = overlay.positions(2, events, 3)
    for name, write in (
            ("position", lambda f: overlay.export(f, overlay.Style(total=3), positions, 12.0, (30, 1), (1280, 720),
                                                  scene=tower.Scene(positions, sheet))),
            ("laptimer", lambda f: timer_art.export(f, overlay.Style(), timer_art.Timer(passages, drivers[0]["laps"]),
                                                    12.0, (30, 1), (1280, 720)))):
        file = tmp / f"{name}.mov"
        write(file)
        raw = subprocess.run([overlay.FFMPEG, "-v", "error", "-ss", "3.5", "-i", str(file), "-frames:v", "1", "-f", "rawvideo",
                              "-pix_fmt", "rgba", "-"], capture_output=True, creationflags=overlay.NO_WINDOW).stdout
        alpha = np.frombuffer(raw, np.uint8).reshape(720, 1280, 4)[..., 3]
        cap = cv2.VideoCapture(str(file))
        frames = cap.get(cv2.CAP_PROP_FRAME_COUNT)
        cap.release()
        say(f"{name} exported, {frames:.0f} frames, {(alpha > 0).mean():.1%} drawn")
        assert math.isclose(frames, 360, abs_tol=1) and 0.005 < (alpha > 0).mean() < 0.5

    import app
    import editor
    import laptimer
    import main

    def complain(title, text="", **_):
        raise AssertionError(f"{title}: {text}")
    for module in (app, editor, laptimer):
        module.messagebox.showerror = module.messagebox.showinfo = complain
    file = project.file_for(video)
    project.write(file, {"video": str(video), "events": events, "start": 2, "analyzed": True, "sheet": sheet, "names": True})
    failed, opened = [], []

    def press(window):
        """Click every choice, and see that a program of its own really starts."""
        window.update()
        for box in window.winfo_children():
            if box.bind("<Button-1>"):
                box.event_generate("<Button-1>", x=5, y=5)
        assert len(opened) == len(main.WINDOWS), "The buttons of the start window do nothing"

    real = main.start
    main.start = lambda *a: opened.append(real(*a))
    for name, make, use in (("start", main.Start, press),
                            ("position", app.App, lambda w: w.load(str(video))),
                            ("editor", editor.App, lambda w: w.load(str(video), str(file), "3")),
                            ("laptimer", laptimer.App, lambda w: (w.load(str(video)), w.load_pdf(str(times))))):
        window = make()
        window.report_callback_exception = lambda *e: failed.append("".join(traceback.format_exception(*e)))
        window.update()
        use(window)
        for _ in range(20):
            window.update()
            time.sleep(.05)
        say(f"{name} window opens, {window.winfo_width()}x{window.winfo_height()}")
        getattr(window, "_close", window.destroy)()
        assert not failed, failed[0]
    time.sleep(5)
    for (name, *_), program in zip(main.WINDOWS, opened):
        assert program.poll() is None, f"{name} stopped by itself with code {program.returncode}"
        program.terminate()
        program.wait()
    say("the buttons open all the apps")


def main(report=None):
    lines = []

    def say(text):
        lines.append(text)
        if sys.stdout:
            print(text, flush=True)
        if report:
            Path(report).write_text("\n".join(lines) + "\n", encoding="utf-8")
    try:
        with tempfile.TemporaryDirectory(prefix="kart_test_", ignore_cleanup_errors=True) as tmp:
            steps(Path(tmp), say)
        say("ALL GOOD")
        return 0
    except BaseException:
        say("FAILED\n" + traceback.format_exc())
        return 1
