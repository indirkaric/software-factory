package {{rootPackage}}.entity.listener;

import {{rootPackage}}.entity.common.AuditEntity;
import {{rootPackage}}.service.audit.AuditContext;
import {{rootPackage}}.util.Check;
import org.springframework.data.mongodb.core.mapping.event.AbstractMongoEventListener;
import org.springframework.data.mongodb.core.mapping.event.BeforeConvertEvent;
import org.springframework.stereotype.Component;

/**
 * Fills the audit fields before a document is written: created* on the first save (no {@code id}
 * yet), updated* on every later one.
 */
@Component
public class BaseEntityListener extends AbstractMongoEventListener<AuditEntity> {

    private final AuditContext auditContext;

    /**
     * Constructor with dependency injection.
     *
     * @param auditContext who and when
     */
    public BaseEntityListener(final AuditContext auditContext) {
        Check.isNotNull(auditContext, "auditContext");

        this.auditContext = auditContext;
    }

    /**
     * Designed for extension.
     *
     * @param event the document about to be converted and saved
     */
    @Override
    public void onBeforeConvert(final BeforeConvertEvent<AuditEntity> event) {
        Check.isNotNull(event, "event");

        AuditEntity entity = event.getSource();
        if (entity.getId() == null) {
            entity.setCreatedBy(auditContext.resolveActor());
            entity.setCreatedUtc(auditContext.now());
        } else {
            entity.setUpdatedBy(auditContext.resolveActor());
            entity.setUpdatedUtc(auditContext.now());
        }
    }
}
