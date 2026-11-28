package {{rootPackage}}.repository.projection;

/**
 * One item of the {{domain}} list: only the fields the list shows. Read with
 * {@code mongoTemplate.query(..).as(..)}: component names equal the document field names.
 *
 * @param entityId public id
 * @param name name
 * @param status status, see {@code Constants.Status}
 */
public record {{Domain}}ItemProjection(String entityId, String name, Short status) {
}
