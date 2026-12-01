from tbhbdev.loop_conform import criteria

CATALOG: criteria.Catalog = {
    "criteria": [
        {"id": "A", "level": "SHOULD", "checks": ["K1"]},
        {"id": "B", "level": "MUST", "checks": ["K2", "K3"]},
        {"id": "C", "level": "MUST", "checks": ["K3"]},
    ],
    "checks": [
        {"id": "K1", "criteria": ["A"], "input": "pull request body"},
        {"id": "K2", "criteria": ["B"], "input": "commit message"},
        {"id": "K3", "criteria": ["A", "C"], "input": "diff"},
    ],
}


def test_checks_refer_to_existing_criteria() -> None:
    data = criteria.load()
    ids = {c["id"] for c in data["criteria"]}
    assert all(set(check["criteria"]) <= ids for check in data["checks"])


def test_must_checks_keep_check_order() -> None:
    assert [c["id"] for c in criteria.must_checks(CATALOG)] == ["K2", "K3"]
