package {{rootPackage}}.entity;

import {{rootPackage}}.entity.common.ExternalEntity;
import lombok.Data;
import lombok.EqualsAndHashCode;
import lombok.ToString;
import org.springframework.data.mongodb.core.mapping.Document;

/**
 * {{Domain}}: the reference document. Internal {@code id}, public {@code entityId} and the audit fields
 * come from {@link ExternalEntity}; {@code BaseEntityListener} fills the audit fields.
 */
@Data
@EqualsAndHashCode(callSuper = true)
@ToString(callSuper = true)
@Document(collection = "{{domain_table}}")
public class {{Domain}} extends ExternalEntity {

    /** Field name, for queries and sorting. */
    public static final String NAME = "name";

    /** Field name, for queries and sorting. */
    public static final String DESCRIPTION = "description";

    /** Field name, for queries and sorting. */
    public static final String STATUS = "status";

    private String name;

    private String description;

    private Short status;
}
