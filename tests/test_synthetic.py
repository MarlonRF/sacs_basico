from sacs_core.synthetic import generate_alerts


def test_synthetic_generation_is_deterministic():
    first = generate_alerts(seed=123, days=2, municipalities=2)
    second = generate_alerts(seed=123, days=2, municipalities=2)

    assert [alert.model_dump(mode="json") for alert in first] == [
        alert.model_dump(mode="json") for alert in second
    ]
    assert len(first) == 4


def test_synthetic_generation_uses_contract_fields():
    alert = generate_alerts(seed=123, days=1, municipalities=1)[0]

    assert alert.municipality_code == "1100205"
    assert alert.municipality_name == "Porto Velho"
    assert alert.temperature_c > 0
    assert alert.heat_index_c >= alert.temperature_c

