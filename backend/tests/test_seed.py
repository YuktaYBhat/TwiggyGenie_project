import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from app.db.database import session_scope
from app.db.models import Dish, Restaurant, User
from app.db.seed import seed


@pytest.fixture(scope="module", autouse=True)
def database():
    seed()


def count(model) -> int:
    with session_scope() as db:
        return db.scalar(select(func.count()).select_from(model))


def test_whole_dataset_is_loaded():
    assert (count(Restaurant), count(Dish)) == (120, 3000)


def test_seeding_twice_adds_nothing():
    seed()
    assert (count(Restaurant), count(Dish)) == (120, 3000)


def test_ids_used_by_the_graders_are_kept():
    with session_scope() as db:
        assert db.get(Restaurant, "R001").city == "Bengaluru"
        assert db.get(Dish, "D0001").restaurant_id == "R001"


def test_allergens_load_as_a_list():
    with session_scope() as db:
        assert db.get(Dish, "D0003").allergens == ["gluten", "tree_nut"]


def test_a_dish_cannot_point_at_a_missing_restaurant():
    with pytest.raises(IntegrityError):
        with session_scope() as db:
            db.add(Dish(id="D9999", restaurant_id="R999", name="x", veg_type="veg",
                        jain_friendly=False, spice_level=0, allergens=[], price=1,
                        prep_minutes=1, rating=1.0))


def test_a_failed_transaction_saves_nothing():
    before = count(User)
    with pytest.raises(RuntimeError):
        with session_scope() as db:
            db.add(User(city="Pune", lat=18.5, lng=73.8, diet="veg"))
            db.flush()
            raise RuntimeError("something went wrong halfway")
    assert count(User) == before
