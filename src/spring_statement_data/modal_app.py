"""Modal deployment for UK Spring Statement 2026 API.

Deploys the personal calculator FastAPI backend to Modal.com
with pre-warming for fast cold starts.

To deploy:
    modal deploy src/spring_statement_data/modal_app.py

To run locally:
    modal serve src/spring_statement_data/modal_app.py
"""

import modal
from pathlib import Path

app = modal.App("spring-statement-calculator")

SRC_DIR = Path(__file__).parent

# requirements-modal.txt pins the versions the calculator was built with.
image = (
    modal.Image.debian_slim(python_version="3.13")
    .apt_install("git")
    .pip_install_from_requirements(
        str(SRC_DIR / "requirements-modal.txt")
    )
    .add_local_file(
        SRC_DIR / "parameter_order.py",
        remote_path="/root/parameter_order.py",
    )
    .add_local_file(
        SRC_DIR / "spring_statement.py",
        remote_path="/root/spring_statement.py",
    )
    .add_local_file(
        SRC_DIR / "reforms.py",
        remote_path="/root/reforms.py",
    )
    .add_local_file(
        SRC_DIR / "obr_parameters.json",
        remote_path="/root/obr_parameters.json",
    )
)


@app.function(
    image=image,
    timeout=300,
    memory=2048,
    cpu=4,
    min_containers=0,
    scaledown_window=300,
)
@modal.asgi_app()
def fastapi_app():
    """Serve the FastAPI app via Modal."""
    import sys

    sys.path.insert(0, "/root")

    import parameter_order  # noqa: F401 (must come before policyengine_uk)

    # Pre-warm: run a dummy simulation to compile parameter tree
    from policyengine_uk import Simulation

    Simulation(
        situation={
            "people": {
                "a": {
                    "age": {2026: 30},
                    "employment_income": {2026: 30000},
                }
            },
            "benunits": {"b": {"members": ["a"]}},
            "households": {"h": {"members": ["a"]}},
        }
    ).calculate("household_net_income", 2026)

    import asyncio
    from concurrent.futures import ThreadPoolExecutor
    from typing import Optional

    from fastapi import FastAPI, HTTPException
    from fastapi.exceptions import RequestValidationError
    from fastapi.middleware.cors import CORSMiddleware
    from fastapi.responses import JSONResponse
    from pydantic import BaseModel, ConfigDict, Field

    from spring_statement import (
        calculate_household_impact,
        calculate_multi_year_net_impact,
        calculate_mtr_data,
    )

    # Serialize all calculations — PolicyEngine's TaxBenefitSystem is not
    # thread-safe and concurrent simulations contaminate shared state.
    executor = ThreadPoolExecutor(max_workers=1)

    api = FastAPI(
        title="Spring Statement 2026 Calculator API",
        description=(
            "Calculate how OBR forecast revisions affect"
            " household finances"
        ),
        version="2.0.0",
    )

    api.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @api.exception_handler(RequestValidationError)
    async def refuse_request(request, error):
        """Say which input is wrong, without its value, which JSON may not allow."""
        detail = [{key: item[key] for key in ("type", "loc", "msg")} for item in error.errors()]
        return JSONResponse(status_code=422, content={"detail": detail})

    class SpringStatementInput(BaseModel):
        model_config = ConfigDict(allow_inf_nan=False)

        employment_income: float = Field(default=30000, ge=0)
        self_employment_income: float = Field(default=0, ge=0)
        num_children: int = Field(default=0, ge=0, le=6)
        monthly_rent: float = Field(default=800, ge=0, le=5000)
        is_couple: bool = Field(default=False)
        partner_income: float = Field(
            default=0, ge=0, le=200000
        )
        adult_age: int = Field(default=30, ge=16, le=100)
        partner_age: int = Field(default=30, ge=16, le=100)
        children_ages: Optional[list[int]] = Field(default=None)
        region: str = Field(default="LONDON")
        council_tax_band: str = Field(default="D")
        tenure_type: str = Field(default="RENT_PRIVATELY")
        childcare_expenses: float = Field(
            default=0, ge=0, le=5000
        )
        pension_contributions: float = Field(
            default=0, ge=0, le=5000
        )
        student_loan_plan: str = Field(
            default="NO_STUDENT_LOAN"
        )
        year: int = Field(default=2026, ge=2025, le=2030)

    @api.get("/")
    async def root():
        return {
            "status": "ok",
            "service": "spring-statement-2026-api",
            "version": "2.0.0",
        }

    @api.get("/health")
    async def health_check():
        return {"status": "healthy"}

    @api.post("/spring-statement")
    async def spring_statement(data: SpringStatementInput):
        try:
            loop = asyncio.get_event_loop()
            result = await loop.run_in_executor(
                executor,
                lambda: calculate_household_impact(
                    employment_income=data.employment_income,
                    self_employment_income=data.self_employment_income,
                    num_children=data.num_children,
                    monthly_rent=data.monthly_rent,
                    is_couple=data.is_couple,
                    partner_income=data.partner_income,
                    year=data.year,
                    adult_age=data.adult_age,
                    partner_age=data.partner_age,
                    children_ages=data.children_ages,
                    region=data.region,
                    council_tax_band=data.council_tax_band,
                    tenure_type=data.tenure_type,
                    childcare_expenses=data.childcare_expenses,
                    pension_contributions=data.pension_contributions,
                    student_loan_plan=data.student_loan_plan,
                ),
            )
            return result
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e))
        except Exception as e:
            raise HTTPException(
                status_code=500,
                detail=f"Calculation error: {e}",
            )

    @api.post("/spring-statement/multi-year")
    async def spring_statement_multi_year(
        data: SpringStatementInput,
    ):
        try:
            loop = asyncio.get_event_loop()
            result = await loop.run_in_executor(
                executor,
                lambda: calculate_multi_year_net_impact(
                    employment_income=data.employment_income,
                    self_employment_income=data.self_employment_income,
                    num_children=data.num_children,
                    monthly_rent=data.monthly_rent,
                    is_couple=data.is_couple,
                    partner_income=data.partner_income,
                    adult_age=data.adult_age,
                    partner_age=data.partner_age,
                    children_ages=data.children_ages,
                    region=data.region,
                    council_tax_band=data.council_tax_band,
                    tenure_type=data.tenure_type,
                    childcare_expenses=data.childcare_expenses,
                    pension_contributions=data.pension_contributions,
                    student_loan_plan=data.student_loan_plan,
                    income_year=data.year,
                ),
            )
            return result
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e))
        except Exception as e:
            raise HTTPException(
                status_code=500,
                detail=f"Calculation error: {e}",
            )

    @api.post("/spring-statement/mtr")
    async def spring_statement_mtr(
        data: SpringStatementInput,
    ):
        try:
            loop = asyncio.get_event_loop()
            result = await loop.run_in_executor(
                executor,
                lambda: calculate_mtr_data(
                    num_children=data.num_children,
                    monthly_rent=data.monthly_rent,
                    is_couple=data.is_couple,
                    partner_income=data.partner_income,
                    year=data.year,
                    adult_age=data.adult_age,
                    partner_age=data.partner_age,
                    children_ages=data.children_ages,
                    region=data.region,
                    council_tax_band=data.council_tax_band,
                    tenure_type=data.tenure_type,
                    childcare_expenses=data.childcare_expenses,
                    student_loan_plan=data.student_loan_plan,
                    self_employment_income=data.self_employment_income,
                ),
            )
            return result
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e))
        except Exception as e:
            raise HTTPException(
                status_code=500,
                detail=f"Calculation error: {e}",
            )

    return api
