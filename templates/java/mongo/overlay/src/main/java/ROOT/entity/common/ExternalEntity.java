package {{rootPackage}}.entity.common;

import lombok.Data;
import lombok.EqualsAndHashCode;
import lombok.ToString;
import org.springframework.data.mongodb.core.index.Indexed;

/**
 * Adds the public {@code entityId}, the only id the API exposes; a unique index guards it.
 */
@Data
@EqualsAndHashCode(callSuper = true)
@ToString(callSuper = true)
public abstract class ExternalEntity extends AuditEntity {

    @Indexed(unique = true)
    private String entityId;
}
