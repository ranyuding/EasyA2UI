import json

import pytest
from six_arms import public_formal_table as table


def test_published_technical_and_cost_with_conditional_medians():
    data = json.loads((table.TABLES / table.NAME).read_bytes())
    result = table.reproduce(data)
    table.check_published(result, table.TABLES)
    # These conditional medians are printed in the paper, not in the older public JSON.
    assert [
        round(result[a]["median_executor_seconds_per_accepted"], 2) for a in table.ARMS
    ] == [3.73, 13.50, 10.39, 7.76, 5.28, 2.68]
    assert (
        sum(r["request_intents"] - r["metered_requests"] for r in result.values()) == 16
    )


def test_conditional_time_universe_must_match_technical_acceptance():
    data = json.loads((table.TABLES / table.NAME).read_bytes())
    timing = data["arms"]["L5"]["executor_rank_blocks_us"]
    timing["accepted"] = timing["assigned"]
    with pytest.raises(ValueError, match="Timing denominator"):
        table.reproduce(data)
