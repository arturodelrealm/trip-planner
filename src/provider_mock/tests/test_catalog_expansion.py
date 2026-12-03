from datetime import date, timedelta
from decimal import Decimal

from provider_mock.catalog import Catalog, Template, expand, load_catalog
from provider_mock.settings import DEFAULT_CATALOG

CATALOG = load_catalog(DEFAULT_CATALOG)


def template(template_id: str) -> Template:
    found = CATALOG.template(template_id)
    assert found is not None
    return found


def test_fixture_catalog_covers_every_category_and_several_suppliers() -> None:
    assert {t.category.value for t in CATALOG.templates} == {
        "transport",
        "accommodation",
        "activity",
    }
    assert len(CATALOG.suppliers) >= 3


def test_stay_price_is_the_total_for_all_nights_and_travelers() -> None:
    # 180.00 per night for the first traveler + 40.00 per extra traveler, 3 nights, 2 travelers.
    draft = expand(
        CATALOG, template("altiplano-atacama-adobe"), date(2031, 1, 10), date(2031, 1, 13), 2
    )
    assert draft is not None
    assert draft.price == Decimal("660.00")
    assert draft.starts_at.isoformat() == "2031-01-10T15:00:00-03:00"
    assert draft.ends_at.isoformat() == "2031-01-13T11:00:00-03:00"


def test_stay_needs_at_least_one_night() -> None:
    day = date(2031, 1, 10)
    assert expand(CATALOG, template("altiplano-atacama-adobe"), day, day, 2) is None


def test_offers_never_exceed_the_template_party_size() -> None:
    assert (
        expand(
            CATALOG, template("altiplano-atacama-adobe"), date(2031, 1, 10), date(2031, 1, 12), 5
        )
        is None
    )


def test_santiago_offsets_follow_daylight_saving_time() -> None:
    flight = template("andes-scl-atacama-am")
    summer = expand(CATALOG, flight, date(2031, 1, 10), date(2031, 1, 10), 1)
    winter = expand(CATALOG, flight, date(2031, 7, 10), date(2031, 7, 10), 1)
    assert summer is not None and winter is not None
    assert summer.starts_at.utcoffset() == timedelta(hours=-3)
    assert winter.starts_at.utcoffset() == timedelta(hours=-4)


def test_magallanes_keeps_utc_minus_three_all_year() -> None:
    flight = template("andes-scl-natales-am")
    winter = expand(CATALOG, flight, date(2031, 7, 10), date(2031, 7, 10), 1)
    assert winter is not None
    assert winter.starts_at.utcoffset() == timedelta(hours=-4)  # departs Santiago
    assert winter.ends_at.utcoffset() == timedelta(hours=-3)  # arrives in Puerto Natales


def test_offer_that_ends_after_the_window_is_not_returned() -> None:
    # The stargazing tour starts at 21:00 and ends after midnight.
    tour = template("desierto-stargazing")
    day = date(2031, 1, 10)
    assert expand(CATALOG, tour, day, day, 1) is None
    assert expand(CATALOG, tour, day, day + timedelta(days=1), 1) is not None


def test_offer_id_is_stable_for_the_same_search_and_differs_for_another() -> None:
    flight = template("andes-scl-atacama-am")
    first = expand(CATALOG, flight, date(2031, 1, 10), date(2031, 1, 12), 2)
    again = expand(CATALOG, flight, date(2031, 1, 10), date(2031, 1, 12), 2)
    other = expand(CATALOG, flight, date(2031, 1, 10), date(2031, 1, 12), 3)
    assert first is not None and again is not None and other is not None
    assert first.id == again.id != other.id


def test_catalog_rejects_templates_with_unknown_places() -> None:
    raw = CATALOG.model_dump(mode="json")
    raw["templates"][0]["destination"] = "Atlantis"
    try:
        Catalog.model_validate(raw)
    except ValueError as exc:
        assert "unknown place" in str(exc)
    else:
        raise AssertionError("catalog with an unknown place was accepted")
