# Deploy / run

- The app runs as the supervised job `balding-app` on port 3000 through `run_server.sh`:
  `cd /vercel/sandbox/repo && PORT=3000 ADMIN_EMAIL=... ./run_server.sh` with `keepalive_hours` and `restart: on-failure`.
- Never run `python app.py` as a bare job. If it cannot bind, it exits, retries three times and stays down while the workspace's static fallback (`.mini/preview.py serve --root templates`) holds port 3000 and serves 404s on every real route.
- `run_server.sh` polls `http://127.0.0.1:$PORT/login`; when it does not answer it starts `app.py`, and it retries every 5 seconds forever instead of giving up. A killed child is replaced within ~9 seconds.
- If the fallback holds the port for good, stop that exact pid (`ss -ltnp | grep :3000`); the supervisor binds within 5 seconds.
- Checks: `curl http://127.0.0.1:3000/<route>` for every route, `CHECK_BASE=http://127.0.0.1:3000 .venv/bin/python checks/e2e_check.py`, `pytest tests`, and the browser tool against `http://preview-check.vercel.run:3000` (the shell cannot resolve that host).
- Procfile (`web: gunicorn app:app`) is for a real host, not this workspace.
