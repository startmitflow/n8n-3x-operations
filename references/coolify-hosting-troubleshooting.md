# Coolify-hosted n8n: diagnosis playbook

Proven on the <CLIENT_NAME> instance (`<CLIENT_HOSTNAME>`), Coolify 4.7.12 self-hosted,
project `<CLIENT_COOLIFY_PROJECT>`, service uuid `<CLIENT_COOLIFY_UUID>`.
Compose lives at `/data/coolify/services/<service-uuid>/docker-compose.yml`.

## Symptom: n8n container crash-loops with "password authentication failed for user n8n"

```
Error: There was an error initializing DB
Initial database connection attempt 1 failed: password authentication failed for user "n8n". Retrying in 1000ms
...
There was an error initializing DB
```

The container exits (exit 0), `restart: unless-stopped` restarts it, healthcheck
reports `wget: can't connect to remote host: Connection refused`. The credentials
are usually FINE — do not start by rotating passwords.

### Root cause class A: DNS alias collision on the shared `coolify` network

`coolify-db` (Coolify's own Postgres) is created with network aliases
`['coolify-db', 'postgres']` on the `coolify` network. If an app container is ALSO
attached to the `coolify` network, Docker's embedded DNS returns **both** IPs for
the hostname `postgres`, and the app's pg client deterministically picks
`coolify-db` first -> auth failure against the wrong database.

Proof sequence (each step isolates one hypothesis):

```bash
# 1. Same password from the HOST works?
docker exec -e P="$COMPOSE_PW" $PG sh -c \
  'PGPASSWORD="$P" psql -h 127.0.0.1 -U n8n -d n8n -tAc "select 1;"'
#    -> LOGIN_OK  means the password is correct; the problem is WHICH host is resolved.

# 2. What does 'postgres' resolve to INSIDE the app container?
docker exec $N8N node -e "require('dns').lookup('postgres',{all:true},(e,a)=>console.log(a))"
#    -> shows coolify-db's IP first if the alias collides.

# 3. Connect to the REAL postgres by IP (bypass DNS) with the SAME env password:
docker exec $N8N node -e "
const {Client}=require('n8n/node_modules/pg');
const c=new Client({host:'10.0.2.2',port:5432,user:'n8n',password:process.env.DB_POSTGRESDB_PASSWORD,database:'n8n'});
c.connect().then(()=>console.log('REAL_PG_LOGIN_OK')).catch(e=>console.log('FAIL',e.message));"
#    -> REAL_PG_LOGIN_OK + ALIAS_LOGIN_FAIL == proven DNS alias collision.

# 4. Enumerate who owns which alias on which network:
for NET in coolify <app-network-uuid>; do
  for C in $(docker network inspect $NET --format '{{range .Containers}}{{.Name}} {{end}}'); do
    A=$(docker inspect $C --format '{{range $k,$v := .NetworkSettings.Networks}}{{if eq $k "'"$NET"'"}}{{$v.Aliases}}{{end}}{{end}}')
    case "$A" in *postgres*) echo "$NET $C -> $A";; esac
  done
done
```

Fixes (in order of preference):
1. Disconnect the app containers from the `coolify` network
   (`docker network disconnect coolify <container>`), then recreate via compose
   so it does not come back.
2. Set `DB_POSTGRESDB_HOST` to the app-network alias of the real postgres
   (e.g. `postgres-<service-uuid>`), so the hostname is unambiguous.
3. Rename Coolify's own `postgres` alias — invasive, affects Coolify internals.

Note the app containers end up on the `coolify` network when Coolify redeploys
them; the compose file itself often lists ONLY the app network. Always compare
`docker inspect <ctr>` network list against the compose `networks:` block.

### Root cause class B: volume rename orphans the database (DATA LOSS RISK)

A redeploy can rewrite the compose file and REGENERATE volume names, e.g.

- OLD (real data): `<CLIENT_COOLIFY_UUID>_postgres-data`
- NEW (empty):    `<CLIENT_COOLIFY_UUID>_<CLIENT_COOLIFY_UUID>-postgres-data`

The double prefix happens when Coolify re-derives the volume name from the
service uuid and the service name and appends an already-prefixed name.
The new volume is created fresh by initdb -> EMPTY database -> n8n creates a
blank schema -> the instance looks "new" with all workflows gone.

The on-disk compose file can then contain BOTH volume definitions (original +
mangled duplicate) while the services mount only the mangled ones.

Detection:
```bash
docker volume ls | grep -E 'postgres-data|n8n-data'          # two generations?
ls -la /var/lib/docker/volumes/<old>_postgres-data/_data/base  # mtime = real data age
docker exec $PG sh -c 'psql -U n8n -d n8n -tAc \
  "select count(*) from information_schema.tables where table_schema='"'"'public'"'"';"'
#    -> 0 tables on the NEW volume == it was re-initialised, data is in the OLD one.
```

**The old volume is usually fully recoverable.** Verify before touching anything:
```bash
docker run -d --name oldpg_probe \
  -v <old-volume>:/var/lib/postgresql/data \
  -e POSTGRES_USER=n8n -e POSTGRES_PASSWORD=probe -e POSTGRES_DB=n8n \
  postgres:16-alpine
sleep 12
docker exec oldpg_probe psql -U n8n -d n8n -tAc "select count(*) from workflow_entity;"
docker exec oldpg_probe psql -U n8n -d n8n -tAc "select count(*) from credentials_entity;"
docker exec oldpg_probe psql -U n8n -d n8n -tAc "select count(*) from execution_entity;"
docker rm -f oldpg_probe
```
Mounting the OLD volume into a probe container starts the OLD data on port 5432
INSIDE that container — it does not touch the running instance, but do it on the
app network only if needed, and never leave the probe running.

**Encryption key coupling:** n8n credentials are encrypted with the
`encryptionKey` in `/home/node/.n8n/config`. If the n8n-data volume was also
replaced, the NEW volume has a DIFFERENT key -> the 30+ stored credentials
cannot be decrypted even after restoring the old database. Restore BOTH the old
`postgres-data` AND the old `n8n-data` volume (or copy the old `config` file
back), and compare keys:
```bash
python3 -c "
import json
k=lambda p: json.load(open(p)).get('encryptionKey')
print('match:', k('<old>/config')==k('<new>/config'))"
```
A mismatch is NOT a problem as long as the old n8n-data volume is the one that
ends up mounted.

### Where the authoritative compose definition lives

Coolify's own database holds the compose as Coolify last rendered it:
```bash
docker exec coolify-db psql -U coolify -d coolify -tAc \
  "select docker_compose_raw from services where uuid='<service-uuid>';"
```
**Neither copy is a drop-in replacement for the other.** The DB copy carries the
pre-redeploy volume names but is MISSING the routing/label block Coolify
generates at deploy time; the on-disk copy has the live routing but the mangled
volume names. Diff the two before deciding which to trust, then MERGE: keep the
on-disk file as the base and correct only what the redeploy broke (volume
names, image tag, network aliases). Blindly restoring the DB copy can strip
the routes that make the app reachable.

### Coolify self-upgrade as the trigger

Coolify upgrades itself via `/data/coolify/source/upgrade.sh`, writing
`/data/coolify/source/upgrade-<ts>.log`. It recreates `coolify-db` (new
`postgres` alias, new volume) and then redeploys managed services.
Check:
```bash
ls -lat /data/coolify/source/ | head
grep -inE 'postgres|volume|docker network|compose up' \
  /data/coolify/source/upgrade-<ts>.log | head -40
```
An upgrade at ~17:52 followed by an app-service redeploy at ~18:02 with
renamed volumes is the classic signature.

## Instance state (<CLIENT_NAME>, as of 2026-12-17)

- n8n **3.7.2** (image `n8nio/n8n:3.7.2`, pinned in the Coolify compose), healthy.
- PostgreSQL **17.12** (image `postgres:17-alpine`), volume
  `<CLIENT_COOLIFY_UUID>_pg17-data`. The PG16 volume was pruned after the
  nightly backup superseded it (see `references/postgres-major-upgrade.md`).
- `N8N_UNVERIFIED_PACKAGES_ENABLED=true` is REQUIRED in the n8n service env —
  the instance has a local community package (`n8n-nodes-callback-validator`)
  and 3.x refuses to boot without it.
- Origin IP `<SERVER_IP>`; DNS now points there directly (it previously
  pointed at Hostinger edge IPs carrying an expired certificate).
- 63 workflows, 30 active, 36 credentials, ~1470 executions.
- **Nightly logical backup**: `/usr/local/bin/n8n-db-backup.sh`, cron
  `17 3 * * *`, output in `/root/n8n-backups` (14-day retention), log at
  `/var/log/n8n-backup.log`. It self-checks the dump (rejects < 100
  `TABLE DATA` entries) so a truncated backup can never masquerade as a good
  one, and it skips when the DB container is down.
- Restore points from the outage + the upgrade live in
  `/root/restore-backup-2026-12-17/`.

### Two known-broken things (NOT caused by the upgrade)

1. The tax-engine host `tyler-marina-colon-still.trycloudflare.com` (used by the
   three Steuer-Assistent `toolCode` tools) is an **expired ephemeral
   Cloudflare tunnel** — unreachable from the n8n container. Those tools error
   until they are pointed at a stable URL.
2. `RAG (Gemini) – v1` and `Upload RAG (Jina) – v1` have a `googleDriveTrigger`
   whose polling loop died on 2026-12-09 with `connect ENETUNREACH`. They still
   show `active: true` but their trigger is **NOT running**, so Drive files are
   not being picked up. Re-activate to restart the loop, then add `retryOnFail`
   so a transient network error cannot kill it again.

## Root cause class C: expired TLS at a Hostinger/edge proxy (DNS points away from the server)

**Symptom:** n8n is 100% healthy internally, but the public URL fails with
`curl: (60) SSL certificate OpenSSL verify result: certificate has expired (10)`.
Browsers show a cert warning; webhook callers and mobile clients fail.

**The trap:** the cert you see from the internet is NOT the cert your server
holds. A Hostinger (or similar) reverse-proxy edge sits in front of the server
and terminates TLS itself. The edge's certificate expired while the origin's
is still valid.

**How to tell them apart — compare the SAME SNI on three addresses:**

```bash
# from the server itself (origin IP, and the edge IPs from DNS)
for IP in <SERVER_IP> 217.65.159.93 88.222.222.196; do
  CERT=$(timeout 8 openssl s_client -connect $IP:443 -servername <CLIENT_HOSTNAME> </dev/null 2>/dev/null \
        | openssl x509 -noout -enddate 2>/dev/null)
  CODE=$(curl -s -o /dev/null -w '%{http_code}' -k --max-time 8 https://$IP/healthz -H 'Host: <CLIENT_HOSTNAME>')
  printf "%-16s %-32s %s\n" "$IP" "$CERT" "$CODE"
done
```
- origin IP: `notAfter=<future date>` and `healthz=200` -> your stack is FINE
- edge IPs: `notAfter=<past date>` and `healthz=000` -> the EDGE is broken

Serial numbers differ between the two certs even when the issuer matches
(Let's Encrypt R13 vs YR2) — that is the proof they are different certs.

**DNS tells you who owns the edge.** Hostinger's parking DNS (`ns1/ns2.dns-parking.com`)
rotates a POOL of edge IPs per query, so consecutive lookups return different IPs.
All of them carry the same expired cert.

```bash
dig NS <CLIENT_NAME>.com +short
dig A <CLIENT_HOSTNAME> @ns1.dns-parking.com +noall +answer
python3 -c "import socket; print(sorted({x[4][0] for x in socket.getaddrinfo('<CLIENT_HOSTNAME>',443,socket.AF_INET,socket.SOCK_STREAM)}))"
```
If the A record returns Hostinger edge IPs instead of the server's own ingress
IP (check with `ip -4 addr show scope global` on the server), the domain is
fronted by a Hostinger proxy/CDN.

**The fix is OUTSIDE the server** — it is a DNS change in the Hostinger panel:
1. Hostinger hPanel -> Domains -> <CLIENT_NAME>.com -> DNS / Zone
2. Either point the `n8n` A record directly at the server's ingress IP
   (<SERVER_IP> for <CLIENT_NAME>) so TLS terminates on your own Traefik
   (which holds a valid cert and renews via Let's Encrypt), or
3. keep the Hostinger proxy but fix its certificate + origin there.
4. If a stale `AAAA`/IPv6 record exists, remove it — a broken IPv6 path makes
   the site fail for some clients even when IPv4 works.

**Verify the fix the same way you diagnosed it:**
```bash
curl -s -o /dev/null -w '%{http_code}\n' https://<CLIENT_HOSTNAME>/healthz   # 200, no -k
```
Note: `curl -k` will hide the expiry, so always run WITHOUT `-k` for the final check.

**Do not confuse this with a Caddy/Traefik label problem.** The `caddy_0=...`
labels in a Coolify compose file are read by Coolify's proxy layer, and
Traefik's `acme.json` may legitimately hold 0 certificates if the TLS is
terminated upstream. Check the cert from OUTSIDE before touching Traefik.

## Restore procedure: putting the instance back after an orphaned-volume redeploy

Order matters. **Take all three restore points BEFORE recreating anything** —
recreating the containers against the wrong volume is what makes the loss real.

1. **Back up the compose + Coolify state**
   ```bash
   mkdir -p /root/restore-backup-<date>
   cd /root/restore-backup-<date>
   cp -a /data/coolify/services/<service-uuid>/docker-compose.yml ./docker-compose.yml.LIVE-BROKEN
   cp -a /data/coolify/services/<service-uuid>/.env ./service.env
   docker exec coolify-db psql -U coolify -d coolify -tAc \
     "select docker_compose_raw from services where uuid='<service-uuid>';" > compose.from-coolify-db.yml
   docker inspect <n8n-ctr> > n8n-container-before.json
   docker volume ls > volumes-before.txt
   ```
2. **Dump the OLD database** (a real restore point, not just a volume that
   still exists on disk):
   ```bash
   docker run -d --name oldpg_probe \
     -v <old-volume>:/var/lib/postgresql/data \
     -e POSTGRES_USER=n8n -e POSTGRES_PASSWORD=probe -e POSTGRES_DB=n8n \
     postgres:16-alpine
   sleep 12
   docker exec oldpg_probe pg_dump -U n8n -d n8n --clean --if-exists > n8n-db-pre-restore.sql
   docker rm -f oldpg_probe
   ```
   Also tar the old `n8n-data` volume — it holds the `encryptionKey`:
   ```bash
   tar -czf n8n-data-old-volume.tar.gz -C /var/lib/docker/volumes/<old>_n8n-data/_data .
   ```
3. **Edit the compose file** (see the pitfalls below — this is where mistakes
   happen).
4. **Recreate** with `docker compose up -d` from the service directory. Compose
   recreates only the containers whose config changed; **it never deletes
   volumes**, so the old data volumes survive even a wrong mount.
5. **Verify** with the checklist at the end of this file.

### Editing the compose file: three traps, each caught in practice

**Trap 1 — renaming a volume creates DUPLICATE top-level keys.** Rewriting
`old_postgres-data` -> `new_postgres-data` in the file also rewrites the
matching entry in the top-level `volumes:` block, so the block ends up with the
same key twice. `yaml.safe_load` accepts this silently (last one wins) but
`docker compose config` REJECTS it:
```
failed to parse docker-compose.yml: yaml: unmarshal errors:
  line 239: mapping key "<CLIENT_COOLIFY_UUID>_postgres-data" already defined at line 233
```
Always validate with `docker compose config --quiet` before `up`. Deduplicate
the top-level `volumes:` block explicitly rather than trusting a text replace.

**Trap 2 — the Coolify DB copy and the on-disk copy are each PARTLY right.**
The DB copy has the correct ORIGINAL volume names but is MISSING the routing
labels Coolify adds at deploy time; the on-disk copy has correct routing but
the mangled volume names. Neither is a drop-in replacement for the other —
**merge**: take the on-disk file as the base (it has the live routing) and fix
only the volume names.

**Trap 3 — a bare `str.replace` can hit the wrong service.** The same
`networks:` snippet appears under EVERY service, so a naive replace edits all of
them. Anchor the edit to one service's block by slicing the text between
service headers, and assert the anchor occurs exactly once before writing:
```python
svc_start = raw.index('\n  postgres:\n')
nxt      = raw.index('\n  n8n:\n', svc_start)
block    = raw[svc_start:nxt]
assert block.count(old) == 1, f"in-block count={block.count(old)}"
raw = raw[:svc_start] + block.replace(old, new) + raw[nxt:]
```

### Adding an explicit network alias to break a DNS collision

Give the app's postgres an explicit alias list so the hostname is unambiguous
even if another container on the same network claims it:
```yaml
    networks:
      <CLIENT_COOLIFY_UUID>:
        aliases:
          - postgres
          - postgres-<CLIENT_COOLIFY_UUID>
```
Note the running container will list the alias TWICE (once from the compose
`aliases:`, once from the container name) — that is harmless. What matters is
that DNS now returns a SINGLE IP for `postgres`.

### Deploying: `docker compose up -d` and the terminal's process guard

The Hermes terminal guard can mistake `docker compose up -d` for a long-lived
server/watch process and refuse it in the foreground. Run it in the BACKGROUND
and write the result to a log on the remote host:
```bash
ssh ... 'cd /data/coolify/services/<uuid> && docker compose up -d > /root/restore-backup-<date>/compose-up.log 2>&1; echo "COMPOSE_UP_EXIT=$?" >> /root/restore-backup-<date>/compose-up.log; sleep 25; docker ps --format "{{.Names}}|{{.Status}}|{{.Image}}" > /root/restore-backup-<date>/containers-after.log 2>&1'
```
Read both files afterwards. A `cd: /root: Permission denied` line in the
WRAPPER's output is a LOCAL shell artifact (the wrapper `cd`s before running
ssh) and says nothing about the remote command — check `COMPOSE_UP_EXIT` and
`containers-after.log` for the real result.

## Verification after any fix

Run these in order and treat a missing check as a FAILED check, not as a pass.

1. `docker ps` — n8n shows `Up` with a HEALTHY healthcheck (not `health: starting`).
2. `docker logs $N8N | tail` — no "error initializing DB", and the log shows the
   workflow census ("Processed N draft workflows, M published workflows") —
   that line is the fastest proof the DATABASE was restored, not just started.
3. From INSIDE the n8n container, log in with the live env password over TCP.
4. `curl -s -o /dev/null -w '%{http_code}' https://<domain>/healthz`
   -> 200 through the proxy. Run it WITHOUT `-k` — `-k` hides an expired cert.
5. `GET /api/v1/workflows?limit=200` with the API key -> workflow count matches
   the expected number, and the ACTIVE count matches too. A restored-but-empty
   instance returns 200 with 0 workflows, so the count is the real check.
6. **Volume + encryption-key check** — confirm the containers mount the OLD
   (data-bearing) volumes and that the key in the mounted `n8n-data` matches:
   ```bash
   docker inspect $N8N --format '{{range .Mounts}}{{.Name}}{{"\n"}}{{end}}'
   docker exec $N8N sh -c 'cat /home/node/.n8n/config' | sha256sum   # compare to the old volume's
   ```
   A matching key is what makes the restored credentials decryptable.
7. `docker exec $N8N node -e "...select count(*) from credentials_entity"` —
   the credential count must equal the pre-incident count. A restored DB with
   an unmounted `n8n-data` volume decrypts to garbage at runtime.
8. **Prove the scheduler is dispatching** — do not infer this from the
   executions list alone (see the trap below). Read the `scheduled_job` table.

Do not accept "the container is Up" as proof — during the crash loop it is
Up-and-restarting, and the healthcheck is exactly what reports the failure.

## Proving the scheduler is alive: the `scheduled_job` table

The `scheduled_job` table is the authoritative record of what the scheduler
believes it must run. It answers "is the scheduler dispatching?" without
waiting for a run to appear in the executions list.

Columns that matter (n8n 2.50.x): `payload->>'workflowId'`, `kind`
(`cron` | `interval`), `cronExpression`, `intervalSeconds`, `enabled`,
`nextRunAt`, `lastFiredAt`, `lastDispatchedAt`, `orphanedAt`, `timezone`,
`concurrencyLimit`.

```bash
docker exec $N8N node -e "
const {Client}=require('n8n/node_modules/pg');
const c=new Client({host:'postgres',port:5432,user:'n8n',password:process.env.DB_POSTGRESDB_PASSWORD,database:'n8n'});
c.connect().then(async()=>{
  const r=await c.query(\"select \\\"payload\\\"->>'workflowId' wf, kind, \\\"cronExpression\\\" cron, \\\"intervalSeconds\\\" iv, enabled, \\\"nextRunAt\\\", \\\"lastFiredAt\\\", \\\"lastDispatchedAt\\\", \\\"orphanedAt\\\" from scheduled_job order by \\\"nextRunAt\\\" nulls last\");
  r.rows.forEach(x=>console.log(x.wf,'| enabled='+x.enabled,'| kind='+x.kind,'| cron='+x.cron,'| iv='+x.iv,'\\n    next='+x.nextRunAt,'lastFired='+x.lastFiredAt,'lastDispatched='+x.lastDispatchedAt,'orphaned='+x.orphanedAt));
  process.exit(0);
}).catch(e=>{console.log('ERR',e.message);process.exit(1)});"
```

Read it as follows:
- `enabled=true` and `orphanedAt=null` — the job is live and not orphaned.
- `lastDispatchedAt` recent and close to `lastFiredAt` — the scheduler really
  dispatched it. This is the positive proof.
- `nextRunAt` in the future and advancing — the schedule is being recomputed.
- `orphanedAt` set — the job lost its workflow; deactivate/reactivate the
  workflow to re-register it.
- `kind=interval` with `intervalSeconds` — a minutes-interval trigger;
  `kind=cron` with `cronExpression` — a cron trigger.

**The trap that costs a cycle: "no new execution" does NOT mean the scheduler
is broken.** The executions list only shows FINALIZED runs, so a run that is
still in flight — or a slot that has not been reached yet — looks identical to
a dead scheduler. Read `lastDispatchedAt` in `scheduled_job` FIRST; if it is
advancing, the scheduler is fine and the executions list is just behind.

Corollary: a workflow being `active=true` in the REST API does not prove the
scheduler registered it. The startup log line enumerates what the scheduler
actually loaded:

```
Currently active workflows:
   - [Content] – Blog Sheet Sync – v1 (ID: <CLIENT_WORKFLOW_ID>)
   ...
```
Read that whole block (it can run to 30+ entries — do not grep a tail of it
and conclude a workflow is missing). After a DB restore it is the fastest
check that every active workflow re-registered with its trigger.

**The trigger node name is decoration; the RULE is the truth.** "Every 15
Minutes" may carry any `minutesInterval`, and a node named "Every 10am
(Schedule)" may carry `triggerAtHour: 8`. Read
`parameters.rule.interval[].{field,minutesInterval,triggerAtHour}` — and
cross-check against `scheduled_job.cronExpression`, which is what the
scheduler actually stored.

### Verifying a restored scheduled run really did its work

A green execution is not proof the pipeline functioned. Read the per-node
output counts in `runData` — a restored workflow whose sheet read returns 0
items still reports `success`:

```
Get Topics Sheet     out[174] items
Extract Stamps       out[37] items
Check Post (WP)      out[37] items
Is Deleted?          out[0, 37] items   <- 0 on the success branch, 37 on the other
```
The counts must be plausible for the domain (a 174-row sheet read producing 37
stamped rows, and the IF routing those 37 onward). An `out[0]` on the branch
that should carry items means the run looked green but did nothing.

## Prevention

- **Set up a Postgres backup job** (Coolify resource backups or a scheduled
  `pg_dump`) — a redeploy can orphan a volume at any time, and the only thing
  that saved the data was the OLD volume still being on disk plus a dump taken
  BEFORE recreating anything.
- **Pin the n8n image** to an explicit patch tag (e.g. `n8nio/n8n:2.50.15`),
  never `:latest` — an unpinned tag lets a redeploy move the version under you
  and silently re-introduce removed nodes.
- **Keep the client API key + the Coolify/SSH access in this profile's `.env`**;
  the whole diagnosis path above needs SSH, not just the REST API. The REST API
  cannot see volumes, networks, DNS, or TLS.
- **Watch for the certificate at the EDGE, not just the origin.** An edge proxy
  in front of the server terminates TLS on its own and can hold an expired cert
  while everything behind it is perfect.

