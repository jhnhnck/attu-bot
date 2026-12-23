# mongo-cutover - log

## 2026-12-23

phase 0 opened on local trunk at e0fc9c4. no application edits. verify transfer, counts, duplicate IDs, replica set, transaction abort, migration sequencing and both consumers. keep the existing dev mongo service intact. use a temporary Compose project with isolated credentials and a loopback port. representative backup and live readiness pending.

### isolated MongoDB checks

- native MongoDB 8.3.18, authenticated single-member replica set with a private member key. initiated before waiting for primary. status returned `{set: rs0, state: 1, health: 1, member: mongo:27017, writable: true}`
- the venv used loopback with a mapped port, `directConnection=true`, `replicaSet=rs0` and `authSource=admin`. a session saw its own write, a separate read did not, and the document remained absent after abort
- synthetic system and guild records only. `init_database` populated the previously unset config repository, `run_pending_migrations(stage='load')` completed at 2.5.5 and `load_guild` succeeded. offline core command and extension loading completed. no gateway or sync
- the admin app passed schema preflight and returned 200 for /health and /api/admin/guilds/probe/config/ccboard.enabled. the value came from MongoDB. in-process FastAPI client with synthetic settings and a stubbed bridge guild lookup
- plan corrections cover startup ordering, member authentication, host discovery, integer expiration and the retired debug command. the normal seed strips messages. representative duplicate checks need a full source

### synthetic FerretDB round trip

the isolated Compose project ran FerretDB v2.7.0 (0d5eb33), DocumentDB image tag `17-0.107.0-ferretdb-2.7.0` and MongoDB 8.3.18. used the MongoDB image's `mongodump` and `mongorestore --stopOnError` with namespace remapping from `fixture` to `roundtrip`. the restore skipped the dump's prelude.json and reported 402 successes and zero failed documents. compared sorted, non-relaxed extended JSON for every row before running application initialization.

| collection | FerretDB | MongoDB | identical |
|---|---:|---:|---|
| global_config | 1 | 1 | yes |
| guild_configs | 1 | 1 | yes |
| messages | 300 | 300 | yes |
| starboard | 100 | 100 | yes |

all 300 message IDs retained BSON long type. grouping by message_id found zero duplicate groups in this fixture. the bot repositories read 300 messages and 100 starboard entries successfully. the transaction, configuration, migration sequencing and admin checks above passed again on the restored database. 15 top-level commands registered locally, including /ping. the temporary Compose stack and volumes were removed and the existing dev mongo remained running.

phase 0 remains open. the synthetic source did not exercise production indexes, actual data volume, production schema version or every feature collection. require a full representative FerretDB backup including messages, actual guild verification and authorized live bot readiness before phase 1. no Discord interaction, production access, deployment or CCBoard cutover.

checks - plan scope, references, phase order, status and whitespace yes. representative data and live readiness no. application suite, code lint, migrations, config and API changes n/a for plan-only edits.

### cancellation

2026-12-23 - the operator dropped the native MongoDB switch. keep the existing FerretDB deployment and development MongoDB fixture. the synthetic rehearsal in 45d0a7b remains historical evidence. phase 0 stopped before production verification. no cutover occurred.
