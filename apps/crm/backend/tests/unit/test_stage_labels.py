from app.domain.stages import STAGE_LABEL_RU, Stage, lead_number


def test_every_stage_has_russian_label() -> None:
    assert set(STAGE_LABEL_RU) == {s.value for s in Stage}


def test_lead_number_is_padded() -> None:
    assert lead_number(42) == "L-0042"
