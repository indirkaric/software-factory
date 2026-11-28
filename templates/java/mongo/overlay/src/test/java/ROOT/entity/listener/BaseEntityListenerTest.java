package {{rootPackage}}.entity.listener;

import {{rootPackage}}.entity.{{Domain}};
import {{rootPackage}}.service.audit.AuditContext;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.extension.ExtendWith;
import org.mockito.Mock;
import org.mockito.junit.jupiter.MockitoExtension;
import org.springframework.data.mongodb.core.mapping.event.BeforeConvertEvent;

import java.util.Date;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;
import static org.mockito.Mockito.when;

@ExtendWith(MockitoExtension.class)
class BaseEntityListenerTest {

    private static final Date NOW = new Date(1_700_000_000_000L);

    @Mock
    private AuditContext auditContext;

    private BaseEntityListener listener;

    @BeforeEach
    void setUp() {
        listener = new BaseEntityListener(auditContext);
    }

    @Test
    void shouldFillCreatedFieldsOnFirstSave() {
        when(auditContext.resolveActor()).thenReturn("user-1");
        when(auditContext.now()).thenReturn(NOW);
        {{Domain}} entity = new {{Domain}}();

        listener.onBeforeConvert(new BeforeConvertEvent<>(entity, "{{domain_table}}"));

        assertThat(entity.getCreatedBy()).isEqualTo("user-1");
        assertThat(entity.getCreatedUtc()).isEqualTo(NOW);
        assertThat(entity.getUpdatedBy()).isNull();
    }

    @Test
    void shouldFillUpdatedFieldsOnLaterSave() {
        when(auditContext.resolveActor()).thenReturn("user-2");
        when(auditContext.now()).thenReturn(NOW);
        {{Domain}} entity = new {{Domain}}();
        entity.setId("65f0c0ffee0000000000abcd");
        entity.setCreatedBy("user-1");

        listener.onBeforeConvert(new BeforeConvertEvent<>(entity, "{{domain_table}}"));

        assertThat(entity.getCreatedBy()).isEqualTo("user-1");
        assertThat(entity.getUpdatedBy()).isEqualTo("user-2");
        assertThat(entity.getUpdatedUtc()).isEqualTo(NOW);
    }

    @Test
    void shouldRejectMissingArguments() {
        assertThatThrownBy(() -> new BaseEntityListener(null)).isInstanceOf(IllegalArgumentException.class);
        assertThatThrownBy(() -> listener.onBeforeConvert(null)).isInstanceOf(IllegalArgumentException.class);
    }
}
