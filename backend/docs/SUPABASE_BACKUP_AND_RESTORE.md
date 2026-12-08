# Supabase logical backup (free-plan compatible)

This repository provides a manually triggered, encrypted PostgreSQL logical backup.
It does **not** modify the Supabase database and does not run migrations.

## Required GitHub Actions secrets

Configure these in the repository's **Settings → Secrets and variables → Actions**:

- `SUPABASE_DB_URL`: PostgreSQL connection URI for the trading project
  `xpwtplmbhmpiqslbxuzq`. Use the Supabase **Session pooler** connection string
  (not the transaction pooler). The password must be URL-encoded when required.
- `BACKUP_ENCRYPTION_PASSPHRASE`: a long, unique passphrase used to encrypt the
  archive with GnuPG AES-256. Store it in a password manager. Do not commit it or send it
  in chat. Losing it makes the backup unrecoverable.

Do not use the ERP project `llrgiomzyryyswzxtfan`.

## Run

1. Add both secrets.
2. After the workflow file is present on the repository's default branch (via a reviewed PR), open **Actions → Supabase encrypted logical backup**.
3. Select **Run workflow** on the approved branch.
4. Wait for the job to finish successfully.
5. Download the artifact named `alqasemy-trader-supabase-backup-<run-id>`.
6. Keep a second copy outside GitHub (for example, encrypted local storage).

The artifact contains a GnuPG-encrypted PostgreSQL custom-format dump, SHA-256 checksum,
and manifest. GitHub artifact retention is 90 days; it is not permanent archival
storage. Download it and store it independently.

## What is and is not covered

- `pg_dump` captures database schemas, table data, indexes, constraints, policies,
  functions, and triggers that are part of the database dump.
- The workflow checks that PostgreSQL can list the archive's table-of-contents
  before encrypting it, then computes a checksum.
- Supabase Storage object bytes are not stored in PostgreSQL and are **not** included.
  Export Storage objects separately if the project uses them.
- Database cluster roles and provider-managed configuration are not a portable
  part of this dump. Review roles, grants, extensions, Auth configuration, and
  Supabase-specific dependencies before restoring.
- This is a logical archive validation, **not** a completed restore drill. Before
  production migrations, restore the archive into an isolated compatible database
  and verify row counts and application-critical queries.

## Restore outline (isolated target only)

1. Download the encrypted artifact and verify `SHA256SUMS`.
2. Decrypt with the same passphrase using `gpg --batch --pinentry-mode loopback --passphrase-file <passphrase-file> --decrypt`.
3. Inspect with `pg_restore --list`.
4. Restore into a disposable PostgreSQL/Supabase target compatible with the source
   PostgreSQL major version and required extensions.
5. Validate table counts, foreign keys, sequences, RLS policies, functions, and
   application reads before considering any production change.

Never restore this archive over the live production database as a test.
