import os
import re

from dataclasses import dataclass

from functools import lru_cache

from pydantic import BaseModel, Field

from pydantic_ai import Agent
from pydantic_ai.models.ollama import OllamaModel
from pydantic_ai.providers.ollama import OllamaProvider
from pydantic_ai.capabilities import Thinking
from pydantic_ai.output import NativeOutput

from pymatgen.core import Composition
import pubchempy as pcp
from transformers import pipeline

from typing import Literal
import textwrap


os.environ["PYDANTIC_AI_NO_BANNER"] = "1"


class SynthesisLinker:
    def __init__(self):

        self.ner = pipeline(
            "ner",
            model="teman67/matscibert-chem-ner",
            aggregation_strategy="max",
            # ignore_labels = [],
            device="mps",
        )

        self.model = OllamaModel(
            "qwen-linker", provider=OllamaProvider(base_url="http://localhost:11434/v1")
        )

        self.agent = Agent(
            self.model,
            output_type=NativeOutput(ChemicalMeasurementsOutput),
            capabilities=[Thinking(effort=False)],
            instructions=chemical_measurement_linking_prompt(),
            deps_type=LinkingDeps,
            model_settings={
                "temperature": 0,
                "timeout": 120,
                "extra_body": {"reasoning_effort": "none"},
            },
        )

        return

    @staticmethod
    @lru_cache(maxsize=None)
    def name_to_formula(chemical):

        compounds = pcp.get_compounds(chemical, "name")

        return compounds[0].molecular_formula if compounds else None

    def get_chemical_formula(self, chemicals):

        for idx, chemical in enumerate(chemicals):
            chemical_name = chemical["name"]
            chemical_formula = None
            hydrate = None
            print("CHEMICAL", idx)
            print(chemical_name)

            if re.search(
                pattern=r"MOF|^(?:ZIF|UiO|MIL|PCN|HKUST|NU|IRMOF)-\d+|^H?\d*L\d*$",
                string=chemical_name,
            ):
                print(
                    f"Chemical name: {chemical_name} does not contian a full formula -- skipping\n"
                )
                chemical["formula"] = chemical_formula
                chemical["hydrate"] = hydrate
                continue

            elif re.search(pattern="·", string=chemical_name):
                print("ELIF")
                salt = chemical_name.split("·")[0]
                hydrate = chemical_name.split("·")[1]

                chemical_formula = self.name_to_formula(salt)

                if chemical_formula is None:
                    chemical_formula = salt

                chemical["hydrate"] = hydrate

                print("SALT", salt)
                print("HYDRATE", hydrate)
                print("\n")

            else:
                chemical_formula = self.name_to_formula(chemical_name)
                chemical["hydrate"] = hydrate
                print("FORMULA")
                print(chemical)
                print(chemical_formula)
                print("\n")

            chemical["formula"] = chemical_formula

        print("FINAL CHEMICALS")
        print(chemicals)

        return chemicals

    @staticmethod
    def get_metals(chemicals):

        for chemical in chemicals:
            chemical["metals"] = None
            formula = chemical.get("formula")

            if formula is None:
                continue

            try:
                elements = Composition(formula).elements
            except ValueError:
                continue

            chemical["metals"] = [
                e.symbol for e in elements if getattr(e, "is_metal", False)
            ]

        return chemicals

    def run(self, text):
        """
        Water fails to be picked up by NER. do Water -> H2O
        """

        chemicals = self.ner(text)

        chemicals = self.merge_adjacent_named_entity_relationship_spans(chemicals, text)

        quantites_and_units = self.regex_quantity_and_unit_extractor(chemicals, text)

        text_tagged = self.insert_chemical_and_quantity_tags(
            chemicals, quantites_and_units, text
        )

        acceptable_chemical_ids = set(c["id"] for c in chemicals)
        acceptable_quantities_units_ids = set(q["id"] for q in quantites_and_units)

        if "{Q_" not in text_tagged or "{E_" not in text_tagged:
            print(f"SKIPPING AGENT... \n {text_tagged}")
            return

        print("CALLING AGENT:")

        result = self.agent.run_sync(
            f"PARAGRAPH:\n{text_tagged}",
            deps=LinkingDeps(acceptable_chemical_ids, acceptable_quantities_units_ids),
        )

        print("TAGGED TEXT:")
        print(text_tagged)

        print("\nAGENT OUTPUT:\n")

        print(result)

        if not result.output.is_synthesis_procedure:
            print("NOT A SYNTHESIS, discarding output")
            return None

        chemicals = self.get_chemical_formula(chemicals)

        chemicals = self.get_metals(chemicals)

        return {
            "output": result.output,
            "chemicals": chemicals,
            "quantities": quantites_and_units,
            "text": text,
        }

    def insert_chemical_and_quantity_tags(self, chemicals, quantities_and_units, text):

        merged_chemicals_and_quantities_and_units = quantities_and_units + chemicals

        merged_chemicals_and_quantities_and_units_sorted_backwards = sorted(
            merged_chemicals_and_quantities_and_units,
            key=lambda x: x["end"],
            reverse=True,
        )

        for i in merged_chemicals_and_quantities_and_units_sorted_backwards:
            tag = "{" + str(i["id"]) + "}"
            text_left_and_entity = text[: i["end"]]
            text_right_q = text[i["end"] :]

            text = text_left_and_entity + tag + text_right_q

        return text

    def regex_quantity_and_unit_extractor(self, chemicals, text):

        # Mask the chemicals based on the chemicals[['start','end']]
        text_masked_of_chemicals = self.mask_chemicals_in_text(chemicals, text)

        rates = r"°C\s*/\s*min|°C\s*min-1|°C\s*min−1|°C\s*min⁻¹|K\s*/\s*min|K\s*min-1|°C\s*/\s*h|mL\s*/\s*min|mL\s*min-1|rpm"
        units = rf"{rates}|mg|g|kg|µg|μg|mL|ml\.?|L|µL|μL|mmol|mmole|mmoles|µmol|μmol|moles|mole|mol|mM|M|°C|K|bar|atm|min|hours|hour|h|%|°|days|day"

        number = r"\d+(?:\.\d+)?"

        pattern = (
            r"(?<![a-zA-Z0-9.)\]])"
            rf"(?:(?P<low>{number})\s*[-–−]\s*)?"
            rf"(?P<value>[-+]?{number})\s*(?P<unit>{units})(?![a-zA-Z])"
        )

        found_units = re.finditer(pattern, text_masked_of_chemicals)

        quantites_and_units = []
        for idx, q in enumerate(found_units):
            _quant = {
                "value_low": float(q.group("low"))
                if q.group("low") is not None
                else None,
                "value": float(q.group("value")),
                "unit": q.group("unit"),
                "start": int(q.start()),
                "end": int(q.end()),
                "id": "Q_" + str(idx),
            }

            quantites_and_units.append(_quant)

        return quantites_and_units

    @staticmethod
    def mask_chemicals_in_text(chemicals, text):
        """
        Returns a text masked of its chemicals based on the index values.

        Length of the full input text is the same as the length of the output masked text
        """

        reverse_sorted_chemicals = sorted(
            chemicals, key=lambda x: x["end"], reverse=True
        )

        for chem in reverse_sorted_chemicals:
            text_left = text[: chem["start"]]
            text_right = text[chem["end"] :]

            text = text_left + f"{'#' * (chem['end'] - chem['start'])}" + text_right

        return text

    @staticmethod
    def merge_adjacent_named_entity_relationship_spans(chemicals, text):

        chemicals = sorted(chemicals, key=lambda x: x["start"])
        # print(chemicals)

        concat_adj_chemicals = []
        for entity in chemicals:
            gap = (
                text[concat_adj_chemicals[-1]["end"] : entity["start"]]
                if concat_adj_chemicals
                else None
            )

            if gap not in ("", "-"):
                _chem = {
                    "start": entity["start"],
                    "end": entity["end"],
                    "score": entity["score"],
                }

                concat_adj_chemicals.append(_chem)

            else:
                prev_start = concat_adj_chemicals[-1]["start"]
                prev_end = concat_adj_chemicals[-1]["end"]
                prev_score = concat_adj_chemicals[-1]["score"]

                _chem = {
                    "start": prev_start,
                    "end": max(entity["end"], prev_end),
                    "score": min(entity["score"], prev_score),
                }

                concat_adj_chemicals[-1] = _chem

        for chem in concat_adj_chemicals:
            chem["name"] = text[chem["start"] : chem["end"]]

        for idx, chem in enumerate(concat_adj_chemicals):
            chem["id"] = "E_" + str(idx)

        print(concat_adj_chemicals)

        return concat_adj_chemicals


ChemicalRole = Literal[
    "metal_source", "linker", "solvent", "modulator", "base", "additive", "other"
]

SynthesisType = Literal[
    "reaction",
    "cooling",
    "washing",
    "activation",
    "solvent_exchange",
    "filtering",
    "other",
]

StepCondition = Literal[
    "temperature",
    "pressure",
    "duration",
    "vessel_volume",
    "stirring_speed",
    "ramp_rate",
    "other",
]


@dataclass
class LinkingDeps:
    acceptable_chemical_ids: set[str]
    acceptable_quantities_units_ids: set[str]


class ChemicalMeasurement(BaseModel):
    chemical_id: str = Field(description="Chemical id tag. For example 'E_0'")
    quantity_ids: list[str] = Field(
        description="Quantity tags that are amounts of THIS chemical. For example ['Q_0', 'Q_1']. Empty if the text gives no amount"
    )

    role: ChemicalRole = Field(
        description="What the chemical does in this synthesis step"
    )
    synthesis_type: SynthesisType = Field(
        description="Which step does this chemical belong to"
    )


class Condition(BaseModel):
    quantity_id: str = Field(description="Quantity tag. For example 'Q_4'")
    condition_type: StepCondition = Field(description="What the quantity describes")
    synthesis_type: SynthesisType = Field(
        description="Which step does this condition belong to"
    )


class Product(BaseModel):
    chemical_id: str | None = Field(
        description="Tag of the material this synthesis makes. For example 'E_0'"
    )
    yield_quantity_ids: list[str] = Field(
        default_factory=list,
        description="Quantity tags that report the yield of the product, as a percentage, mass or moles. For example ['Q_13', 'Q_14']. Empty if no yield is given",
    )


class ChemicalMeasurementsOutput(BaseModel):
    is_synthesis_procedure: bool = Field(
        description="True only if this paragraph describes how a material was made. False for characterisation, crystal data, catalysis, sorption or stability tests"
    )
    product: Product | None = Field(
        default=None,
        description="The material this synthesis makes and its yield. None if this is not a synthesis.",
    )
    chemical_measurements: list[ChemicalMeasurement] = Field(
        default_factory=list,
        description="Every chemical that takes part in the synthesis. The same chemical used in two steps appears twice.",
    )
    conditions: list[Condition] = Field(
        default_factory=list,
        description="Every quantity that is a condition (temperature, duration, ...) rather than a chemical amount.",
    )


def chemical_measurement_linking_prompt():

    prompt = """\
    You extract synthesis procedures from Metal-Organic Framework (MOF) papers.
    You receive one paragraph at a time. Many paragraphs are not syntheses.

    INPUT FORMAT
    The paragraph has been pre-tagged:
    - {E_n} directly after a chemical name, e.g. "Zn(NO3)2·6H2O{E_1}"
    - {Q_n} directly after a quantity and its unit, e.g. "2.97 g{Q_0}"

    STEP 1: IS THIS A SYNTHESIS?
    Set is_synthesis_procedure to true only if the paragraph describes how a
    material was made: reagents combined, then heated, stirred or reacted, and
    usually a product collected.
    Set it to false for everything else, including:
    - characterisation (FTIR, NMR, PXRD, elemental analysis, crystal data)
    - catalysis, kinetics, sorption or sensing experiments
    - stability tests (soaking or heating an already-made material)
    If false, set product to null and leave chemical_measurements and conditions
    empty. Stop there.

    STEP 2: SORT EVERY QUANTITY
    Put each Q tag in exactly one place:
    1. An amount of a chemical -> that chemical's quantity_ids.
    2. A condition of a step (temperature, duration, ramp_rate, pressure,
       stirring_speed, vessel_volume) -> conditions.
    3. A yield of the product, as a percentage, mass or moles ->
       product.yield_quantity_ids. If both a mass and a percentage are given,
       include both.
    4. Anything else (characterisation values, elemental analysis percentages)
       -> leave it out.
    Each Q tag may be used at most once.

    OUTPUT IDS
    - chemical_id must be an E tag exactly as written, e.g. "E_1".
    - Quantity IDs must be Q tags exactly as written, e.g. "Q_0".
    - Never write chemical names, units or numbers in ID fields.
    - Never use an ID that is not in the paragraph.

    PRODUCT
    - The material made in THIS paragraph (e.g. "MOF-5", "PCN-222") goes in
      product, not in chemical_measurements.
    - If the product has no tag, set product.chemical_id to null but still
      record any yield.

    CHEMICALS
    - Include a chemical only if it is added or used in the procedure.
    - Leave out vessel materials (e.g. "Teflon", "Pyrex"), elements listed in
      elemental analysis, and chemicals mentioned in passing
      (e.g. "yield based on Zn").
    - If a chemical is named and then abbreviated in brackets, e.g.
      "terephthalic acid{E_2} (H2BDC{E_3}, 0.83 g{Q_1})", use only the full
      name's ID (E_2). Quantities after the abbreviation belong to E_2.
    - If the same chemical is used in two steps (e.g. DMF as reaction solvent and
      again for washing), list it once per step.
    - A chemical with no amount gets an empty quantity_ids list.

    LINKING QUANTITIES
    - A quantity belongs to the chemical it directly follows, usually in brackets.
    - If a quantity follows a chemical name that has no tag, leave the quantity
      out. Do not give it to a nearby chemical.

    ROLES
    - metal_source: provides the metal ions (metal salts, oxides, clusters)
    - linker: the organic ligand that bridges metal centres in the framework
    - solvent: the liquid the reaction or a later step takes place in
    - modulator: acid or monotopic ligand added to control crystal growth
      (e.g. acetic acid, benzoic acid, HCl)
    - base: added to deprotonate the linker (e.g. triethylamine, NaOH)
    - additive: anything else deliberately added (surfactants, templates)
    - other: added to the synthesis, but none of the above fits

    STEPS (synthesis_type)
    reaction (mixing and heating), cooling, filtering, washing,
    solvent_exchange, activation (heat or vacuum to empty the pores), other.

    Use "other" only for a chemical or condition that clearly belongs to the
    synthesis but fits no category. If you are unsure whether something belongs
    to the synthesis at all, leave it out.

    EXAMPLE 1 (synthesis)
    Paragraph:
    Zn(NO3)2·6H2O{E_0} (0.30 g{Q_0}) and 2-methylimidazole{E_1} (0.66 g{Q_1})
    were dissolved in methanol{E_2} (20 mL{Q_2}) and stirred at 25 °C{Q_3}
    for 24 h{Q_4}. The white solid was washed with methanol{E_3} and dried to
    give ZIF-8{E_4} (0.21 g{Q_5}, 65%{Q_6} yield).

    Output:
    {"is_synthesis_procedure": true,
     "product": {"chemical_id": "E_4", "yield_quantity_ids": ["Q_5", "Q_6"]},
     "chemical_measurements": [
       {"chemical_id": "E_0", "quantity_ids": ["Q_0"], "role": "metal_source", "synthesis_type": "reaction"},
       {"chemical_id": "E_1", "quantity_ids": ["Q_1"], "role": "linker", "synthesis_type": "reaction"},
       {"chemical_id": "E_2", "quantity_ids": ["Q_2"], "role": "solvent", "synthesis_type": "reaction"},
       {"chemical_id": "E_3", "quantity_ids": [], "role": "solvent", "synthesis_type": "washing"}],
     "conditions": [
       {"quantity_id": "Q_3", "condition_type": "temperature", "synthesis_type": "reaction"},
       {"quantity_id": "Q_4", "condition_type": "duration", "synthesis_type": "reaction"}]}

    EXAMPLE 2 (not a synthesis)
    Paragraph:
    ZIF-8{E_0} (20 mg{Q_0}) was soaked in water{E_1} (5 mL{Q_1}) at 100 °C{Q_2}
    for 7 days. The PXRD pattern was unchanged.

    Output:
    {"is_synthesis_procedure": false,
     "product": null,
     "chemical_measurements": [],
     "conditions": []}


    - A paragraph may start with the product's formula followed by its name,
    e.g. "[[Co1.25(HL)0.5(H2O)]n (Co-MOF{E_9}):". Tags inside that formula
    are parts of the product, not reagents. Ignore them. The name after the
    formula (E_9) is the product.
    - Ignore tags on single characters, subscripts or fragments such as "₀",
    "L" or "M₃-O".
    """

    return textwrap.dedent(prompt)


if __name__ == "__main__":
    text = """
        In a typical synthesis of MOF-5, Zn(NO3)2·6H2O (2.97 g, 10 mmol) and terephthalic acid (H2BDC, 0.83 g, 5 mmol) were 
        dissolved in a mixed solvent system of N,N-dimethylformamide (DMF, 50 mL) and distilled water (5 mL). 
        The resulting solution was sealed in a 100 mL Teflon-lined stainless steel autoclave and heated statically from 
        room temperature to 105 °C at a ramp rate of 5 °C/min, maintaining this temperature for 72 h. After cooling to 25 °C 
        naturally, colorless cubic crystals were filtered, washed three times with anhydrous DMF (3 x 15 mL), and subsequently 
        activated under dynamic vacuum at 150 °C for 12 h to yield the final porous framework (yield: 78% based on Zn).
        """
    sl = SynthesisLinker()
    sl.run(text)
