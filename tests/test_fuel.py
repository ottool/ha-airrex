from custom_components.airrex.fuel import FuelBook


async def test_fuel_book_real_rate(hass):
    book = FuelBook(hass, "test")
    t = 1000.0
    book.sample("m", True, 1.42, now=t)
    # erster Tankvorgang: Bezugspunkt, halber Kanister
    book.refuel("m", 10, 45, price=1.80, tank_estimate=27)
    assert book.get("m").tank_liters == 37
    # 10 Stunden brennen, in 5-Minuten-Schritten
    for _ in range(120):
        t += 300
        book.sample("m", True, 1.0, now=t)
    assert round(book.get("m").burn_hours, 2) == 10
    assert round(book.get("m").tank_liters, 2) == 27
    assert book.get("m").real_rate is None  # noch kein zweiter Tankvorgang
    book.get("m").refuels[-1]["time"] -= 36000  # Tankvorgänge liegen 10 h auseinander
    book.refuel("m", 12, 45, price=1.90)
    dev = book.get("m")
    assert round(dev.real_rate, 3) == 1.2
    assert dev.refueled_total == 22
    assert round(dev.cost_total, 2) == round(10 * 1.8 + 12 * 1.9, 2)
    # Lücken (Neustart) zählen nicht
    book.sample("m", True, 1.0, now=t + 5000)
    assert round(dev.burn_hours, 2) == 10
    # Voll getankt setzt den Inhalt auf die Tankgröße
    dev.refuels[-1]["time"] -= 3600
    book.refuel("m", 5, 45, full=True)
    assert dev.tank_liters == 45


async def test_fuel_book_merge(hass):
    book = FuelBook(hass, "test2")
    book.refuel("m", 20, 45, tank_estimate=10)
    book.refuel("m", 5, 45)  # gleich danach: gleicher Tankvorgang
    dev = book.get("m")
    assert len(dev.refuels) == 1 and dev.refuels[0]["liters"] == 25
    assert dev.tank_liters == 35
    # auch bei laufendem Brenner innerhalb von 15 Minuten zusammenfassen
    book.sample("m", True, 1.0, now=1000)
    book.sample("m", True, 1.0, now=1300)
    book.refuel("m", 10, 45)
    assert len(dev.refuels) == 1 and dev.refuels[0]["liters"] == 35
    dev.refuels[0]["time"] -= 3600  # eine Stunde später: neuer Tankvorgang
    book.refuel("m", 5, 45)
    assert len(dev.refuels) == 2
