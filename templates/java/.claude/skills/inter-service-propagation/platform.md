# Platform registry

The only source for other services' addresses and caller policies. A service's API contract
(the endpoints others call: method, path, response fields, error codes; the callers it accepts
with their authorities; its test users) is the `## Contract` section of its own CLAUDE.md, which
`sf-context` writes from the code: read it with `git -C ../<service> show origin/main:CLAUDE.md`.
To confirm a detail, read only that service's controllers, response models, `Constants` and seed
users, the same way (`git show origin/main:<path>`, `git log origin/main`, after `git fetch`).
Never read a sibling's working tree and never edit it.
`software-factory new` reads this table to reject a taken port or name, and appends every
service it creates (the factory repo commits and pushes the change).

`Unknown caller` = what the callee's `ServiceCommunicationIdFilter` grants a
`service-communication-id` it does not know. `nothing` means 403 until that repo adds the caller
to its `TRUSTED_CLIENTS` — an edit in that repo, made through an issue there.

| Service | Host alias | Port | Base URI | Unknown caller | Notes |
|---|---|---|---|---|---|

Reserved names (not services): development, keycloak, auth, db, database, aws, redis, azure, mongodb, mongo.

New services start at port 50001 and take the lowest free port at or above it.
