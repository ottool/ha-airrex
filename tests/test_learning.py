from custom_components.airrex.learning import MIN_OFF_S, MIN_ON_S, Learner


def run(learner, target, temps, demand=False, t=0.0, step=60):
    """Temperaturverlauf durchspielen, liefert (demand, t)."""
    for temp in temps:
        demand = learner.decide("m", demand, temp, target, 0.5, now=t)
        learner.observe("m", demand, temp, now=t)
        t += step
    return demand, t


async def test_learns_overshoot_and_undershoot(hass):
    lr = Learner(hass, "x")
    # Start kalt: Bedarf, Temperatur fällt erst noch 0.4 K, dann steigt sie
    d, t = run(lr, 15, [14.4, 14.2, 14.0, 14.0, 14.3, 14.6, 14.9, 15.0, 15.0, 15.0, 15.1])
    assert lr.get("m").undershoot == 0.4
    # Mindestlaufzeit (10 min) ist vorbei, bei 15.1 ist aus
    assert d is False
    # Nach dem Aus steigt es noch 0.6 K, dann fällt es
    d, t = run(lr, 15, [15.4, 15.7, 15.6, 15.3], demand=d, t=t)
    assert lr.get("m").overshoot == 0.6
    dev = lr.get("m")
    assert dev.stop_offset == 0.6 and dev.start_offset == 0.4


async def test_min_times_against_cycling(hass):
    lr = Learner(hass, "y")
    d, t = run(lr, 15, [14.0])
    assert d is True
    # gleich wieder warm: Mindestlaufzeit verhindert sofortiges Aus
    d, t = run(lr, 15, [15.2], demand=d, t=t)
    assert d is True
    d, t = run(lr, 15, [15.2] * (MIN_ON_S // 60 + 1), demand=d, t=t)
    assert d is False
    # sofort kalt: Mindestpause, außer es ist weit daneben
    d, t = run(lr, 15, [14.4], demand=d, t=t)
    assert d is False
    d, t = run(lr, 15, [13.4], demand=d, t=t)
    assert d is True
    assert MIN_OFF_S > 0
