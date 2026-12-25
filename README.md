# Nova DSO Tracker

A Flask-based web application for astrophotographers — track deep-sky objects, plan imaging sessions, and log your results.

**New in 7.6:** the [Sky view](#the-sky-view) — your night sky as a planetarium, drawn for your location, with your own horizon and all your objects in it. You see at a glance what you have already imaged, what you are working on and what is still waiting. Click an object to go straight to its chart or framing.

---

## Features

* **Sky View:** The night sky over your own horizon, with stars, constellations, the Milky Way, the Moon, the planets and all your objects. Markers show what you have already imaged.
* **Live Dashboard:** Altitude, azimuth, observable time and Moon separation for all your objects, updated every minute. Everything is calculated in your browser, so it is fast.
* **Filters and Saved Views:** Narrow down the list by any column, or show only pinned objects, active projects, or what you have (or have not) imaged yet.
* **Outlook and Imaging Opportunities:** The best upcoming nights for your targets, based on your horizon and your Moon limits.
* **Yearly Heatmap:** See at a glance in which weeks of the next 12 months a target is at its best.
* **Night Explorer (Inspiration Tab):** Browse tonight's targets as a picture gallery.
* **Solar System:** Planets and the Moon for your location, with an event calendar, a planetary imaging calculator and a seeing forecast.
* **Framing and Mosaics:** Frame a target with your own rig on real sky images, plan mosaics, and copy the plan to ASIAIR or N.I.N.A.
* **Projects with Target Hours:** Set a goal for each filter and see how many hours and subs are still missing.
* **Imaging Journal:** Log your sessions with equipment, conditions, photos and notes, and create PDF reports.
* **Usable Subs:** Record how many subs you kept, next to how many you took.
* **Log File Analysis:** Import logs from ASIAIR, PHD2 and N.I.N.A. to see guiding, autofocus curves and a timeline of your night.
* **Gallery:** A showcase of your session and project photos.
* **Rigs and Dithering:** Field of view, image scale and sampling for each of your rigs, with a suggested dither setting for your guide camera.
* **Object Library:** Add objects by name from SIMBAD, import ready-made catalogs, and merge duplicates.
* **Works Offline:** On your own computer, planning and logging work without internet. Sky images you have already viewed stay available.
* **Sync Between Computers (optional):** Keep, for example, your computer at home and your laptop at the telescope in step.
* **Mobile Companion:** Check targets, altitude charts and the outlook, and log sessions from your phone.
* **Six Languages, Light and Dark Theme:** English, German, French, Spanish, Japanese and Chinese Simplified.
* **Ask Nova AI (optional):** Lets an AI model of your choice rank tonight's targets.

## Technologies Used

* **Backend:** Python (Flask, SQLAlchemy, AstroPy, Ephem)
* **Database:** SQLite (schema changes applied via hand-written, idempotent patches)
* **Frontend:** HTML5, JavaScript, Aladin Lite
* **Integrations:** SIMBAD (Object data), Stellarium (Planetarium control)
* **AI (optional):** Anthropic, OpenAI, or Ollama for Ask Nova features

---

# Nova DSO Tracker - User Guide

### Purpose

Nova helps track Deep Sky Objects (DSOs) positions throughout the night for astrophotography or visual observations. It updates positions every minute, highlights the objects you have pinned, and shows visibility, moon illumination, and imaging windows in clear charts.

### Main Interface (The Dashboard)

When opening Nova, you see a list of DSOs sorted by default by their current altitude.

* **Highlights:** Pinned objects are highlighted.
* **Altitude Color Coding:** Altitudes above your altitude threshold appear in a blue badge.
* **Horizon Mask:** If you have defined a Horizon Mask and an object is behind it, the badge turns yellow in the light theme and paler in the dark theme. Point at a badge to see what it means.
* **Observable Window:** The "Observable" column shows how many minutes an object is above your altitude threshold and horizon mask while it is astronomically dark.
* **Quick View:** Click the 'i' icon next to an object's name to quickly see its inspiration image and altitude graph without leaving the dashboard.
* **Live Updates:** The table is recalculated in your browser every 60 seconds.
* **Header Icons:** The icons at the top of every page take you to the Dashboard, the Sky, the object switcher, the Solar System page and the Configuration.
* **Tabs:** Position, Properties, Outlook, Heatmap, Sky, Inspiration, Journal and Gallery. **Outlook** lists the best upcoming nights for your pinned objects and for projects that are In Planning or In Progress.

![Dashboard overview](docs/Screenshot_76_dashboard.jpg)

### The Sky View

The Sky view shows the night sky above your own horizon, with all your objects in it. It helps you to see what is well placed tonight, and what you have not imaged yet.

**Open it** with the Sky icon at the top of any page, or with the **Sky** tab on the dashboard.

* **Moving and Zooming:** Drag to look around and scroll to zoom. The buttons **N**, **E**, **S** and **W** turn the view in that direction, and **Whole sky** shows everything at once. The buttons on the right set the field of view. On a touchscreen, drag with one finger and pinch to zoom.
* **Your Horizon:** The solid line is the horizon. The dotted line is your [Horizon Mask](#configuration-and-object-management), and the lighter area below it is blocked by your trees, houses or hills. Without a mask, Nova draws your altitude threshold instead.
* **Three Markers:**
    * a filled circle: you have already imaged this object
    * a double ring: the object is pinned, or in a project that is In Planning or In Progress
    * a thin circle: not imaged yet

    An object can be both: a filled circle with a ring around it is imaged and still on your list. Large objects are drawn in their real size when you zoom in.
* **Time Slider:** Move the slider to see the sky at any time of the night, from sunset to sunrise. The marks below it show sunset, astronomical dusk, astronomical dawn and sunrise. During the night, **Now** brings you back to the current time.
* **Info Card:** Point at an object for a quick look, or click it to keep the card open. It shows the object's altitude, its usable time tonight and the hours you have already collected, with your own picture if there is one. **Open chart** takes you to the altitude chart, **Framing** to the Framing Assistant. For the Moon and the planets, the card opens the Solar System page.
* **Filters and Show:** The Sky follows the dashboard. If you filter the list, load a saved view or choose something in the **Show** menu, only these objects appear. *Example:* choose **Not imaged yet** to see only new targets.

To see the sky on another night, switch on **Simulation** in the bar at the top of the dashboard and pick a date.

![Sky view looking south, with an info card](docs/Screenshot_76_sky_south.jpg)
![The whole sky](docs/Screenshot_76_sky_whole.jpg)

### Ask Nova AI

Ask Nova is an optional AI assistant that ranks your visible objects to recommend the best targets for tonight. It considers altitude curves, transit times, moon phase and separation, and your equipment specs.

* **The Nova button** next to the dashboard tabs starts the ranking. Objects are re-sorted, with their rank in a new first column.
* **Getting the ranking back:** Nova remembers the ranking for the location and day while the browser tab is open. Click **Nova** again to bring it back at once, or **Re-ask** for a new one.
* **Inspiration Tab** also respects Nova rankings — when active, tiles are ordered by AI recommendation.
* **Notes and Summaries:** Let Nova write observation notes for a target, or a summary of a session in the journal form.

Ask Nova is disabled by default. To enable it, see [AI Configuration](#ai-configuration-optional).

![Screenshot 2026-03-28 at 13.57.23.jpg](docs/Screenshot%202026-03-28%20at%2013.57.23.jpg)
![Screenshot 2026-03-28 at 13.58.23.jpg](docs/Screenshot%202026-03-28%20at%2013.58.23.jpg)

### Solar System

Click the planet icon at the top of any page to open the Solar System page. Everything on it is calculated in your browser for the selected location.

* **Bodies:** Mercury to Neptune and the Moon, with current altitude and azimuth, rise, transit and set, tonight's maximum altitude, magnitude, apparent diameter, illumination and elongation. Click a body to see its altitude chart for tonight, a month or a year.
* **Calendar:** Upcoming oppositions, greatest elongations, planet–planet and Moon–planet conjunctions, Venus brilliancy and dichotomy, lunar X and V, Jupiter double shadow transits and Iapetus elongations. Hover a Mars opposition to see its date of closest approach. Filter by body or event type, or hide events that are not visible from your location.
* **Planetary Calculator:** Pick a telescope, camera and Barlow from your equipment to see the disc size in pixels, whether your focal ratio matches the camera, how much detail to expect, the rotation limit for a single video, and a sensor preview with a suggested ROI (or mosaic panel count for the Moon).
* **Seeing Forecast:** A seeing outlook for tonight and the next four nights, derived from the jet stream over your location.
* **Moon detail:** Colongitude, libration and illumination, with the craters and maria on the terminator tonight.
* **Jupiter detail:** Galilean moon positions, Great Red Spot transit time and central meridian, tonight's satellite and shadow transits, and shadow transits over the coming nights.
* **Mars detail:** Central meridian, the best time tonight, and the surface features on the disc.
* **Saturn detail:** Ring tilt and whether the rings are opening or closing, and the positions of Titan, Iapetus and the inner moons.
* **Venus and Mercury:** Phase cards showing the disc at tonight's phase and when it is worth looking.

Detail diagrams can be flipped to match a diagonal or Newtonian view.

![Solar System — bodies](docs/Screenshot_71_solar_bodies.jpg)
![Solar System — calendar](docs/Screenshot_71_solar_calendar.jpg)
![Planetary calculator and seeing forecast](docs/Screenshot_71_solar_calculator.jpg)
![Moon detail](docs/Screenshot_71_solar_moon.jpg)
![Jupiter detail](docs/Screenshot_71_solar_jupiter.jpg)
![Mars detail](docs/Screenshot_71_solar_mars.jpg)
![Saturn detail](docs/Screenshot_71_solar_saturn.jpg)

### Multi-Language Support

Nova is available in 6 languages. Use the language selector in the header to switch at any time — Nova remembers your choice.

| Language | Status                                       |
|---|----------------------------------------------|
| English | Original                                     |
| German | Machine-translated, community review welcome   |
| French | Machine-translated, community review welcome |
| Spanish | Machine-translated, community review welcome |
| Japanese | Machine-translated, community review welcome |
| Chinese Simplified | Machine-translated, community review welcome |

![Screenshot 2026-03-08 at 10.26.56.jpg](docs/Screenshot%202026-03-08%20at%2010.26.56.jpg)

### Mobile Companion

Nova includes a mobile-first interface for essential planning on the go. Access it at `/m/up_now` on your instance.

* **Up Now:** Your objects with their current altitude, direction, maximum altitude and observable time. Search, sort, or filter them by altitude, duration, Moon separation, type and constellation.
* **Outlook:** The best upcoming nights for your pinned objects and active projects. Tap one to open it.
* **Object Detail:** Altitude chart, Moon separation, notes and imaging opportunities.
* **Framing:** Shows the coordinates of the framing you saved on your computer, and your mosaic plan, ready to copy.
* **Journal:** Create new session entries from your phone.
* **Add Object:** Add new objects to your library directly from your phone.

Your phone must be able to reach the computer that runs Nova. If you use Docker Compose, see the note in the [setup guide](#docker-compose-recommended).

### Sorting, Filtering, and Saved Views

* **Sorting:** Click column headers to sort. A second click reverses the order.
* **Filtering:** Each column has a search box. You can use operators like `>` (greater than), `<` (less than), or `!` (exclude).
    * *Example:* Type `>45` in the Altitude column to see only objects currently high in the sky.
    * *Example:* Type `Galaxy` in the Type column.
* **Saved Views:** Save a specific combination of filters and sort orders.
    1. Set up your filters (e.g., "Nebulae", "Altitude > 30").
    2. Click the **+** button next to **Saved Views** and give the view a name (e.g., "Good Nebulae").
    3. Choose it from the list whenever you need it. The **−** button deletes the selected view.
    4. **Sharing:** If several people use your Nova server, you can share a view with them.
* **Show Menu:** The menu next to it limits the list to **Pinned**, **Active projects**, **In Planning**, **In Progress**, **Already imaged** or **Not imaged yet**. It works on the Position, Properties, Outlook, Heatmap, Sky and Inspiration tabs.
* **Remove Filter:** Clears all filters and sets the Show menu back to **All objects**.

### Visual Discovery: The Inspiration Tab (Night Explorer)

The Inspiration Tab offers a visual way to browse potential targets. Instead of a data table, this view shows good targets for tonight as tiles. If you filter the list, you see every match.

* **Smart Sorting:** The grid follows the dashboard's current sort order (altitude by default, or Nova Rank when Ask Nova is active).
* **Pagination:** Tiles are displayed 20 per page with prev/next controls; clearing the dashboard filters or changing the view resets to the first page.
* **Imagery:** Tiles display survey images (DSS2) by default. If an object has its own image, from a catalog or added by you, that one is shown.
* **Quick Info:** Each tile shows the object's type, its maximum altitude and how long it is observable. Click a tile for a summary and a link to the full charts.

![Inspiration tab](docs/Screenshot%202026-02-27%20at%2014.08.21.jpg)
![Inspiration detail](docs/Screenshot%202026-02-27%20at%2014.08.35.jpg)

### Your Results: The Gallery Tab

The Gallery tab on the dashboard is a showcase of your own astrophotos — every photo you have attached to a journal session or a project.

* **Project and Session Tiles:** Project tiles show the target, the rig(s) used, the project name and its total integration time. Session tiles show the filter, integration time and date.
* **Newest First:** Projects and sessions are merged into one grid, sorted by date.
* **Click Through:** Click a tile to open that project or session in the journal.
* **Thumbnails:** Nova creates a small thumbnail for every uploaded image, so the grid loads quickly. Images uploaded before thumbnails existed get one automatically the first time the Gallery shows them.

![Gallery tab](docs/Screenshot_71_gallery.jpg)

### Long-Term Planning: The Yearly Heatmap

The Yearly Heatmap visualizes target visibility over the next 12 months.

* **Waterfall Visualization:** The stronger the teal, the better the week: darker in the light theme, brighter in the dark theme. Pale vertical bands are the weeks around full moon. Click a cell to open that date.
* **Integrated Filtering:** Apply your Saved Views directly to the heatmap to narrow down targets.
* **Show Menu:** Limits the heatmap, for example to your pinned objects or your active projects.

![Yearly heatmap](docs/Screenshot%202026-02-27%20at%2014.09.32.jpg)

### Projects & Imaging Journal

The Journal is a full **Project Management System**.

![Journal overview](docs/Screenshot_71_journal.jpg)

1. **Projects:** A Project groups multiple imaging sessions toward a single goal (e.g., "Mosaic of M31" or "HaOIII data for Helix").

    * **Dedicated Project Pages:** Each project has its own overview with its total time and rich text notes for goals, framing, and processing.
    * **Status:** Track if a project is `In Planning`, `In Progress`, `On Hold`, `Completed`, or `Abandoned`.
    * **Integration:** Nova automatically sums the exposure time from all linked sessions.
    * **Project Plan:** Set target hours for each filter, see [below](#project-plan-with-target-hours).

![Project detail](docs/Screenshot%202026-02-27%20at%2014.10.16.jpg)

2. **Planning Mode ("New Project"):** Create a project before you have data to plan targets ahead of time. Projects without sessions still appear in the Journal table and the object switcher.

![New project](docs/Screenshot%202026-02-27%20at%2014.10.39.jpg)

3. **Rig Snapshots:** When you add a session, Nova records a snapshot of your rig's metrics. If you change your telescope configuration later, the history of old sessions remains accurate. Rigs you no longer use can be marked **inactive**: they stay in your list and in old sessions, but are no longer offered for new ones.

    * **Session Form:** Sessions are edited in four tabs — Overview, Equipment & Acquisition, Calibration & Outcome, and Logs & Files — with Save, Save Draft and Cancel always in view.
    * **Guiding Quality Rating:** Your guiding RMS is rated Excellent, Good, Acceptable, Borderline or Unusable based on the image scale of the rig you used. The rating appears in the session summary and report, and the Logs > Guiding tab charts your RMS against these limits.

4. **Guide Optics & Dither Recommendations:** Configure guiding equipment (OAG or guide scope + guide camera) per rig. When set up, dither recommendations appear on rig cards and in the journal form, showing suggested dither pixel values based on your guide camera pixel scale. A rig info modal (ⓘ button in the journal form) shows full computed specs including FL, f-ratio, image scale, FOV, and dither guidance.

![Screenshot 2026-03-08 at 10.28.26.jpg](docs/Screenshot%202026-03-08%20at%2010.28.26.jpg)

5. **Custom Mono Filters:** Define custom mono filters for filter wheels or manual changes. Track exposure data per session with full YAML export/import support.

6. **Object Switcher:** Jump to another object that has sessions or a project, with the list icon at the top of any page or **Switch Object** in the journal. You can search it and filter it by project status.

7. **Reports:** Generate PDF reports for a specific night (Session Report) or a full target summary (Project Report).

8. **Log File Import & Analysis:** Upload and analyze log files from ASIAIR, PHD2, and N.I.N.A.

    * **ASIAIR Logs:** Capture counts, exposure times, filter usage, and dithering data.
    * **PHD2 Logs:** Guiding RMS, corrections, and drift analysis.
    * **N.I.N.A. Logs:** Full session swimlane (equipment startup, guiding, imaging, platesolving, flats), autofocus analysis with V-curve plots, and error tracking.

![Screenshot 2026-03-28 at 14.01.14.jpg](docs/Screenshot%202026-03-28%20at%2014.01.14.jpg)
![Screenshot 2026-03-28 at 14.02.25.jpg](docs/Screenshot%202026-03-28%20at%2014.02.25.jpg)
![Reports](docs/Screenshot%202026-02-27%20at%2014.11.42.jpg)
![Log file import](docs/Screenshot%202026-02-27%20at%2014.12.11.jpg)

9. **Multi-Project Sessions:** A session can be linked to several projects at once via the "Link to Project" checkboxes in the session form (creating a new project inline still works). In the journal sidebar, sessions appear under every linked project in collapsible groups — the group containing your most recent session is expanded by default.

10. **Session Status Column:** The journal's session table has a sortable and filterable Status column showing the status of each session's linked project.

### Project Plan with Target Hours

A project plan is optional. It answers the question "how much more do I need?"

1. Open a project in the journal, click **Edit Project** and enter the hours you want for each filter. Leave a filter empty if you have no target for it.
2. If you use a filter with a colour camera, such as L-Extreme, click **+ Add filter** and enter its name.
3. Save. The project overview now shows a bar for each filter with the time you have, your target and what is still to go. Finished filters turn green. The total in percent only counts time up to each target, so extra time on one filter doesn't hide what is missing on another.

Nova also tells you how many subs are left, based on the exposure time you last used with that filter, for example "2h to go · 24 × 300s". The plan is part of the printed project report too.

**Usable Subs:** Not every sub makes it into the stack. In a session, enter under **Usable** how many subs you kept for each filter. The plan then counts only these. If you leave it empty, all subs count. Your captured time stays as it was.

![Project plan with target hours](docs/Screenshot_76_project_plan.jpg)

### Detailed Object Information

Clicking a DSO in the main list opens the Detailed View.

* **Altitude Graphs:** Shows the object's path for the current night, with day, month and year views.
* **Weather:** The day chart shows cloud cover and seeing as icons along the top; hover a block for details.
* **Location Selector:** Switch the observing location in the bar at the top of the page.
* **Moon Separation:** Displays angular separation from the moon on the main graph.
* **Rig Data Tab:** Shows how the object fits each of your active rigs.
* **Object Info Tab:** Shows the image and description of the target, from a catalog or added by you under Manage Objects.
* **Imaging Opportunities:** The **Opportunities** tab lists the best dates, based on your horizon and Moon limits.
* **AI Observation Notes:** With Ask Nova enabled, let it write notes about the target.

![Object detail](docs/Screenshot_71_graph.jpg)

### Framing Assistant

The Framing Assistant is the **Framing** tab of every object. The sky fills the page, and all controls are in one panel next to it. You need at least one rig, see [Configuration](#configuration-and-object-management).

1. **Choose your rig.** The frame shows exactly what your sensor sees. If you change the rig, the frame stays where it is.
2. **Compose.** Drag the sky to move the frame, and set the rotation. **Recenter to object** takes you back.
3. **Pick the sky image.** Choose a survey, blend in a second one (for example H-alpha), and adjust brightness and contrast.
4. **Plan a mosaic** if the target is too big: set columns, rows and overlap.
5. **Save Framing** keeps it for your next visit.

* **Result:** RA, Dec and angle of your frame, ready to copy. The coordinates are in JNow, to match your mount.
* **Exporting Plans:** **Copy Plan (CSV)** copies your plan for ASIAIR (Plan → Import) or N.I.N.A. (Sequencer).
* **Scan Frame:** Finds other objects in your frame, including dark and reflection nebulae. It needs internet, and a rig with a field of view of up to 8°.
* **New Target:** Turns the frame in front of you into a new object in your library. Just type a name.
* **Offline View:** Shows the sky from the images Nova has already stored. If your internet connection drops, Nova switches to it by itself. Only fields you have looked at before are available, so visit your targets once at home before you leave for a dark site.

![Framing Assistant](docs/Screenshot_76_framing.jpg)

### Using Nova Offline

If Nova runs on your own computer, most of it works without internet: the dashboard, the Sky view, charts, the heatmap, the Solar System page, the journal and log analysis.

You need internet for the weather and seeing forecasts, adding objects from SIMBAD, catalog downloads, Scan Frame, sky images you have not viewed before, catalog pictures from other websites, and Ask Nova (unless you use a local AI model).

Viewed sky images use up to 2 GB of disk space by default. You can change the limit or clear them in **Configuration → General → Offline sky storage**.

### Sync Between Computers

Sync is optional. If you use Nova on one computer only, you can skip this section.

Sync keeps two or more Nova installations in step, for example the computer at home and the laptop at your telescope. It covers your objects, locations, rigs, projects, sessions, saved views and framings, with photos and log files. You can image without internet and sync when you are back online.

One Nova is the **server**, and the others connect to it. The server can be your account on [app.nova-tracker.com](https://app.nova-tracker.com) or a Nova of your own that the other computers can reach.

**Every computer needs the same Nova version.** Update the server first, then the others. Different versions may still connect, but some data can then be left out.

**Set it up:**

1. **Fill the server.** If your data is only on your own computer so far, export it there with **Configuration → Download** and load the files on the server with **Configuration → Import**. An empty server refuses the first download.
2. **Create a token.** On the server, open **Configuration → Sync**, enter a label and click **Create Token**. Copy it right away, because it is shown only once. Every computer needs its own token.
3. **Connect.** On the other computer, open **Configuration → Sync**, enter the **Server URL** and the **Sync token**, and click **Connect**.
4. **Download from server.** This first step **replaces all data on this computer** with the data from the server. If there is data already, Nova asks you to type REPLACE.

**From then on**, click **Sync now** whenever you want to sync. It doesn't run by itself. Nova first shows a summary of what goes up and what comes down. Nothing changes until you click **Apply**.

* **Changed on Both Sides:** If you edited the same entry on two computers, the newer change wins, and the summary shows it. Sync before you switch to another computer to avoid this.
* **Backups:** Nova backs up the data on this computer before every download and sync, and keeps the last five backups in `instance/backups/sync/`.
* **Stopping:** **Disconnect** ends the connection and deletes no data. On the server, **Revoke** makes a token invalid.

### Configuration and Object Management

The Configuration page manages your library of objects, locations, and equipment.

* **Locations:** Manage observing sites and define **Horizon Masks** (a list of azimuth and altitude points that blocks out trees, houses or hills). You can type the points or import a Stellarium horizon file with **Import .hzn**.
* **Objects:**
    * **Smart Add:** Type a name and click **Search**. Nova checks your library first, then SIMBAD, and shows you which object SIMBAD found before you save it.
    * **Import Catalog:** Download curated lists (Messier, Caldwell, etc.) from the Nova catalog server. Your own values are not overwritten: if they differ from the catalog, you choose which to keep.
    * **Range Filters:** Filter by Magnitude and Size using expressions like `>5 <30` or `<15`.
* **Rigs:** Define your telescopes, cameras and reducers, and combine them. Accurate data here is required for the Framing Assistant, Rig Snapshots, and dither recommendations.
* **Theme:** Choose Light, Dark, or Follow System. Nova remembers your choice.
* **Backup:** **Download** saves your configuration, journal, rigs and journal photos as files, and **Import** loads them again. An import replaces the data you have, so make a backup first.

![Configuration page](docs/Screenshot%202026-02-27%20at%2014.40.01.jpg)
![Configuration detail](docs/Screenshot%202026-02-27%20at%2014.19.39.jpg)

**Manage Objects:**

* **Filtering:** Filter by ID, Name, Type, or Source. Use range expressions for Magnitude (`>5 <30`) and Size. The Status filter includes a **Pinned** option to show only your pinned objects.
* **Bulk Actions:** Enable or disable multiple objects at once. Disabled objects remain in your database but are excluded from calculations and the dashboard.
* **Fetch Details:** Fills in missing details such as magnitude and size from online databases. Values you already have are never overwritten.
* **Inspiration Content:** Add your own image (upload or web address), credit, and description for any object.

![Manage objects](docs/Screenshot%202026-02-27%20at%2014.20.18.jpg)

**Duplicate Manager:** Scan your library for objects within 2.5 arcminutes of each other. Choose which entry to keep — Nova automatically migrates all journal entries and projects before deleting the duplicate. If two entries are genuinely different objects, choose **Ignore, keep both** and the pair won't be reported again.

![Duplicate manager](docs/Screenshot%202026-02-27%20at%2014.20.28.jpg)

---

# Nova DSO Tracker — Setup Guide

### Desktop App for the Mac (Easiest)

If you have a Mac with Apple Silicon (M1 or later) and macOS 14 or later, use the desktop app. It has everything built in, so you need neither Docker nor Python. **[Download the latest version](https://github.com/mrantonSG/nova-desktop-releases/releases/latest)** (the `.dmg` file), open it and drag Nova into your Applications folder. The release page tells you which Nova version is included.

On Intel Macs, Windows and Linux, install Nova with Docker as described below, or use the browser version at [app.nova-tracker.com](https://app.nova-tracker.com) without installing anything.

### Installing with Docker

This video shows the installation:

[![Watch the video](https://img.youtube.com/vi/CF__VZEtH_I/0.jpg)](https://youtu.be/CF__VZEtH_I)

### Docker Image

A pre-built Docker image is available on Docker Hub:

[![Docker Pulls](https://img.shields.io/docker/pulls/mrantonsg/nova-dso-tracker.svg)](https://hub.docker.com/r/mrantonsg/nova-dso-tracker)

**[View on Docker Hub: mrantonsg/nova-dso-tracker](https://hub.docker.com/r/mrantonsg/nova-dso-tracker)**

### Docker Compose (Recommended)

Save [docker-compose.yml](docker-compose.yml) from this repository in an empty folder, open a terminal in that folder and run:

```bash
docker compose up -d
```

Then open `http://localhost:5001` in your browser. Your data is stored in the folder `nova_data` next to the file.

By default, Nova can only be opened on the same computer. To reach it from your phone or another computer in your network, change `"127.0.0.1:5001:5001"` to `"5001:5001"` in the file and run the command again. Nova has no login in single-user mode, so only do this in a network you trust.

This uses the official published image. For local development, clone the repository and use:

```bash
docker compose -f docker-compose-dev.yml up -d
```

### Manual Docker Installation

1. **Pull the image:**
```bash
docker pull mrantonsg/nova-dso-tracker
```

2. **Run the container:**
```bash
docker run -d \
  -p 5001:5001 \
  -v nova_data:/app/instance \
  --name nova \
  mrantonsg/nova-dso-tracker
```

### Manual Python Installation

Use Python 3.13, the version used by the Docker image.

1. **Clone the repository:**
```bash
git clone https://github.com/mrantonSG/nova_DSO_tracker.git
cd nova_DSO_tracker
```

2. **Create a virtual environment:**
```bash
python3 -m venv venv
source venv/bin/activate
```

3. **Install dependencies:**
```bash
pip install -r requirements.txt
```

4. **Run the application:**
```bash
python nova.py
```

Access the application at `http://localhost:5001`.

### The Settings File

The optional settings below go into a file named `.env`. Nova creates it on the first start. You find it in `instance/.env` (manual installation), `nova_data/.env` (Docker Compose) or `~/nova/instance/.env` (Mac desktop app). Restart Nova after changing it.

---

### AI Configuration (Optional)

Ask Nova is disabled by default. To enable it, add the following to your `.env` file:

```bash
# AI provider: anthropic, openai, openai-compatible, or ollama
AI_PROVIDER=anthropic

# API key for your provider (leave empty to keep AI disabled)
# Ollama needs no key, but this must not be empty: enter any word
AI_API_KEY=sk-ant-...

# Model name (must match your provider)
#   Anthropic: claude-sonnet-4-6, claude-haiku-4-5-20251001
#   OpenAI:    gpt-4o, gpt-4o-mini
#   Ollama:    llama3, mistral, qwen2.5
AI_MODEL=claude-sonnet-4-6

# Base URL — required for openai-compatible and ollama, ignored otherwise
#   Ollama (local):  http://localhost:11434
#   MiniMax:         https://api.minimax.io/v1
AI_BASE_URL=

# Who can use AI features: 'all', or comma-separated usernames
AI_ALLOWED_USERS=all
```

**Provider notes:**
- **Anthropic** — good ranking quality, no base URL needed.
- **OpenAI** — works out of the box, no base URL needed.
- **OpenAI-compatible** — for Z.AI, MiniMax, or any custom endpoint. Requires `AI_BASE_URL`.
- **Ollama** — free, runs locally. Requires `AI_BASE_URL` (usually `http://localhost:11434`). You need no real API key, but set `AI_API_KEY` to any word, for example `ollama`. Otherwise AI stays off.

In multi-user mode, set `AI_ALLOWED_USERS` to specific usernames to restrict access. Leave `AI_API_KEY` or `AI_ALLOWED_USERS` empty to hide all AI UI completely.

### Update Check (Optional)

Once a day, Nova asks GitHub for the latest release and shows a "Latest version" link next to the version number in the header when a newer one exists. To turn this off (no request to GitHub, no notice), add to your `.env` file:

```bash
NOVA_DISABLE_UPDATE_CHECK=1
```

With Docker, you can pass it to the container instead: `docker run -e NOVA_DISABLE_UPDATE_CHECK=1 ...`. Only the exact value `1` turns the check off; leave it unset to keep the default behavior.

### User Modes

Nova supports two modes, configured in the `.env` file:

* **Single-user mode (Default):** No login required. The app assumes one user and bypasses authentication.
* **Multi-user mode (optional):** Ideal for hosting on a shared or public server. Requires login.
    * To enable, set `SINGLE_USER_MODE=False` in your `.env` file.
    * On the first start, Nova creates the admin account (`USER_ADMIN_USERNAME`, default `admin`). Set `USER_ADMIN_PASSWORD` in `.env` to choose its password; otherwise a random password is generated and printed once to the server log.
    * Visitors who are not logged in are sent to the login page. Guest mode is available at `/guest`.

### User Management (Multi-User Mode)

**Web Admin Panel:**

When logged in as `admin`, a **Users** link appears in the header. The admin panel at `/admin/users` allows you to:

* Create new user accounts
* **Deactivate** a user to pause the account: they can no longer log in, but all of their data is kept, and **Activate** restores access
* Reset passwords
* **Delete** a user to remove them permanently: the login **and all of their data** (objects, projects, journal sessions, photos and log files) are deleted and cannot be recovered

Admin accounts cannot be deactivated or deleted.

![Screenshot 2026-03-08 at 10.30.40.jpg](docs/Screenshot%202026-03-08%20at%2010.30.40.jpg)

**CLI Commands:**

All commands are interactive and prompt for input. They are only available in multi-user mode. Run them from the Nova folder and pass `--app nova` so Flask can find the application:

```bash
# Manual installation (with the virtual environment activated)
flask --app nova add-user

# Docker Compose
docker compose exec nova flask --app nova add-user

# Plain Docker (container named nova)
docker exec -it nova flask --app nova add-user
```

| Command | Description |
|---|---|
| `flask --app nova init-db` | Create the user tables if missing (not needed on a new install — Nova creates tables and the admin on first start) |
| `flask --app nova add-user` | Create a new user account |
| `flask --app nova rename-user` | Rename an existing user |
| `flask --app nova change-password` | Change a user's password |
| `flask --app nova delete-user` | Delete a user account and all of their data |
| `flask --app nova purge-orphaned-users` | Remove leftover data of users whose login was deleted by an older version |

---

### License

Nova DSO Tracker is licensed under the Apache 2.0 License **with the Commons Clause**.
Free for personal, educational, and non-commercial use only. Commercial use requires explicit written permission from the author.

### Credits

The sky map in the Sky view is built from these sources. The contents were selected, rounded and re-packed for Nova.

* **Stars, star names, constellation names and lines:** [d3-celestial](https://github.com/ofrohn/d3-celestial) by Olaf Frohn, BSD 3-Clause License.
* **Star positions, magnitudes and colours:** XHIP: An Extended Hipparcos Compilation, Anderson E., Francis C. (2012), CDS/VizieR catalogue V/137D.
* **Constellation lines:** International Astronomical Union (IAU) and Sky & Telescope, [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/), modified by Olaf Frohn.
* **Milky Way:** [Deep Star Maps 2020](https://svs.gsfc.nasa.gov/4851), NASA/Goddard Space Flight Center Scientific Visualization Studio. Gaia DR2: ESA/Gaia/DPAC.

The full license texts are in [static/data/sky_data.LICENSE](static/data/sky_data.LICENSE).
