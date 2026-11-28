package {{rootPackage}}.entity.common;

import lombok.Data;
import lombok.EqualsAndHashCode;
import lombok.ToString;

import java.util.Date;

/**
 * Audit fields, filled by {@code BaseEntityListener} before every save.
 */
@Data
@EqualsAndHashCode(callSuper = true)
@ToString(callSuper = true)
public abstract class AuditEntity extends InternalEntity {

    /** Field name, for queries and sorting. */
    public static final String CREATED_UTC = "createdUtc";

    private String createdBy;

    private Date createdUtc;

    private String updatedBy;

    private Date updatedUtc;
}
