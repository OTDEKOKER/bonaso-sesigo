# Sesigo Data Portal

## Architecture (read first)

**Sesigo Data Portal has two official operating modes: Live Mode and Training Mode.
Training Mode is integrated into the main application (the `/training/*` routes) and is NOT a
separate production deployment. Legacy standalone Training or Demo configurations must not be
treated as active official environments.** "Demo" is not a mode — it is the label for the
synthetic practice data shown inside Training Mode (and the name of the stakeholder
demonstration event).

- **Authoritative live deployment:** `frontend/compose.server.yaml` (frontend `:13000`,
  backend `:18000`, PostgreSQL, nginx `sesigo.org.bw`).
- **Training Mode:** same deployment, `/training/*` routes, isolated by the tamper-proof JWT
  `mode` claim + `is_training` flags (training data never enters live reporting).
- **Full details:** [docs/architecture/SESIGO_ENVIRONMENT_ARCHITECTURE.md](docs/architecture/SESIGO_ENVIRONMENT_ARCHITECTURE.md).

> The developer run below (ports 3000/8000 via `start.sh`) is for **local development only**
> and is not the production topology.

# Running the Project

From the root of the project, make the script executable (only needed once):

```bash
chmod +x start.sh
```

Then start the project:

```bash
bash start.sh
# or
./start.sh
```

> **Windows users:** Ensure you are running the script from Git Bash, not 
> Command Prompt or PowerShell. Navigate to the project folder in Git Bash 
> and run `bash start.sh`.

The script will:

1. Check that Python, Node.js, and npm are installed
2. Verify your environment files exist
3. Create a Python virtual environment if one doesn't exist
4. Install backend dependencies
5. Run database migrations
6. Install frontend dependencies
7. Start both the backend and frontend servers

Once running, open your browser and go to:

- **Frontend:** http://localhost:3000
- **Backend API:** http://localhost:8000/api

Press `Ctrl+C` to stop both servers.