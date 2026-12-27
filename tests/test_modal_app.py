"""Test both servers, with parameter files listed in the worst order.

Before policyengine-core 3.26.3, parameters are uprated in the order their
files are listed, so the calculator must put that list in name order itself.
"""

import os
import sys
from pathlib import Path

import pytest
from policyengine_core.parameters import parameter_node
from starlette.testclient import TestClient

SOURCE = Path(__file__).parents[1] / "src"

COUPLE = {
    "employment_income": 18000,
    "is_couple": True,
    "partner_income": 6000,
    "num_children": 2,
    "children_ages": [0, 4],
    "monthly_rent": 800,
    "region": "NORTH_WEST",
}


@pytest.fixture(scope="module", params=["deployed", "local"])
def client(request):
    listdir = os.listdir

    def in_reverse_order(path="."):
        return sorted(listdir(path), reverse=True)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(os, "listdir", in_reverse_order)
        # Undo the ordering that the other server put in place.
        patch.setattr(parameter_node, "os", os)
        if request.param == "deployed":
            patch.syspath_prepend(str(SOURCE / "spring_statement_data"))
            import modal_app

            yield TestClient(modal_app.fastapi_app.local())
        else:
            # Have the model load its parameters before the server is imported.
            from policyengine_uk import tax_benefit_system

            patch.setattr(tax_benefit_system, "_processed_parameters_cache", None)
            tax_benefit_system.CountryTaxBenefitSystem()
            patch.syspath_prepend(str(SOURCE))
            from spring_statement_data import api

            yield TestClient(api.app)


def household(client, **inputs):
    response = client.post("/spring-statement", json={**COUPLE, **inputs})
    assert response.status_code == 200, response.text
    return response.json()


@pytest.mark.parametrize(
    "year, income, effect, real_effect",
    [(2026, 43624.14, -1.78, 96.1), (2029, 46239.24, -29.37, 119.73)],
)
def test_benefits_are_uprated(client, year, income, effect, real_effect):
    result = household(client, year=year)
    assert result["baseline"]["household_net_income"] == pytest.approx(income, abs=0.01)
    assert result["impact"]["household_net_income"] == pytest.approx(effect, abs=0.01)
    assert result["decomposition"]["total"] == pytest.approx(real_effect, abs=0.01)


def test_number_text_gives_the_same_answer(client):
    text = {"employment_income": "18000", "monthly_rent": "800", "num_children": "2"}
    assert household(client, **text) == household(client)


NOT_NUMBERS = [
    '"abc"',
    '"12 apples"',
    '"1,200"',
    '""',
    '"nan"',
    '"inf"',
    "NaN",
    "Infinity",
    '"\\ud83d"',
]
FIELDS = [
    "employment_income",
    "self_employment_income",
    "num_children",
    "monthly_rent",
    "partner_income",
    "adult_age",
    "partner_age",
    "childcare_expenses",
    "pension_contributions",
    "year",
]


@pytest.mark.parametrize("value", NOT_NUMBERS)
@pytest.mark.parametrize("field", [*FIELDS, "children_ages"])
@pytest.mark.parametrize("route", ["", "/multi-year", "/mtr"])
def test_other_text_gets_a_clear_error(client, monkeypatch, route, field, value):
    def stand_in(*args, **kwargs):
        raise AssertionError("the model was given this request")

    for module in ("spring_statement", "spring_statement_data.spring_statement"):
        if module in sys.modules:
            monkeypatch.setattr(sys.modules[module], "Simulation", stand_in)
    given = f"[{value}]" if field == "children_ages" else value
    response = client.post(
        f"/spring-statement{route}",
        content=f'{{"{field}": {given}}}',
        headers={"Content-Type": "application/json"},
    )
    assert response.status_code == 422
    assert response.json()["detail"][0]["loc"][:2] == ["body", field]
