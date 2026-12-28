from typing import Any

import json
import pytest
import warnings
from alfasim_sdk import FLUID_GAS
from alfasim_sdk import FLUID_OIL
from alfasim_sdk import FLUID_WATER
from alfasim_sdk import HydrodynamicModelType
from barril.units import Scalar
from pathlib import Path

from alfasim_score.common import ModelFluidType
from alfasim_score.constants import BASE_PVT_TABLE_NAME
from alfasim_score.constants import WELLBORE_TOP_NODE_NAME
from alfasim_score.converter.alfacase.injection_operation import InjectionOperationBuilder
from alfasim_score.converter.alfacase.production_operation import ProductionOperationBuilder
from alfasim_score.converter.alfacase.score_input_data import ScoreInputData
from alfasim_score.converter.alfacase.score_input_reader import ScoreInputReader

BLACK_OIL_FLUID = "DFLT_BLACK_OIL_27.40_230.00_1.17"


def _patch_operation(
    reader: ScoreInputReader,
    tmp_path: Path,
    data: dict[str, Any],
    thermal_data: dict[str, Any],
) -> ScoreInputReader:
    """Write a copy of the SCORE input file with the given values in the operation."""
    content = json.loads(reader.score_filepath.read_text(encoding="utf-8"))
    content["operation"]["data"].update(data)
    content["operation"]["thermal_data"].update(thermal_data)
    patched = tmp_path / "input.json"
    patched.write_text(json.dumps(content), encoding="utf-8")
    return ScoreInputReader(patched)


@pytest.mark.parametrize(
    "fluid, fluid_type",
    [
        ("DFLT_DRY_GAS_85.00_10.00_5.00", ModelFluidType.DRY_GAS),
        ("DFLT_SCN_70.00_20.00_10.00", ModelFluidType.SCN),
        ("DFLT_DIESEL", ModelFluidType.DIESEL),
        ("Water", ModelFluidType.WATER),
    ],
)
def test_production_of_fluid_without_black_oil_data(
    production_operation_natural_flow: ProductionOperationBuilder,
    tmp_path: Path,
    fluid: str,
    fluid_type: ModelFluidType,
) -> None:
    reader = _patch_operation(
        production_operation_natural_flow.score_data.reader,
        tmp_path,
        data={"fluid_type": fluid},
        thermal_data={
            "fluid": fluid,
            "fluid_type": fluid_type.value,
            "gas_oil_ratio": None,
            "api_gravity": None,
            "gas_gravity": None,
        },
    )
    assert reader.read_operation_fluid_data() == {"name": fluid, "fluid_model_type": fluid_type}

    alfacase = ProductionOperationBuilder(
        ScoreInputData(reader)
    ).generate_operation_alfacase_description()
    assert alfacase.pvt_models.tables == {BASE_PVT_TABLE_NAME: Path(f"{fluid}.tab")}
    assert alfacase.pvt_models.correlations == {}


@pytest.mark.parametrize(
    "fluid, fluid_type, produced_fluid, produced_phase, hydrodynamic_model",
    [
        (
            "DFLT_DRY_GAS_85.00_10.00_5.00",
            ModelFluidType.DRY_GAS,
            "GAS",
            FLUID_GAS,
            HydrodynamicModelType.FourFields,
        ),
        (
            "Water",
            ModelFluidType.WATER,
            "WATER",
            FLUID_WATER,
            HydrodynamicModelType.ThreeLayersGasOilWater,
        ),
    ],
)
def test_production_of_single_phase_uses_the_flow_rate(
    production_operation_natural_flow: ProductionOperationBuilder,
    tmp_path: Path,
    fluid: str,
    fluid_type: ModelFluidType,
    produced_fluid: str,
    produced_phase: str,
    hydrodynamic_model: HydrodynamicModelType,
) -> None:
    reader = _patch_operation(
        production_operation_natural_flow.score_data.reader,
        tmp_path,
        data={
            "fluid": produced_fluid,
            "fluid_type": fluid,
            "flow_rate": 500000.0,
            "oil_flow_rate": None,
            "water_flow_rate": None,
            "gor": None,
        },
        thermal_data={"fluid": fluid, "fluid_type": fluid_type.value},
    )
    alfacase = ProductionOperationBuilder(
        ScoreInputData(reader)
    ).generate_operation_alfacase_description()

    phases = (FLUID_GAS, FLUID_OIL, FLUID_WATER)
    (top_node,) = [node for node in alfacase.nodes if node.name == WELLBORE_TOP_NODE_NAME]
    assert top_node.mass_source_properties.volumetric_flow_rates_std == {
        phase: Scalar(-500000.0 if phase == produced_phase else 0.0, "sm3/d") for phase in phases
    }
    fractions = alfacase.wells[0].initial_conditions.volume_fractions.table_length.fractions
    assert {phase: fractions[phase].GetValues("-") for phase in phases} == {
        phase: [1.0 if phase == produced_phase else 0.0] for phase in phases
    }
    assert alfacase.physics.hydrodynamic_model == hydrodynamic_model


def test_production_of_black_oil_has_correlation(
    production_operation_natural_flow: ProductionOperationBuilder,
) -> None:
    alfacase = production_operation_natural_flow.generate_operation_alfacase_description()
    assert alfacase.pvt_models.tables == {BASE_PVT_TABLE_NAME: Path(f"{BLACK_OIL_FLUID}.tab")}
    assert list(alfacase.pvt_models.correlations) == [BLACK_OIL_FLUID]


def test_unknown_fluid_type(score_input_gas_lift: ScoreInputReader, tmp_path: Path) -> None:
    reader = _patch_operation(
        score_input_gas_lift, tmp_path, data={}, thermal_data={"fluid_type": "FCBA"}
    )
    with pytest.raises(ValueError, match="'FCBA' is not a valid ModelFluidType"):
        reader.read_operation_fluid_data()


def test_thermal_data_fluid_selects_the_pvt_table(
    injection_operation: InjectionOperationBuilder, tmp_path: Path
) -> None:
    reader = _patch_operation(
        injection_operation.score_data.reader,
        tmp_path,
        data={"fluid_type": "Water"},
        thermal_data={"fluid": "Brine_860"},
    )
    with pytest.warns(UserWarning, match="'Water' in operation/data/fluid_type is different"):
        score_data = ScoreInputData(reader)

    alfacase = InjectionOperationBuilder(score_data).generate_operation_alfacase_description()
    assert alfacase.pvt_models.tables == {BASE_PVT_TABLE_NAME: Path("Brine_860.tab")}


def test_no_warning_when_the_fluids_match(score_input_gas_lift: ScoreInputReader) -> None:
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        assert score_input_gas_lift.read_operation_data()["fluid"] == BLACK_OIL_FLUID
