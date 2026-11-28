package {{rootPackage}}.util;

import {{rootPackage}}.constants.Constants;
import org.springframework.data.domain.Pageable;
import org.springframework.data.domain.Sort;

import java.util.ArrayList;
import java.util.List;
import java.util.Set;
import java.util.regex.Pattern;

/**
 * Turns a {@link Pageable}'s sort into a MongoDB {@link Sort}, and user text into safe regex patterns.
 */
public final class SortHelper {

    private static final String ID = "id";

    private SortHelper() {
    }

    /**
     * Sort for a paged query. {@code id} means {@code entityId}: the database id is never exposed.
     * Only {@code sortable} fields are accepted, so a client can't sort by any field it guesses;
     * anything else is a 400. {@code entityId} is always the last order, so documents with equal
     * values keep a stable order across pages.
     *
     * @param pageable page request with an optional sort, e.g. {@code ?sort=name,desc}
     * @param sortable document field names a client may sort by (use the constants on the documents)
     * @return sort, never unsorted
     */
    public static Sort getSort(final Pageable pageable, final Set<String> sortable) {
        Check.isNotNull(pageable, "pageable");
        Check.isNotNull(sortable, "sortable");

        List<Sort.Order> orders = new ArrayList<>();
        boolean byEntityId = false;
        for (Sort.Order order : pageable.getSort()) {
            String property = ID.equalsIgnoreCase(order.getProperty()) ? Constants.ENTITY_ID : order.getProperty();
            if (!Constants.ENTITY_ID.equals(property) && !sortable.contains(property)) {
                throw new IllegalArgumentException("Sorting by '" + order.getProperty() + "' is not supported.");
            }

            orders.add(new Sort.Order(order.getDirection(), property));
            byEntityId = byEntityId || Constants.ENTITY_ID.equals(property);
        }

        if (!byEntityId) {
            orders.add(Sort.Order.asc(Constants.ENTITY_ID));
        }

        return Sort.by(orders);
    }

    /**
     * User text as a regex that matches it literally anywhere in a field (use with option {@code i}).
     *
     * @param text user text
     * @return quoted pattern, so {@code .*} or {@code (} in the text are no regex
     */
    public static String containsPattern(final String text) {
        Check.isNotNull(text, "text");

        return Pattern.quote(text);
    }

    /**
     * User text as a regex that matches the whole field literally (use with option {@code i} for a
     * case-insensitive equality).
     *
     * @param text user text
     * @return anchored, quoted pattern
     */
    public static String exactPattern(final String text) {
        Check.isNotNull(text, "text");

        return "^" + Pattern.quote(text) + "$";
    }
}
