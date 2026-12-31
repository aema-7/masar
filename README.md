# Masar (مسار)

Campus buses that go where riders ask, instead of following a fixed loop.

Riders pick two stops on their phone. The system chooses the best bus, updates its route, and shows the rider when it will arrive. The prototype is set up for Qatar University's men's and women's shuttle networks, using the published route maps.

## What it does

| Screen | Address | What it is for |
|---|---|---|
| Rider | `/` | See the wait and ride time, request a bus, track it, cancel |
| Driver | `/driver` | Next stop, who to pick up, check riders in by code, share GPS |
| Control room | `/control` | Every bus and queue live, simulated riders, fixed lines vs on request |

In simulation, with about 300 riders an hour, the average men's bus trip (wait plus ride) took about 18 minutes with 15 buses on fixed lines and about 9 minutes with 10 buses on request, using OpenStreetMap roads. The gain was smaller at class-change rush and on the women's service. I did not have real data, so the number of riders is an estimate based on seeing about 5-6 students per bus at a time. The fleet size is a lower-end estimate, and the 20 km/h speed and 25 seats per bus are assumptions.

## What you need

| | Needed? | Notes |
|---|---|---|
| Python 3.10+ | Yes | The packages are in `requirements.txt` |
| A computer or server to run it on | Yes | The app has a Python backend, so GitHub Pages or other static hosting will not work |
| Google Maps API keys | Optional | OpenStreetMap is used if there are none |
| An https address | For GPS on phones | Browsers only share location over https |

## Run it on your computer

Windows (Git Bash):

```
py -3 -m venv .venv
source .venv/Scripts/activate
python -m pip install -r requirements.txt
python run.py
```

Mac or Linux:

```
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python run.py
```

Open http://localhost:8000. The driver and control PINs are printed in the terminal.

To open it from a phone on the same Wi-Fi, run `python run.py --host 0.0.0.0` and go to `http://<your computer's IP>:8000`.

## Settings

Everything is optional. Copy `.env.example` to `.env` and edit it.

| Setting | Default | Meaning |
|---|---|---|
| `DRIVER_PIN`, `CONTROL_PIN` | random | PINs for the two staff screens |
| `ROUTING` | `auto` | `auto`, `google`, `osrm` (OpenStreetMap) or `campus` (built-in) |
| `GOOGLE_ROUTES_KEY` | none | Server key for travel times and routes |
| `GOOGLE_MAPS_BROWSER_KEY` | none | Browser key for showing the map |
| `GOOGLE_TRAFFIC` | `0` | `1` uses live traffic, billed at a higher rate |
| `GOOGLE_REFRESH_MINUTES` | `0` | How often to refresh Google travel times; `0` is only at startup |
| `OSRM_URL` | public server | Address of your own OSRM server |
| `DEMO` | `1` | `0` turns off simulation, so only buses with a signed-in driver get trips |

The public OpenStreetMap routing server is for light use only. Host your own OSRM server for a real service.

## Run it on a server

```
docker build -t masar .
docker run -d -p 8000:8000 --env-file .env -v masar-data:/app/data masar
```

- Create `.env` first (copying `.env.example` is enough). Random PINs appear in `docker logs`.
- Keep the data volume: it holds the trip database.
- Put it behind a proxy that provides https, such as Caddy or nginx, and set `FORWARDED_ALLOW_IPS` to the proxy's address in the container's environment. Otherwise everyone shares one limit on requests and PIN attempts.
- Run **one** copy only. Live bus positions are kept in memory.

## How it works

The maps service only supplies roads and travel times between stops. Choosing the bus and the order of stops is done by this project.

For each request, the dispatcher tries the new pickup and drop-off in every position of every bus's plan and keeps the cheapest. Cost is everyone's arrival time added up, plus a heavy penalty for waits over 10 minutes, so that nobody at a remote stop is skipped repeatedly. Every 15 seconds it checks whether someone still waiting would be better off on another bus.

| File | Job |
|---|---|
| `masar/dispatch.py` | Chooses the bus and the order of stops |
| `masar/routing.py` | Travel times from Google, OpenStreetMap or the campus map |
| `masar/fleet.py`, `masar/engine.py` | One bus, and the live system |
| `masar/compare.py` | Runs the same riders through fixed lines and on-request buses |
| `masar/main.py` | Web API (FastAPI) |
| `masar/store.py` | Saves trips in SQLite |
| `static/` | The three screens |
| `network.json` | Stops, roads and lines; edit it to fix a stop or use another campus |

Run the tests with `python -m pytest`.

## Limits

- **Stop positions** were traced from the campus map and can be off by about 30 m.
- **Google Maps** support has been tested with simulated replies, not yet with live keys.
- **Accounts:** riders are anonymous and drivers share one PIN. A real service needs university sign-in, a login per driver and a privacy notice.
- **Restarts:** waiting riders go back in the queue, but trips already under way are closed.

NOTE: This is an independent prototype made for a contest, not an official Qatar University service.
