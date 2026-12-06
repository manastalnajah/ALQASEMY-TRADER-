# EA v15.5 integration patch notes

The full EA source is maintained separately from this patch note. Apply the following payload contract changes to `alakelEA.v15.mq5` before using `SyncScope = EA_POSITIONS_ONLY`.

## Positions snapshot

Include the scope explicitly in the request body:

```mql5
string sync_scope = (SyncScope == EA_POSITIONS_ONLY)
   ? "EA_POSITIONS_ONLY" : "ALL_ACCOUNT_POSITIONS";
string body = StringFormat(
   "{\"account_number\":%I64d,\"ea_id\":\"%s\",\"magic\":%I64d,\"sync_scope\":\"%s\",\"positions\":[%s]}",
   login, EscapeJson(EAId), Magic, sync_scope, positions
);
```

## Pending-orders snapshot

Use the same `sync_scope` field in the pending-orders request body:

```mql5
string sync_scope = (SyncScope == EA_POSITIONS_ONLY)
   ? "EA_POSITIONS_ONLY" : "ALL_ACCOUNT_POSITIONS";
string body = StringFormat(
   "{\"account_number\":%I64d,\"ea_id\":\"%s\",\"magic\":%I64d,\"sync_scope\":\"%s\",\"orders\":[%s]}",
   login, EscapeJson(EAId), Magic, sync_scope, orders
);
```

The backend requires `magic` whenever the scope is `EA_POSITIONS_ONLY`; it then limits stale-row cleanup to that magic number. The default remains `ALL_ACCOUNT_POSITIONS` for backward compatibility.

## Secret handling

Keep `EAToken` as a deployment input and set it to the same secret configured as `MT5_API_KEY` in the backend environment. Do not commit a real token.

## Local artifact status

The working EA source at `/mnt/data/alakelEA.v15.mq5` has the placeholder token, strict account+heartbeat success check, and explicit `sync_scope` fields. This note is not a substitute for committing the full EA source; the source upload must be performed from a trusted file-transfer path to avoid truncation or accidental replacement with another file.
