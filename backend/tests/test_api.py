"""API tests: scoping, the questionnaire flow, and manual orders."""

from __future__ import annotations

from decimal import Decimal

import pytest
from django.contrib.auth import get_user_model
from rest_framework.test import APIClient

from apps.brokerage.models import Account, Order

pytestmark = pytest.mark.django_db

ANSWERS = {
    "horizon": "3_10y",
    "drawdown_reaction": "hold",
    "goal": "balanced",
    "max_loss": "20pct",
    "included_sectors": [],
    "excluded_sectors": ["energy"],
    "instruments": "etfs_and_large_caps",
    "max_position": "tier_default",
    "frequency": "daily",
    "min_cash": "tier_default",
}


@pytest.fixture
def client(user) -> APIClient:
    api = APIClient()
    api.force_authenticate(user=user)
    return api


class TestQuestionnaire:
    def test_questions_are_public(self):
        response = APIClient().get("/api/v1/questionnaire")
        assert response.status_code == 200
        assert len(response.json()["questions"]) == 10

    def test_submitting_answers_creates_a_scored_profile(self, client):
        response = client.post("/api/v1/profiles", {"answers": ANSWERS}, format="json")
        assert response.status_code == 201
        body = response.json()
        assert body["tier"] == "moderate"
        assert body["excluded_sectors"] == ["energy"]
        assert body["version"] == 1

    def test_incomplete_answers_are_rejected(self, client):
        response = client.post("/api/v1/profiles", {"answers": {"horizon": "3_10y"}}, format="json")
        assert response.status_code == 400

    def test_editing_a_limit_writes_a_new_version(self, client):
        created = client.post("/api/v1/profiles", {"answers": ANSWERS}, format="json").json()
        response = client.patch(
            f"/api/v1/profiles/{created['id']}", {"max_position_pct": "8"}, format="json"
        )
        assert response.status_code == 201
        body = response.json()
        assert body["version"] == 2
        assert body["manually_edited"] is True
        assert Decimal(body["max_position_pct"]) == Decimal("8")
        # The original is untouched, so historical runs keep their limits.
        original = client.get(f"/api/v1/profiles/{created['id']}").json()
        assert Decimal(original["max_position_pct"]) == Decimal("15")

    def test_empty_edit_is_rejected(self, client):
        created = client.post("/api/v1/profiles", {"answers": ANSWERS}, format="json").json()
        response = client.patch(f"/api/v1/profiles/{created['id']}", {}, format="json")
        assert response.status_code == 400


class TestAccounts:
    def test_create_funds_the_account_through_the_ledger(self, client, profile, universe):
        response = client.post(
            "/api/v1/accounts",
            {
                "name": "Moderate / scripted",
                "risk_profile_id": profile.id,
                "model": "scripted",
                "starting_cash": "100000",
            },
            format="json",
        )
        assert response.status_code == 201
        body = response.json()
        assert Decimal(body["cash"]) == Decimal("100000")
        account = Account.objects.get(id=body["id"])
        assert account.cash == account.ledger_cash()

    def test_unknown_model_is_refused(self, client, profile):
        response = client.post(
            "/api/v1/accounts",
            {"name": "x", "risk_profile_id": profile.id, "model": "gpt-does-not-exist"},
            format="json",
        )
        assert response.status_code == 400
        assert "pricing.py" in str(response.json())

    def test_another_users_account_is_invisible(self, client, account):
        other = get_user_model().objects.create_user(username="other", password="pw")
        intruder = APIClient()
        intruder.force_authenticate(user=other)
        assert intruder.get(f"/api/v1/accounts/{account.id}").status_code == 404
        assert client.get(f"/api/v1/accounts/{account.id}").status_code == 200

    def test_anonymous_access_is_refused(self, account):
        assert APIClient().get("/api/v1/accounts").status_code in (401, 403)

    def test_halt_and_resume(self, client, account):
        halted = client.post(
            f"/api/v1/accounts/{account.id}/halt", {"reason": "manual"}, format="json"
        )
        assert halted.json()["status"] == "halted"
        resumed = client.post(f"/api/v1/accounts/{account.id}/resume", {}, format="json")
        assert resumed.json()["status"] == "active"


class TestManualOrders:
    def test_manual_order_passes_the_same_guardrails(self, client, account, monkeypatch):
        from apps.market import quotes as quotes_module

        from .conftest import make_quote

        monkeypatch.setattr(
            quotes_module,
            "current_quotes",
            lambda symbols, as_prices=False: (
                {"SPY": Decimal("500")} if as_prices else {"SPY": make_quote("SPY", Decimal("500"))}
            ),
        )
        monkeypatch.setattr("apps.brokerage.views.current_quotes", quotes_module.current_quotes)
        monkeypatch.setattr("apps.brokerage.views.market_open", lambda **kwargs: True)

        oversized = client.post(
            f"/api/v1/accounts/{account.id}/orders",
            {"symbol": "SPY", "side": "buy", "qty": 100},
            format="json",
        )
        assert oversized.status_code == 400
        assert "max_position_pct" in oversized.json()["message"]

        sized = client.post(
            f"/api/v1/accounts/{account.id}/orders",
            {"symbol": "SPY", "side": "buy", "qty": 10},
            format="json",
        )
        assert sized.status_code == 201
        assert sized.json()["approved"] is True
        assert Order.objects.filter(account=account, status="filled").count() == 1

    def test_limit_order_requires_a_limit_price(self, client, account):
        response = client.post(
            f"/api/v1/accounts/{account.id}/orders",
            {"symbol": "SPY", "side": "buy", "qty": 1, "order_type": "limit"},
            format="json",
        )
        assert response.status_code == 400


class TestSchema:
    def test_openapi_schema_builds(self, client):
        response = client.get("/api/schema/")
        assert response.status_code == 200
        assert b"PaperPilot API" in response.content

    def test_healthz_needs_no_auth(self):
        assert APIClient().get("/healthz").json() == {"status": "ok"}
