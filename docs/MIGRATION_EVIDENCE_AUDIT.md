# Migration evidence audit — validation only

Base: 4dde6b4. Target: round-sunset-88148264 / br-wandering-bar-bio3699x / neondb.

## Independent read-only findings

- 46 manifest SQL files reviewed; all 46 ledger checksums match, with four legacy rows retained.
- 45 literal function versions checked against live catalog bodies: 35 final definitions match, and 10 earlier versions have an observed matching final replacement. This is current-state evidence, not proof of historical execution.
- Named inventory spot checks: 31 CREATE TABLE declarations, 10 CREATE INDEX declarations, 7 first ADD COLUMN declarations, and 25 CREATE TRIGGER declarations have corresponding live objects. Not a semantic comparison of definitions.
- The literal policy scan matched actual policy names except two dynamic format() templates; dynamic policy behavior requires explicit review.
- All nine role-capability seed pairs were observed.
- No historical rows were modified. The 41 reconciled rows retain their descriptions and checksums.
- The prior recording implementation accepted absence of missing object names as sufficient evidence, including empty extracted-object sets. The replacement disables automatic historical recording and runs its evidence queries in a read-only transaction.

## Fresh replay is blocked by an incomplete baseline

The first manifest entry, 20261226_signed_context_customer_rls, has mode=record-existing, and the runner rejects replay of an unrecorded entry of this mode. The SQL assumes pre-existing company/customer tables and loomstack_app. The four historical foundation migrations are not listed as executable predecessors in the manifest. Additionally, the target guard correctly rejects other branches in the approved Neon project. Do not bypass it by running SQL directly.

To achieve a real fresh replay, recover the authoritative baseline source and checksums for the four legacy rows, reconcile each baseline effect explicitly, supply an isolated PostgreSQL database outside production, provision roles/extensions through an authorized bootstrap, and verify dependency order. A schema-only clone of the current database is not a from-empty replay. Do not invent baseline hashes or mark record-existing as applied solely based on object names.

Next audit gates: compare full table/column types/defaults, constraints, index definitions, RLS policy expressions and role grants; verify function safety attributes and triggers; verify seed data/backfills and superseded effects. Run role-based E2E tests and isolated replay before production.
