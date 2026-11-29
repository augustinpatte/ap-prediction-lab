"""Prospective event-cluster sample-size planning, not outcome monitoring."""
from math import ceil
from statistics import NormalDist


def event_sample_size(sd, edge, *, alpha=.05, power=.8):
    if not (sd > 0 and edge > 0 and 0 < alpha < 1 and 0 < power < 1):
        raise ValueError('invalid power parameters')
    z=NormalDist()
    return ceil(((z.inv_cdf(1-alpha/2)+z.inv_cdf(power))*sd/edge)**2)


def design_effect(weights):
    """Effective event count for prespecified, strictly positive cluster weights."""
    values=[float(x) for x in weights]
    if not values or any(x <= 0 for x in values):
        raise ValueError('positive weights required')
    return sum(values)**2 / sum(x*x for x in values)
