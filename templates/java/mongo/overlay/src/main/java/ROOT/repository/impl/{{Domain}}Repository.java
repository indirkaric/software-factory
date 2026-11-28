package {{rootPackage}}.repository.impl;

import {{rootPackage}}.constants.Constants;
import {{rootPackage}}.entity.common.AuditEntity;
import {{rootPackage}}.entity.{{Domain}};
import {{rootPackage}}.repository.I{{Domain}}Repository;
import {{rootPackage}}.repository.projection.{{Domain}}ItemProjection;
import {{rootPackage}}.repository.projection.{{Domain}}Projection;
import {{rootPackage}}.service.model.{{Domain}}ListFilter;
import {{rootPackage}}.util.Check;
import {{rootPackage}}.util.SortHelper;
import {{rootPackage}}.util.StringHelper;
import org.springframework.data.domain.Page;
import org.springframework.data.domain.PageImpl;
import org.springframework.data.domain.Pageable;
import org.springframework.data.mongodb.core.MongoTemplate;
import org.springframework.data.mongodb.core.query.Criteria;
import org.springframework.data.mongodb.core.query.Query;
import org.springframework.stereotype.Repository;

import java.util.ArrayList;
import java.util.List;
import java.util.Optional;
import java.util.Set;

/**
 * {@link MongoTemplate} with {@link Query} / {@link Criteria}. Field names come from the constants on
 * the document classes, never from string literals here. Reads map straight into the projection
 * records ({@code query(..).as(..)}), which also limits the fields MongoDB returns.
 */
@Repository
public class {{Domain}}Repository implements I{{Domain}}Repository {

    /** What a client may sort by besides {@code id}; anything else is a 400. */
    private static final Set<String> SORTABLE = Set.of(
            {{Domain}}.NAME, {{Domain}}.STATUS, AuditEntity.CREATED_UTC);

    private final MongoTemplate mongoTemplate;

    /**
     * Constructor with dependency injection.
     *
     * @param mongoTemplate MongoDB template
     */
    public {{Domain}}Repository(final MongoTemplate mongoTemplate) {
        Check.isNotNull(mongoTemplate, "mongoTemplate");

        this.mongoTemplate = mongoTemplate;
    }

    /**
     * Count first with the same criteria; the page query runs only when there is something to read.
     * Designed for extension.
     *
     * @param filter filter, every field optional
     * @param pageable page, size and sort
     * @return page of list items with the total count
     */
    @Override
    public Page<{{Domain}}ItemProjection> findPagedList(final {{Domain}}ListFilter filter,
                                                        final Pageable pageable) {
        Check.isNotNull(filter, "filter");
        Check.isNotNull(pageable, "pageable");

        long total = mongoTemplate.count(new Query(criteria(filter)), {{Domain}}.class);
        if (total == 0) {
            return new PageImpl<>(List.of(), pageable, 0);
        }

        Query query = new Query(criteria(filter))
                .with(SortHelper.getSort(pageable, SORTABLE))
                .skip(pageable.getOffset())
                .limit(pageable.getPageSize());

        List<{{Domain}}ItemProjection> items = mongoTemplate.query({{Domain}}.class)
                .as({{Domain}}ItemProjection.class)
                .matching(query)
                .all();

        return new PageImpl<>(items, pageable, total);
    }

    /**
     * Designed for extension.
     *
     * @param entityId public id
     * @return the projection, empty when there is no such document
     */
    @Override
    public Optional<{{Domain}}Projection> findProjectionByEntityId(final String entityId) {
        Check.isNotEmpty(entityId, "entityId");

        return mongoTemplate.query({{Domain}}.class)
                .as({{Domain}}Projection.class)
                .matching(byEntityId(entityId))
                .first();
    }

    /**
     * Designed for extension.
     *
     * @param entityId public id
     * @return the document, empty when there is no such document
     */
    @Override
    public Optional<{{Domain}}> findByEntityId(final String entityId) {
        Check.isNotEmpty(entityId, "entityId");

        return Optional.ofNullable(mongoTemplate.findOne(byEntityId(entityId), {{Domain}}.class));
    }

    /**
     * Designed for extension.
     *
     * @param entityId public id
     * @return true when a document has this id
     */
    @Override
    public boolean existsByEntityId(final String entityId) {
        Check.isNotEmpty(entityId, "entityId");

        return mongoTemplate.exists(byEntityId(entityId), {{Domain}}.class);
    }

    /**
     * Designed for extension.
     *
     * @param name name
     * @param excludedEntityId a document to ignore, or null
     * @return true when another document has this name
     */
    @Override
    public boolean existsByName(final String name, final String excludedEntityId) {
        Check.isNotEmpty(name, "name");

        Criteria criteria = Criteria.where({{Domain}}.NAME).regex(SortHelper.exactPattern(name), "i");
        if (excludedEntityId != null) {
            criteria = criteria.and(Constants.ENTITY_ID).ne(excludedEntityId);
        }

        return mongoTemplate.exists(new Query(criteria), {{Domain}}.class);
    }

    /**
     * Designed for extension.
     *
     * @param entity new or changed document
     */
    @Override
    public void save(final {{Domain}} entity) {
        Check.isNotNull(entity, "entity");

        mongoTemplate.save(entity);
    }

    /**
     * Designed for extension.
     *
     * @param entity document to delete
     */
    @Override
    public void delete(final {{Domain}} entity) {
        Check.isNotNull(entity, "entity");

        mongoTemplate.remove(entity);
    }

    private static Query byEntityId(final String entityId) {
        return new Query(Criteria.where(Constants.ENTITY_ID).is(entityId));
    }

    // One builder for the page and the count query, so both always filter alike.
    private static Criteria criteria(final {{Domain}}ListFilter filter) {
        List<Criteria> criteria = new ArrayList<>();

        if (filter.ids() != null && !filter.ids().isEmpty()) {
            criteria.add(Criteria.where(Constants.ENTITY_ID).in(filter.ids()));
        }

        if (filter.status() != null) {
            criteria.add(Criteria.where({{Domain}}.STATUS).is(filter.status()));
        }

        if (!StringHelper.isEmpty(filter.textSearch())) {
            String pattern = SortHelper.containsPattern(filter.textSearch().trim());
            criteria.add(new Criteria().orOperator(
                    Criteria.where({{Domain}}.NAME).regex(pattern, "i"),
                    Criteria.where({{Domain}}.DESCRIPTION).regex(pattern, "i")));
        }

        return criteria.isEmpty() ? new Criteria() : new Criteria().andOperator(criteria);
    }
}
