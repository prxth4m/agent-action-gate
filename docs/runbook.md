# Runbook

How to start, check, back up, upgrade and repair the gate. All commands run in the folder of the repository.

Set these in every new shell. They hold no secrets:

```sh
export GATE_UPSTREAM_URL=http://host.docker.internal:9000/mcp   # your tool server
export GATE_USER="$(id -u):$(id -g)"                            # who may read the key files
export GATE_APPROVER_KEY_FILE=.local/approver-key
```

With two gates, also `export COMPOSE_PROFILES=two-gates`. The commands below then cover both gates and nginx, except where a service is named.

## Start and stop

```sh
make setup                                    # packages, for the commands on this machine
make keys                                     # once; keeps keys that exist
docker compose up --build --detach --wait     # returns when the gate is healthy
docker compose stop                           # stops everything; the data stays
```

`docker compose down` also removes the containers and keeps the data. **`docker compose down --volumes` deletes the log for good.**

A stop ends held calls: they are not forwarded, and their agents have to ask again.

## Check

```sh
curl -s http://127.0.0.1:8080/healthz                # {"status":"ok","store":"ok","model":"off"}
docker compose ps
docker compose logs --tail 50 gate
docker compose exec -T gate gate audit verify        # OK, or the first entry that is wrong
docker compose exec -T gate gate audit head          # keep this line on another machine
docker compose exec -T gate gate audit list --limit 20
curl -s http://127.0.0.1:8080/metrics
```

`model` is `off` without a model, `ok`, or `unavailable`. A model that failed does not make the gate unhealthy: its calls wait for a person.

Once a day, write the output of `gate audit head` down somewhere that the database's administrator cannot change. Later, `gate audit verify --head <entry> <hash>` with that line shows whether the log was rebuilt or cut short.

## Answer held calls

```sh
uv run gate approvals list
uv run gate approvals approve <id>    # or: deny <id>; `show <id>` shows the whole call
```

## Back up

Works while the gate runs. The file holds the arguments of all calls, so keep it as safe as the database. Each file gets a name of its own, so that a later backup never replaces the one you need.

```sh
file=.local/backup-$(date +%Y-%m-%d-%H%M).dump
docker compose exec -T db pg_dump --username=gate --format=custom gate > "$file" &&
  docker compose exec -T db pg_restore --list < "$file" > /dev/null && echo "$file can be read"
```

The keys in `.local/` are not in it. Back them up separately.

## Upgrade

The gate is away for about as long as the image takes to build. With two gates, stop both: `docker compose stop gate gate-2`.

```sh
( set -eC   # stops at the first error, and never writes over a file that exists
docker compose exec -T gate gate audit head > .local/before-<new version>.head
docker compose stop gate
docker compose exec -T db pg_dump --username=gate --format=custom gate > .local/before-<new version>.dump
docker compose exec -T db pg_restore --list < .local/before-<new version>.dump > /dev/null
git checkout <new version>
make setup
docker compose up --build --detach --wait                          # also updates the tables
docker compose exec -T gate gate audit verify --head $(cat .local/before-<new version>.head)
)
```

Take the backup **after** the gate has stopped. A decision made after the backup would be missing if you go back.

**If making or reading the copy fails,** remove that file and run the block again: the database has not been changed yet.

**If a later command fails,** correct the cause and go on from that command. Do not run the whole block again: from `up` on, the tables may be updated, and a second backup would no longer be the one from before the upgrade. The block refuses to write over the first one. For another try after going back, use a new name for the files.

## Go back

This puts the database back to the time before the upgrade. What happened since then is gone from it:

- **Decisions.** Those calls did reach the tools, but the log no longer shows them. The first commands keep a copy of the newer log.
- **Revoked tasks.** A task that you revoked since then is **valid again** until it expires, after one hour at most. Revoke it again, or wait an hour before you start the gate.
- **New tasks.** Their tokens no longer work.

```sh
( set -eC   # stops at the first error, and never writes over a file that exists
docker compose stop gate
docker compose exec -T db pg_dump --username=gate --format=custom gate > .local/after-<new version>.dump
docker compose exec -T db pg_restore --list < .local/after-<new version>.dump > /dev/null
docker compose exec -T db pg_restore --list < .local/before-<new version>.dump > /dev/null
docker compose exec -T db pg_restore --username=gate --dbname=postgres --clean --if-exists --create --exit-on-error < .local/before-<new version>.dump
git checkout <old version>
make setup
docker compose up --build --detach --wait --remove-orphans
docker compose exec -T gate gate audit verify --head $(cat .local/before-<new version>.head)
)
```

Run it as one block, or stop at the first error: the restore deletes the newer log, so the copy of it must have worked. With two gates, run `docker compose stop gate gate-2` first.

**If making or reading the copy fails,** remove that file and run the block again: the database has not been changed yet.

**If a command after the restore fails,** correct the cause and go on from that command. The database is already the old one, so a second copy would not hold the newer log. The block refuses to write over the first copy.

To see which tasks you have to revoke again, run this **before** it:

```sh
docker compose exec -T db psql --username=gate --command "SELECT id, revoked_at, expires_at FROM tasks WHERE revoked_at IS NOT NULL AND expires_at > now()"
```

## Typical faults

| What you see | What it means | What to do |
|---|---|---|
| Agents get `store_unavailable`; `/healthz` answers 503 after a few seconds | The gate cannot store decisions, so it blocks every call | `docker compose ps --all db`, `docker compose logs --tail 50 db`, `df -h`. When the database is back, the gate goes on by itself |
| `The gate does not start: …` in the logs | A setting or a key is missing or wrong; the message names it | Correct it, then `docker compose up --detach --wait` |
| `service "schema" didn't complete successfully` | The tables could not be made. Most often the containers run as another user than the owner of the key files | Set `GATE_USER` as above. `docker compose logs schema` has the reason |
| Every call in mode `judge` waits for a person | No model, or it failed | `/healthz` shows which. A failed one is started again by itself; look at the logs if that does not help |
| Good calls are held too often | The rules or the model are too strict for this work | Answer them, or start with `GATE_SHADOW=true`: the gate then logs what it would do and **stops nothing** |
| Calls end as `client_gone` | The agent's MCP client did not wait 120 s for a person | Give the client a longer time limit |
| A call is marked `unknown` | The connection broke while the tool server worked on it. The gate does not repeat it | Look at the tool server whether it happened |
| `BROKEN at entry …` from `gate audit verify` | The log was changed outside the gate | Stop the gate, keep a copy of the database, compare with your last saved head |
| `port is already allocated` | Another program uses the port | Set `GATE_PORT`, `GATE_2_PORT` or `GATE_BALANCER_PORT` |

**Stop one task at once.** The id is in the answer that your app got when it registered the task, and in `gate audit list --json`.

```sh
curl -s -X DELETE http://127.0.0.1:8080/v1/tasks/<task id> -H "Authorization: Bearer $(cat .local/host-key)"
```

**A key has leaked.** Remove only the file of that key. The gate has to be made again, because a container keeps the old file:

```sh
rm .local/approver-key      # or .local/host-key
make keys
docker compose up --detach --wait --force-recreate gate     # with two gates: also gate-2
```

Tokens of tasks stay valid until they expire. Never remove `.local/db-password`: the database keeps the old password, and the gate could not log in.

**One of two gates has died.** nginx sends new calls to the other one; one or two calls may fail at that moment. Docker starts the dead one again; if not, `docker compose up --detach --wait`. Calls held in the dead gate are closed after a few seconds, and their agents have to ask again.

## Release rehearsal

```sh
uv run python -m scripts.release.rehearse --old <old version> --new <new version>
```

It installs the old version in a clean clone, makes real calls, backs up, upgrades, goes back with the backup and upgrades again, with the commands above. After each step it checks that every earlier decision is there, that the log is intact, and that calls work. It needs about 4 minutes, uses an image name of its own, and does not touch a gate that runs on this machine.
