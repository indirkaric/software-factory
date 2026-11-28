package {{rootPackage}}.util;

import {{rootPackage}}.constants.Constants;
import org.junit.jupiter.api.Test;
import org.springframework.data.domain.PageRequest;
import org.springframework.data.domain.Sort;

import java.util.Set;
import java.util.regex.Pattern;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

class SortHelperTest {

    private static final Set<String> SORTABLE = Set.of("name");

    @Test
    void shouldSortByEntityIdWhenUnsorted() {
        Sort sort = SortHelper.getSort(PageRequest.of(0, 1), SORTABLE);

        assertThat(sort).containsExactly(Sort.Order.asc(Constants.ENTITY_ID));
    }

    @Test
    void shouldAppendEntityIdAfterRequestedSort() {
        Sort sort = SortHelper.getSort(PageRequest.of(0, 1, Sort.by(Sort.Order.desc("name"))), SORTABLE);

        assertThat(sort).containsExactly(Sort.Order.desc("name"), Sort.Order.asc(Constants.ENTITY_ID));
    }

    @Test
    void shouldMapIdToEntityIdOnce() {
        Sort sort = SortHelper.getSort(PageRequest.of(0, 1, Sort.by(Sort.Order.desc("id"))), SORTABLE);

        assertThat(sort).containsExactly(Sort.Order.desc(Constants.ENTITY_ID));
    }

    @Test
    void shouldRejectUnsupportedProperty() {
        PageRequest pageable = PageRequest.of(0, 1, Sort.by("password"));

        assertThatThrownBy(() -> SortHelper.getSort(pageable, SORTABLE))
                .isInstanceOf(IllegalArgumentException.class)
                .hasMessageContaining("password");
    }

    @Test
    void shouldMatchUserTextLiterally() {
        Pattern contains = Pattern.compile(SortHelper.containsPattern("a.*(b"), Pattern.CASE_INSENSITIVE);

        assertThat(contains.matcher("xA.*(Bx").find()).isTrue();
        assertThat(contains.matcher("aXXb").find()).isFalse();
    }

    @Test
    void shouldMatchWholeFieldForExactPattern() {
        Pattern exact = Pattern.compile(SortHelper.exactPattern("Name"), Pattern.CASE_INSENSITIVE);

        assertThat(exact.matcher("name").matches()).isTrue();
        assertThat(exact.matcher("names").find()).isFalse();
    }

    @Test
    void shouldRejectMissingArguments() {
        assertThatThrownBy(() -> SortHelper.getSort(null, SORTABLE)).isInstanceOf(IllegalArgumentException.class);
        assertThatThrownBy(() -> SortHelper.containsPattern(null)).isInstanceOf(IllegalArgumentException.class);
        assertThatThrownBy(() -> SortHelper.exactPattern(null)).isInstanceOf(IllegalArgumentException.class);
    }
}
