# Postgres major-version upgrade for a Coolify-hosted n8n (dump/restore)

Proven on the <CLIENT_NAME> instance: **PostgreSQL 16.15 -> 17.12** (2026-12-17),
migrating the `postgres` service of the Coolify compose stack while keeping the
live instance on n8n 3.7.2.

## Why dump/restore and NOT pg_upgrade

`pg_upgrade` needs the OLD and NEW binaries on the SAME host, both data
directories, and a clean shutdown. With the database running from a container
image (`postgres:16-alpine`), the old binaries only exist inside that
image, so `pg_upgrade` is not a practical option. Note the 17 image DOES ship
`/usr/local/bin/pg_upgrade`, but that is not enough — the PG16 server binaries
would have to be extracted and run alongside.

So: **logical dump (`pg_dump -Fc`) -> restore into a fresh PG17 cluster.**

## The safe sequence (nothing touches the live volume until the restore is proven)

```
0. preflight  - versions, size, counts, extensions, pg_hba, role check
1. dump       - pg_dump -Fc from the LIVE server
2. restore    - into a THROWAWAY PG17 container on a NEW volume
3. verify     - counts match, extensions match, password auth works
4. switch     - rewrite the compose file, docker compose up -d
5. post-verify- n8n healthy, data intact, a scheduled workflow fires
```

**Step 2 is the important one.** Restoring into a throwaway container on a
separate volume first means you never touch the live data directory. Only
after the restore is verified do you repoint the compose file.

### Step 1 — dump

```bash
mkdir -p /root/restore-backup-2026-12-17/pg17
docker exec <pg-container> pg_dump -U n8n -d n8n -Fc --clean --if-exists \
    --no-owner --no-privileges > /root/restore-backup-2026-12-17/pg17/n8n-pg16.dump
```

`--clean --if-exists` makes the restore idempotent. `--no-owner --no-privileges`
avoids ownership errors when restoring as a different role.

Verify the dump before trusting it:
```bash
docker exec -i <pg-container> pg_restore -l < .../n8n-pg16.dump | grep -cE 'TABLE DATA'
docker exec -i <pg-container> pg_restore -l < .../n8n-pg16.dump | grep -E 'workflow_entity|credentials_entity'
```
The `TABLE DATA` count must equal the table count you expect (213 on
<CLIENT_NAME>).

### Step 2 — restore into a throwaway PG17

```bash
docker volume create <new-pg17-volume>
docker run -d --name <tmp-pg17> \
  -v <new-pg17-volume>:/var/lib/postgresql/data \
  -e POSTGRES_USER=n8n -e POSTGRES_PASSWORD=__init__ -e POSTGRES_DB=n8n \
  --network <app-network> \
  postgres:17-alpine

# wait for readiness (poll, do not sleep a fixed time)
for i in $(seq 1 30); do
  docker exec <tmp-pg17> pg_isready -U n8n >/dev/null 2>&1 && break
  sleep 10
done

docker cp .../n8n-pg16.dump <tmp-pg17>:/tmp/n8n.dump
docker exec <tmp-pg17> pg_restore -U n8n -d n8n --no-owner --no-privileges --exit-on-error /tmp/n8n.dump
```

`--exit-on-error` is important: without it `pg_restore` continues past errors
and you end up with a half-restored database that looks fine.

### Step 3 — set the real password + verify

The PG17 cluster is initialised with a throwaway password. The production
password lives in the COMPOSE FILE (not in `.env` — the `.env` there only
holds `SERVICE_NAME_*` and `COOLIFY_RESOURCE_UUID`). Read it ON THE SERVER so
it never leaves the box:

```bash
cd /data/coolify/services/<uuid>
PGPW=$(grep -oP '(?<=POSTGRES_PASSWORD: ).*' docker-compose.yml | head -1 | tr -d "'\" ")
docker exec <tmp-pg17> psql -U n8n -d n8n -c "alter role n8n with password '$PGPW';"
```

Then prove password auth actually works (this is the real test — `trust` in
`pg_hba` would let a local socket connect even with a wrong password):

```bash
docker exec -e P="$PGPW" <tmp-pg17> sh -c \
  'PGPASSWORD="$P" psql -h 127.0.0.1 -U n8n -d n8n -tAc "select '"'"'AUTH_OK'"'"';"'
```

And compare the counts with the source:
```bash
docker exec <tmp-pg17> psql -U n8n -d n8n -tAc "select (select count(*) from information_schema.tables where table_schema='public') tbls, (select count(*) from workflow_entity) wf, (select count(*) from credentials_entity) cr, (select count(*) from execution_entity) ex;"
```

### Step 4 — switch the compose file

Three edits, in the `postgres` service and the top-level `volumes:` block:

1. `image: 'postgres:16-alpine'` -> `image: 'postgres:17-alpine'`
2. the service mount:
   `- '<old-volume>:/var/lib/postgresql/data'` -> `- '<new-pg17-volume>:/var/lib/postgresql/data'`
3. the top-level volume declaration — **KEEP the old one** (so the rollback
   volume stays declared and is never garbage-collected) and ADD the new one:
   ```yaml
   volumes:
     <old-volume>:
       name: <old-volume>
     <new-pg17-volume>:
       name: <new-pg17-volume>
   ```

`docker compose config --quiet` to validate, then `docker compose up -d`.
Compose recreates the `postgres` service (new image + new volume mount) and
recreates `n8n` so it reconnects.

**Expected harmless warning:**
`volume "<new-pg17-volume>" already exists but was not created by Docker Compose.
Use 'external: true' to use an existing volume` — the volume was created by
`docker volume create` for the throwaway step. It is only a warning; the mount
works. (Add `external: true` to silence it if you want the declaration to
match reality.)

**Stop the throwaway container but KEEP its volume** — the volume holds the
restored data that the new service will mount:
```bash
docker rm -f <tmp-pg17>     # NOT docker volume rm
```

### Step 5 — restart n8n so it re-evaluates the DB version

n8n logs the "Postgres 16 is outside the supported range" warning **once at
boot**. After the swap, n8n keeps running against the new cluster but its log
still contains the OLD warning line — which looks like the fix failed.

```bash
docker compose restart n8n
```
After the restart the warning is gone. When checking the logs, ALWAYS scope by
time (`docker logs --since 3m <ctr>`) instead of grepping the whole log, and
compare the container's `StartedAt` against the timestamp of the switch.

## Rollback (one command, the old volume is never touched)

```bash
cd /data/coolify/services/<uuid>
cp /root/restore-backup-2026-12-17/docker-compose.yml.PRE-PG17 docker-compose.yml
docker compose up -d
```
The PG16 volume was never written to, so it still holds a valid PG16 cluster
(verify with `cat /var/lib/docker/volumes/<old-volume>/_data/PG_VERSION` ->
`16`). The restore dump in `pg17/n8n-pg16.dump` is a second fallback.

### Pruning the PG16 volume afterwards (done 2026-12-17 on <CLIENT_NAME>)

Once the new cluster has proven itself, the old PG16 volume can go — but do
NOT delete it while it is still the only rollback. The nightly `pg_dump`
backup supersedes it, because a dump can be restored into a fresh PG16 cluster
just as easily (the schema is version-independent at the logical level).

Checklist before pruning:

1. **Verify the nightly dump is a valid, complete backup** — not just large:
   ```bash
   docker exec -i <pg> pg_restore -l < /root/n8n-backups/<latest>.dump | grep -cE 'TABLE DATA'
   docker exec -i <pg> pg_restore -l < /root/n8n-backups/<latest>.dump | grep -E 'workflow_entity|credentials_entity|execution_entity'
   ```
   The `TABLE DATA` count must equal the live table count.
2. **Remove the stale volume declaration from the compose file first.** If the
   top-level `volumes:` block still declares the old volume, a later
   `docker compose up` recreates it as an empty cluster. Remove the two lines
   (key + `name:`) and re-validate with `docker compose config --quiet`.
3. **Then delete the volume** and confirm it was not mounted by any running
   container:
   ```bash
   for c in $(docker ps --format '{{.Names}}'); do
     docker inspect $c --format '{{range .Mounts}}{{.Name}} {{end}}' | tr ' ' '\n' | grep <volume>
   done
   ```
4. Keep the compose rollback file (`docker-compose.yml.PRE-PG17`) — it
   references the old volume by name, so restoring it after the volume is gone
   would create an EMPTY PG16. If the volume is pruned, the rollback must be
   "restore the dump into a fresh PG16 cluster", not "switch the compose back".

Space reclaimed on <CLIENT_NAME>: the empty cluster from the original broken
redeploy (47 MB) + the pre-switch PG16 data (234 MB) + the now-redundant
pre-switch dump (90 MB).

Also check for a THIRD leftover volume: a broken Coolify redeploy can leave
BOTH the old volume AND a fresh empty one (double-prefixed name). Both are
unmounted and removable.

## PG16 -> PG17 compatibility checks that actually mattered

- **Password hashes**: PG17 dropped md5 auth for NEW users. Check
  `select substring(rolpassword from 1 for 14) from pg_authid where rolname='n8n'`
  -> must be `SCRAM-SHA-256$`. n8n's compose uses `scram-sha-256` in
  `pg_hba.conf` already, so this was a non-issue.
- **Extensions**: only `plpgsql` and `uuid-ossp` were in use; both exist in
  PG17. Check before the upgrade:
  `select extname from pg_extension order by 1;`
- **`pg_hba.conf`**: the official image's default file is used unchanged by
  both versions (trust for local, `scram-sha-256` for host) — no edits needed.
- **Roles**: the restore needs a superuser. `select count(*) from pg_roles
  where rolsuper;` -> 1 (the `n8n` role is the superuser here).
- **Renamed tables**: n8n's own tables are unchanged, but remember the n8n
  schema renames from 2.x/3.x (`user_entity` -> `user`).

## Post-upgrade verification that proves it

Do NOT stop at "the container is Up" — during a crash loop the container is
Up-and-restarting.

1. `docker exec <pg> postgres --version` -> `17.12`
2. `docker exec <n8n> node -e "..."` -> `select current_setting('server_version')`
   -> `17.12` (proves n8n is talking to the NEW cluster, not a stale
   connection)
3. `docker logs --since 3m <n8n> | grep -i "outside the supported range"`
   -> EMPTY
4. `curl -s https://<host>/healthz` (no `-k`) -> 200
5. API: workflow count + active count identical to before the upgrade
6. `GET /executions` sorted by `startedAt` desc -> a NEW `success` execution
   AFTER the switch (the 15-minute schedule will produce one)
7. a real tool call against the restored DB -> the tool returns real data
   (this is what proves the credential encryption still matches after the
   dump/restore; the key lives in the n8n-data volume, not the DB, so it
   should, but prove it)

## Follow-up worth doing

Set up a recurring `pg_dump` backup. The whole reason this instance nearly
lost its data is that a Coolify redeploy orphaned a volume; a nightly dump
turns that class of incident from a crisis into a non-event. A simple cron
entry is enough:

```bash
0 3 * * * docker exec <pg> pg_dump -U n8n -d n8n -Fc \
  > /root/n8n-backups/n8n-$(date +\%F).dump && \
  find /root/n8n-backups -name 'n8n-*.dump' -mtime +14 -delete
```
