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


async def test_thermal_model_learns_k_and_p(hass):
    import math
    from custom_components.airrex.learning import preheat_hours

    lr = Learner(hass, "z")
    k_true, p_true, out = 0.1, 5.0, 0.0
    t, temp = 0.0, 15.0
    # 3,5 h auskühlen ohne Flamme (erste 45 min werden nicht gewertet)
    for _ in range(42):
        lr.observe_thermal("m", False, temp, out, now=t)
        t += 300
        temp = out + (temp - out) * math.exp(-k_true * 300 / 3600)
    # mehrere kurze Heizläufe à 20 min, dazwischen 10 min Pause
    for _ in range(6):
        for _ in range(4):
            lr.observe_thermal("m", True, temp, out, now=t)
            t += 300
            temp += (p_true - k_true * (temp - out)) * 300 / 3600
        for _ in range(2):
            lr.observe_thermal("m", False, temp, out, now=t)
            t += 300
            temp = out + (temp - out) * math.exp(-k_true * 300 / 3600)
    for _ in range(36):
        lr.observe_thermal("m", True, temp, out, now=t)
        t += 300
        temp += (p_true - k_true * (temp - out)) * 300 / 3600
    lr.observe_thermal("m", False, temp, out, now=t)  # Fenster schließen
    dev = lr.get("m")
    assert abs(dev.k_per_h - k_true) < 0.01, dev.k_per_h
    assert abs(dev.p_kph - p_true) < 0.6, dev.p_kph
    # Vorheizzeit: von 5 auf 15 °C bei 0 °C außen
    h = preheat_hours(5, 0, 15, k_true, p_true)
    assert 2.5 < h < 3.5
    # nicht erreichbar, wenn Gleichgewicht unter dem Ziel liegt
    assert preheat_hours(5, -40, 15, k_true, p_true) is None



async def test_release_min_times(hass):
    lr = Learner(hass, "r")
    d, t = run(lr, 15, [14.0])
    d, t = run(lr, 15, [15.2] * (MIN_ON_S // 60 + 1), demand=d, t=t)
    assert d is False
    # direkt danach Ziel auf 17 angehoben: Mindestpause wird aufgehoben
    lr.release_min_times("m")
    assert lr.decide("m", False, 15.5, 17, 1.0, now=t) is True
