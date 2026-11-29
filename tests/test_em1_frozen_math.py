"""Validate frozen EM1 arithmetic against its serialized coefficients, without outcomes."""
import json
import math
from pathlib import Path

import numpy as np
import polars as pl
import pytest

from appl.entry_models.em1 import Bundle
from appl.entry_models.pricing import fee, price_ceiling


def test_every_frozen_horizon_and_category_matches_manual_logit_and_covariance():
    manifest=json.loads(Path('experiments/manifests/frozen_v3_candidates.json').read_text())
    states=manifest['body']['entry_model'];bundle=Bundle.from_state(states)
    assert set(states)=={'30d','14d','7d','72h','24h','6h','1h'}
    for horizon,state in states.items():
        assert state['regime'] is False
        beta=np.asarray(state['beta'],dtype=float);covariance=np.asarray(state['sigma'],dtype=float)
        for category in state['cats']:
            for reference in (.02,.25,.5,.98):
                vector=np.array([1.,math.log(reference/(1-reference))]+[float(category==c) for c in state['cats']])
                z=float(vector@beta)
                probability=min(.999,max(.001,1/(1+math.exp(-z))))
                uncertainty=probability*(1-probability)*math.sqrt(max(float(vector@covariance@vector),0))
                data=pl.DataFrame({'p':[reference],'category':[category]})
                actual,se=bundle.models[horizon].predict(data)
                assert bundle.models[horizon].in_range(data)[0]
                assert actual[0]==pytest.approx(probability,abs=1e-12)
                assert se[0]==pytest.approx(uncertainty,abs=1e-12)
                for side_probability in (probability,1-probability):
                    ceiling=price_ceiling(side_probability,uncertainty,1.,.05)
                    if ceiling is not None and ceiling < 1:
                        assert side_probability-uncertainty-ceiling-fee(ceiling,.05)==pytest.approx(0,abs=1e-10)
        invalid=pl.DataFrame({'p':[.019,.981,.5],'category':[state['cats'][0],state['cats'][0],'unseen']})
        assert not bundle.models[horizon].in_range(invalid).any()
