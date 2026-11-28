---
name: mongo-conventions
description: Use in a MongoDB service (CLAUDE.md says "Database: MongoDB") when creating or changing a document, its fields, indexes, embedded objects, a data change, or anything that would be an entity or Liquibase changeset in a Postgres service.
---

This service stores its data in **MongoDB** through Spring Data MongoDB (`MongoTemplate`). There is
no JPA, no Liquibase, no datasource routing and no transaction manager. Where another skill talks
about entities, changesets, the Criteria API or `@Transactional`, this skill wins.

## Documents

- `entity/<Name>.java` extends `entity/common/ExternalEntity`: internal `id` (`@Id String`, the
  ObjectId, never exposed), public `entityId` (`@Indexed(unique = true)`), and the audit fields
  from `AuditEntity`. `@Document(collection = "<snake_case>")`, Lombok `@Data`,
  `@EqualsAndHashCode(callSuper = true)`, `@ToString(callSuper = true)`.
- Every field a query, filter or sort uses has a `public static final String` name constant on
  the document (`NAME = "name"`); repositories use the constants, never string literals.
  Field names are camelCase Java names; `@Field("...")` only when an existing collection differs.
- Embedded objects (a list of skills, an address) are plain classes in `entity/<name>/` (no
  `@Document`, no id unless the API addresses them), held as fields or `List<…>` of the document.
  Reference another document only by its `entityId` (a `String`), never `@DBRef`.
- Status-like fields are `Short` with values in `Constants.Status`. Dates are `java.util.Date`.
- `entityId` comes from `IEntityIdGeneratorService` (7 upper-case alphanumerics, retried while
  taken), never from MongoDB or the client.
- `entity/listener/BaseEntityListener` (a Mongo `BeforeConvertEvent` listener) fills
  `createdBy`/`createdUtc` on the first save and `updatedBy`/`updatedUtc` on every later save,
  from `AuditContext`. Don't set them by hand.

## Indexes and data changes (instead of Liquibase)

- Indexes are declared on the document: `@Indexed`, `@Indexed(unique = true)`,
  `@CompoundIndex(def = "{'userId': 1, 'version': -1}")` on the class.
  `spring.data.mongodb.auto-index-creation: true` creates them at startup. Every new filter or
  sort field that a list query uses on a large collection gets an index.
- Schema changes are additive: a new field is optional (readers handle `null` for old
  documents). Renaming or removing a field, changing its type, or rewriting existing documents is
  a data migration and needs a human (the approver escalates).
- Seed data never goes into the code path of a request. If a job needs data, the spec's local
  check creates it through the API.

## Repositories

`repository-conventions` (the Mongo version in this repo): `MongoTemplate`, `Query`/`Criteria`,
projections mapped with `query(<Doc>.class).as(<Projection>.class)`. Never extend
`MongoRepository` in the contract, never build a query from a JSON string with request values,
and match user text only through `SortHelper.containsPattern` / `exactPattern` (regex-quoted).

## Services and consistency

- No `@Transactional` anywhere (there is no transaction manager; it fails at startup).
- No dirty checking: a modify service loads the document, validates, sets the fields and calls
  `repository.save(entity)`. Tests verify that `save` is called, and not called when the
  validator fails.
- One document is written atomically. Work that must change several documents together either
  keeps them in one document (embed), or uses a single `updateMulti` / `findAndModify` with a
  criteria that makes it safe to repeat. Say which in the spec when it matters.
- Versioned data (several versions of one `entityId`) uses a `version` field and a unique
  compound index on (`entityId`, `version`) instead of the unique `entityId` index.

## Local run and tests

- `application.yaml` `spring.data.mongodb.uri` points at the development repo's MongoDB
  (`mongodb.factory.local:27017`, user `<db>_app`); `dev-mongo` starts it. The factory's local
  check runs the service against its own empty database `sfv_<service>_<job>`.
- Unit tests mock the repository. The repository package is excluded from JaCoCo and proved by
  the local check, so every query a feature adds must be reached by a call in the spec's
  `## Local check`.
