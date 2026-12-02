# Kodo

Kodo is a data structures and algorithms (DSA) tracer for students. Paste Python code, pick a data structure, and Kodo runs it line by line. You can then replay the trace step by step and watch the variables, the printed output and the data structure change as each line runs.

Built with Django on Supabase Postgres as an individual university final project.

## Features

### Tracer
- **Line-by-line trace.** Every executed line is saved as a step, with the local variables after that line ran and anything `print()` wrote during it.
- **Data structure visualizer.** Supported structures:
  - **Arrays**: Python lists, drawn as indexed cells.
  - **Linked lists**: any node class with a `next` / `nxt` / `link` pointer, including nodes held inside a wrapper class (`head`, `tail`).
  - **Stacks**: lists or linked nodes (`top`).
  - **Queues**: `list`, `collections.deque`, `queue.Queue` / `LifoQueue` / `PriorityQueue`, or linked nodes (`front`, `rear`).
  - **Binary search trees**: any node with `left` and `right`, laid out by in-order position, with the search path, visited nodes and BST-order violations highlighted.
  - Several structures in one program are drawn side by side.
- **Data structure picker and starter templates.** Pick a structure before tracing and Kodo fills the editor with a starter (for example a `BST` class with insert, search and traversals). Starters come with a driver script that calls them, so the trace shows something useful straight away.
- **Playback.** Play, pause, step forward and back, restart, and speeds from 0.25× to 3×.
- **Step animations.** Values slide, fade and flash between steps. Can be switched off, and follows the browser's reduced-motion setting.
- **Resizable split pane.** Drag the divider between the code and the visualizer (or use the arrow keys on it). Double-click or press Enter to reset.
- **Big-O practice.** Before tracing you can guess the time and space complexity. Kodo estimates both from the structure of your code (loops, recursion, allocations, calls to your own functions) and shows whether your guess matched, with a short reason.
- **History and saved sessions.** Every trace is kept. Save the ones you want to find again.

### Account and social
- **Accounts** with Django's built-in authentication (register, log in, change username, email or password, delete account).
- **Dashboard** with trace counts, Big-O accuracy, traces per data structure, recent traces and saved sessions.
- **Profiles** with an avatar, favorite data structure and activity stats. Public read-only profiles live at `/u/<username>/`.
- **Avatar storage** in a Supabase Storage bucket, or in local `media/` when Supabase isn't configured.
- **Connections.** Find other users, send connection requests, and accept, decline, cancel or remove them.

### Look and feel
- **Themes.** 14 site themes, with Kodo Classic Dark as the default. Includes Catppuccin (Mocha, Macchiato, Frappé, Latte), Dracula, Tokyo Night, Nord, One Dark Pro, Ayu, GitHub Light, Sakura and Kodo Classic Light.
- **Code editor themes.** 25 code box themes, picked separately from the site theme or left to match it.
- **Landing page** with a live demo that replays a real Kodo trace of a linear search.
- Works on phone-sized screens.

## Tracer safety

The tracer runs student code with `exec()`, so it is guarded in layers:

1. **Code check** (`apps/tracer/engine.py`, `check_source()`). Before anything runs, the code is parsed and rejected if it reaches for Python internals, such as dunder attributes (`__class__`, `__globals__`, `__subclasses__`), frame and generator internals, or `.format` / `.format_map`.
2. **Restricted builtins and modules.** No `open`, `eval`, `getattr` or `type`. Only curated copies of `math`, `collections` and `queue` can be imported.
3. **Limits.** At most 500 steps, 3 seconds, 10,000 characters of output and 20,000 characters of source per trace.
4. **Child process** (`apps/tracer/sandbox.py`, `sandbox_runner.py`). Every trace runs in a separate `python -I` process with no environment variables, so no database password or keys. On Linux it also gets a 512 MB memory cap, 8 s of CPU, and no file writes or new processes. The child is killed after 8 seconds, and at most 2 run at once per server process.
5. **Throttle.** At most 10 traces per user per minute.

## Tech stack

| Part | Used |
|---|---|
| Backend | Django 6.1, Python 3.14 |
| Database | Supabase Postgres (`psycopg2`) |
| Auth | Django's built-in auth (not Supabase Auth) |
| File storage | Supabase Storage via its REST API (no extra SDK) |
| Frontend | Django templates, per-page CSS, plain JavaScript |
| Config | `python-decouple` reading `.env` |
| Hosting | Vercel |

## Project structure

```
kodo/
├── apps/
│   ├── landing/        # landing page and live demo
│   ├── login/          # log in / log out
│   ├── register/       # sign up
│   ├── dashboard/      # personal stats and recent traces
│   ├── tracer/         # editor, trace engine, sandbox, Big-O estimator, history
│   │   ├── engine.py         # runs code and records each step
│   │   ├── sandbox.py        # runs the engine in a child process
│   │   ├── sandbox_runner.py # child process entry point and limits
│   │   ├── starters.py       # starter templates and their drivers
│   │   └── complexity.py     # Big-O estimator
│   ├── profile/        # profiles, avatars, stats, themes
│   ├── connections/    # user discovery and connection requests
│   └── settings/       # account settings
├── config/             # settings.py, urls.py, wsgi.py
├── templates/          # one folder per app, plus shared/
├── static/
│   ├── css/            # one folder per page, plus shared/
│   ├── js/shared/      # highlight.js (syntax colours), motion.js (animations)
│   └── images/shared/  # logo and favicons
├── manage.py
├── requirements.txt
├── vercel.json
└── .python-version
```

## Getting started (Windows, PowerShell)

### 1. Requirements
- Python 3.14
- A Supabase project (for the Postgres database, and optionally avatar storage)

### 2. Clone and install

```powershell
git clone https://github.com/kanagii/kodo.git
cd kodo
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

### 3. Create `.env`

Create a `.env` file in the project root (next to `manage.py`). It is already in `.gitignore`. Never commit it.

```ini
SECRET_KEY=your-secret-key
DEBUG=True

DB_NAME=postgres
DB_USER=postgres.your-project-ref
DB_PASSWORD=your-database-password
DB_HOST=your-pooler-host.pooler.supabase.com
DB_PORT=6543

# Optional: store avatars in Supabase Storage instead of local media/
SUPABASE_URL=https://your-project-ref.supabase.co
SUPABASE_SERVICE_ROLE_KEY=your-service-role-key
SUPABASE_AVATAR_BUCKET=avatars
```

Generate a secret key with:

```powershell
python -c "from django.core.management.utils import get_random_secret_key as g; print(g())"
```

Get the database values in Supabase under **Connect** → **Transaction pooler**.

#### All environment variables

| Variable | Required | Default | Purpose |
|---|---|---|---|
| `SECRET_KEY` | yes | | Django secret key |
| `DEBUG` | no | `False` | Debug mode. Use `True` locally only |
| `DB_NAME`, `DB_USER`, `DB_PASSWORD`, `DB_HOST`, `DB_PORT` | yes | | Postgres connection |
| `DB_SSLMODE` | no | `prefer` | Use `require` in production |
| `DB_CONN_MAX_AGE` | no | `0` | Keep at `0` with Supabase's transaction pooler |
| `ALLOWED_HOSTS` | no | `localhost,127.0.0.1` | Comma-separated host names |
| `CSRF_TRUSTED_ORIGINS` | no | empty | Comma-separated `https://` origins |
| `HTTPS_ONLY` | no | on when `VERCEL=1` | Secure cookies and proxy HTTPS header |
| `SUPABASE_URL` | on Vercel | empty | Supabase project URL |
| `SUPABASE_SERVICE_ROLE_KEY` | on Vercel | empty | Server-side only. Never put it in a template or JS |
| `SUPABASE_AVATAR_BUCKET` | no | `avatars` | Storage bucket for avatars |
| `LOG_LEVEL` | no | `WARNING` | Django log level |

### 4. Set up avatar storage (optional)

In the Supabase SQL Editor, create a public `avatars` bucket:

```sql
insert into storage.buckets (id, name, public, file_size_limit, allowed_mime_types)
values ('avatars', 'avatars', true, 2097152,
        array['image/jpeg','image/png','image/webp','image/gif'])
on conflict (id) do update
  set public = excluded.public,
      file_size_limit = excluded.file_size_limit,
      allowed_mime_types = excluded.allowed_mime_types;
```

Don't add any storage policies for this bucket. Kodo uses Django auth, so only the server (holding the service role key) uploads and deletes files.

Check the setup with:

```powershell
python manage.py check_avatar_storage
```

To move avatars from local `media/` into the bucket:

```powershell
python manage.py migrate_avatars --dry-run
python manage.py migrate_avatars
```

### 5. Migrate and run

```powershell
python manage.py migrate
python manage.py createsuperuser   # optional, for /admin/
python manage.py runserver
```

Open http://127.0.0.1:8000/.

## Running tests

```powershell
python manage.py test apps --keepdb
```

`--keepdb` reuses the test database between runs. Supabase's pooler can't always drop and recreate it, so keep the flag when testing against Supabase.

## Deployment

Kodo is set up for Vercel:

- `vercel.json` runs the app in the `sin1` (Singapore) region, next to the Supabase database, with a 30 s limit per request.
- `.python-version` pins Python 3.14.
- `STATIC_ROOT` is `staticfiles/`. Vercel runs `collectstatic` during the build and serves static files from its CDN.
- Vercel's disk is read-only, so `SUPABASE_URL` and `SUPABASE_SERVICE_ROLE_KEY` must be set there. The app refuses to start without them.

Steps:

1. Run `python manage.py migrate` against Supabase from your own machine.
2. Import the repository in Vercel. The Django preset is detected.
3. Add the environment variables above. Use a new `SECRET_KEY`, set `DEBUG=False`, `ALLOWED_HOSTS=<project>.vercel.app`, `DB_PORT=6543` and `DB_SSLMODE=require`. Mark `SECRET_KEY`, `DB_PASSWORD` and `SUPABASE_SERVICE_ROLE_KEY` as **Sensitive**.
4. Deploy, then trace a starter to confirm the tracer's child process can start.

## Future work

- **Graphs.** Adjacency detection, a stable layout across steps and arrows between nodes. Not built yet.
- Automatic data structure detection, so picking one first is optional.

## Author

Built by [kanagii](https://github.com/kanagii) as an individual university final project.
