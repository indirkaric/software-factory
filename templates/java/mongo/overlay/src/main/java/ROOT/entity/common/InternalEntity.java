package {{rootPackage}}.entity.common;

import lombok.Data;
import org.springframework.data.annotation.Id;

import java.io.Serializable;

/**
 * MongoDB {@code _id} (an ObjectId as hex string, assigned on the first save), never exposed over the API.
 */
@Data
public abstract class InternalEntity implements Serializable {

    @Id
    private String id;
}
