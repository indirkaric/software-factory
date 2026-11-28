---
name: repository-conventions
description: Use when creating or modifying the repository layer (I<Domain>Repository interface, its MongoTemplate impl, a projection or a list filter) in this MongoDB service.
---

The reference is the skeleton's `{{Domain}}` module (`repository/`, `repository/impl/`,
`repository/projection/`, `service/model/<Domain>ListFilter`): copy its shape, rename, then adapt.
Documents, indexes and consistency rules are in `mongo-conventions`.

## Contract: `repository/I<Domain>Repository`

- Hand-written, root-level, never under `modules/`. It does **not** extend `MongoRepository`:
  callers see only domain-named methods.
- Reads return projections, writes load the document:
  - `Page<<Domain>ItemProjection> findPagedList(<Domain>ListFilter filter, Pageable pageable)`
  - `Optional<<Domain>Projection> findProjectionByEntityId(String entityId)` (detail)
  - `Optional<<Domain>> findByEntityId(String entityId)` (only for modify/delete)
  - `boolean existsByEntityId(String)`, `boolean existsBy<Field>(…, String excludedEntityId)`
  - `void save(<Domain>)` (insert, or replace after a change: there is no dirty checking),
    `void delete(<Domain>)`; partial updates of many documents as named methods
    (`void softDeleteByUserId(String)`) built on `updateMulti`.
- `Optional` for "maybe one", never `null`.
- The filter is a record in `service/model/` (`<Domain>ListFilter(ids, status, textSearch)`),
  built by the list response creator. The repository never imports an API `model/` class.

## Impl: `repository/impl/<Domain>Repository` — MongoTemplate

- `@Repository`, constructor-injected `MongoTemplate` with `Check.isNotNull`.
- Field names only through the constants on the documents (`<Domain>.NAME`,
  `AuditEntity.CREATED_UTC`, `Constants.ENTITY_ID`), never string literals.
- Projections are records whose component names equal the document's field names; read them
  with `mongoTemplate.query(<Domain>.class).as(<X>Projection.class).matching(query)` and
  `.all()` / `.first()`, which also limits the returned fields. Select only what the read needs.
- Paged list, in this order:
  1. `long total = mongoTemplate.count(new Query(criteria(filter)), <Domain>.class)`.
  2. `total == 0` → `new PageImpl<>(List.of(), pageable, 0)` without running the page query.
  3. `new Query(criteria(filter)).with(SortHelper.getSort(pageable, SORTABLE))
     .skip(pageable.getOffset()).limit(pageable.getPageSize())`.
  4. `return new PageImpl<>(items, pageable, total)`.
- One private `criteria(filter)` builds the `Criteria` used by both the page and the count
  query, so they can never filter differently. One `if` per optional field:
  - list of ids → `Criteria.where(Constants.ENTITY_ID).in(ids)` (only when not empty)
  - exact value → `Criteria.where(<Domain>.STATUS).is(status)`
  - text search → `new Criteria().orOperator(where(NAME).regex(pattern, "i"), …)` with
    `pattern = SortHelper.containsPattern(text)` (regex-quoted, so user text is literal)
  - embedded list → `where("skills").in(values)` or `where("technologies.id").in(ids)` via constants
- Sorting: `SORTABLE` is a `Set` of field-name constants. `SortHelper.getSort` maps `id` to
  `entityId`, rejects anything not in the set with a 400, and always appends `entityId`.
- Existence: `mongoTemplate.exists(query, <Domain>.class)`. Case-insensitive uniqueness:
  `regex(SortHelper.exactPattern(value), "i")` plus `.and(ENTITY_ID).ne(excluded)` when modifying.
- Never concatenate request values into a JSON query string (`BasicQuery`) or a `$where`.
- `Check.isNotNull`/`isNotEmpty` on every public method's parameters. Every public method's
  Javadoc says `Designed for extension.`.
- The repository package is excluded from JaCoCo; it is proved by the factory's local check
  against MongoDB, so every query a feature adds must be reached by a call in the spec's
  `## Local check`.
