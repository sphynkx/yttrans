import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

pytest.importorskip("pycountry")

from utils.fbnllb200d600m_ut import iso_to_nllb, build_iso3_index

CODES = ["arb_Arab", "pes_Arab", "zsm_Latn", "rus_Cyrl", "swh_Latn", "zho_Hans", "zho_Hant", "deu_Latn"]


def test_macrolanguage_codes_map_to_nllb_individual_codes():
    idx = build_iso3_index(CODES)
    assert iso_to_nllb("ar", nllb_iso3_index=idx) == "arb_Arab"
    assert iso_to_nllb("fa", nllb_iso3_index=idx) == "pes_Arab"
    assert iso_to_nllb("ms", nllb_iso3_index=idx) == "zsm_Latn"
    assert iso_to_nllb("sw", nllb_iso3_index=idx) == "swh_Latn"
    assert iso_to_nllb("ru", nllb_iso3_index=idx) == "rus_Cyrl"
    assert iso_to_nllb("zh-tw", nllb_iso3_index=idx) == "zho_Hant"
