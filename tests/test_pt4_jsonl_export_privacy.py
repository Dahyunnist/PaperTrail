from papertrail import web


def test_search_export_hashes_caller_supplied_query_id():
    supplied_id = "synthetic-secret-token-for-export-check"

    exported_id = web._safe_export_query_id(supplied_id)

    assert exported_id != supplied_id
    assert supplied_id not in exported_id
    assert len(exported_id) == 64
    assert exported_id == web._safe_export_query_id(supplied_id)
