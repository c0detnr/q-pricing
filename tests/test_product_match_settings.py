import sqlite3
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from src.matching.matcher import match_field
from src.matching.models import EntityType, MatchAction
from src.web.api import router


def test_excluded_product_never_reaches_matching_candidates():
    db = sqlite3.connect(":memory:")
    db.row_factory = sqlite3.Row
    db.executescript("""
        ATTACH DATABASE ':memory:' AS ERP;
        CREATE TABLE ERP.urunler (urun_id INT, isim TEXT, sil INT, onay INT, recete INT);
        INSERT INTO ERP.urunler VALUES
            (125, 'Gaz Yağı Kerosene', 0, 1, 0),
            (126, 'Gazyağı İmalat Karışım', 0, 1, 0);
        CREATE TABLE product_match_exclusions (product_id INT PRIMARY KEY);
        INSERT INTO product_match_exclusions VALUES (126);
        CREATE TABLE entity_aliases (entity_type TEXT, alias_text_normalized TEXT, entity_id INT);
        INSERT INTO entity_aliases VALUES ('hammadde', 'gazyagi', 126);
    """)

    def fetch_all(sql, params=()):
        return [dict(row) for row in db.execute(sql.replace("%s", "?"), params)]

    def fetch_one(sql, params=()):
        return next(iter(fetch_all(sql, params)), None)

    with (
        patch("src.matching.db_loader.fetch_one", fetch_one),
        patch("src.matching.db_loader.fetch_all", fetch_all),
        patch("src.matching.matcher.fetch_one", fetch_one),
        patch("src.matching.matcher.llm_pick_candidate", return_value=None) as pick_candidate,
    ):
        result = match_field(EntityType.HAMMADDE, "gaz yağı")
        assert {candidate.entity_id for candidate in pick_candidate.call_args.args[2]} == {125}
        assert result.action == MatchAction.NEW_ENTITY
        assert result.matched_entity_id is None

        db.execute("DELETE FROM product_match_exclusions WHERE product_id = 126")
        result = match_field(EntityType.HAMMADDE, "gaz yağı")
        assert result.action == MatchAction.AUTO_ACCEPT
        assert result.matched_entity_id == 126

    db.close()


def test_manage_product_exclusion_and_keep_manual_search():
    app = FastAPI()
    app.include_router(router)
    client = TestClient(app)

    with (
        patch("src.web.api.fetch_one", return_value={"urun_id": 126}) as lookup,
        patch("src.web.api.execute_update") as write,
        patch("src.web.api.fetch_all") as read,
    ):
        url = "/api/v1/product-match-settings"
        assert client.put(f"{url}/126", json={"excluded": True}).json() == {"excluded": True}
        assert "INSERT INTO product_match_exclusions" in write.call_args.args[0]
        assert write.call_args.args[1] == (126,)

        read.return_value = [{"id": 126, "name": "Gazyağı İmalat Karışım", "excluded": 1}]
        assert client.get(url).json() == [
            {"id": 126, "name": "Gazyağı İmalat Karışım", "excluded": True},
        ]
        assert client.get(url, params={"q": "gaz yağı"}).json()[0]["excluded"] is True
        assert read.call_args.args[1] == ("%gazyağı%",)

        manual = client.get(
            "/api/v1/entities/search", params={"field_type": "hammadde", "q": "gazyağı"},
        )
        assert manual.json() == [{"id": 126, "name": "Gazyağı İmalat Karışım"}]
        assert "product_match_exclusions" not in read.call_args.args[0]

        assert client.put(f"{url}/126", json={"excluded": False}).json() == {"excluded": False}
        assert "DELETE FROM product_match_exclusions" in write.call_args.args[0]

        lookup.return_value = None
        assert client.put(f"{url}/127", json={"excluded": True}).status_code == 404
        assert write.call_count == 2


def test_recipe_product_can_be_found_and_excluded():
    app = FastAPI()
    app.include_router(router)
    client = TestClient(app)

    def fetch_all(sql, params=()):
        with sqlite3.connect(":memory:") as db:
            db.row_factory = sqlite3.Row
            db.executescript("""
                ATTACH DATABASE ':memory:' AS ERP;
                CREATE TABLE ERP.urunler (urun_id INT, isim TEXT, sil INT, onay INT, recete INT);
                INSERT INTO ERP.urunler VALUES (2362, 'ÜNKİM MEG ', 0, 1, 2880);
                CREATE TABLE product_match_exclusions (product_id INT PRIMARY KEY);
            """)
            return [dict(row) for row in db.execute(sql.replace("%s", "?"), params)]

    with (
        patch("src.web.api.fetch_all", fetch_all),
        patch("src.web.api.fetch_one", lambda sql, params: fetch_all(sql, params)[0]),
        patch("src.web.api.execute_update") as write,
    ):
        url = "/api/v1/product-match-settings"
        assert client.get(url, params={"q": "ÜNKİM MEG"}).json() == [
            {"id": 2362, "name": "ÜNKİM MEG ", "excluded": False},
        ]
        assert client.put(f"{url}/2362", json={"excluded": True}).status_code == 200
        assert write.call_args.args[1] == (2362,)
