from appl.ingestion.wallet_b2 import paged


class Pages:
    def __init__(self, pages): self.pages = iter(pages)
    def get_json(self, url, params): return next(self.pages)


def test_repeated_cursor_is_incomplete_not_a_complete_history():
    page = {'data': [{'x': 1}], 'pagination': {'has_more': True, 'next_cursor': 'same'}}
    rows, truncated = paged(Pages([page, page]), '/v2/trades', {}, 10, ('x',))
    assert truncated and len(rows) == 2


def test_missing_cursor_with_claimed_more_is_incomplete():
    rows, truncated = paged(Pages([{'data': [{'x': 1}], 'pagination': {'has_more': True}}]), '/v2/trades', {}, 10, ('x',))
    assert truncated and len(rows) == 1


def test_explicit_end_of_pagination_is_complete():
    rows, truncated = paged(Pages([{'data': [{'x': 1}], 'pagination': {'has_more': False}}]), '/v2/trades', {}, 10, ('x',))
    assert not truncated and len(rows) == 1


def test_short_page_without_pagination_metadata_does_not_prove_completeness():
    rows, truncated = paged(Pages([[{'x': 1}]]), '/v2/trades', {}, 10, ('x',))
    assert truncated and len(rows) == 1
