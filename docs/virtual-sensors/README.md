# Virtual H₂S and CO₂ sensors in fish tanks, from one measuring station

*Version 2, 1 January 2027, by the owner of this repository: version 1 (30 December 2026, commit `d0dc8d2`) with the section
[In detail](#in-detail) added. Published openly so that the method belongs to the known state of the art.*

A fish farm measures free hydrogen sulfide (H₂S) and free carbon dioxide (CO₂) at **one** place on the water that feeds
its tanks, with the temperature, the salinity and the pH there. Each tank has only a pH, a temperature and a salinity
probe. From these, a computing unit works out **each tank's own free H₂S and free CO₂**, continuously, as if the tank had
those sensors: *virtual sensors*. It also works out, for each tank, **at which pH H₂S or CO₂ will pass its limit**, how
far away that is, and how uncertain the values are.

Why it matters: both gases are poisonous in their free form, and how much of them is free depends on the pH. Fish breathe
out CO₂, the pH in the tank falls below the supply's, and a harmless sulfide becomes a dangerous one without any sulfide
being added. A gas sensor on the supply does not see that. A gas sensor in every tank is expensive and needs upkeep; a
pH probe is not.

This folder holds the description (this page), a working example in one file without dependencies
([virtual_sensors.py](virtual_sensors.py)) and the program that draws the figures ([figures.py](figures.py)).

## The system

![The system](figures/1-system.svg)

1. **A measuring station** on the common supply of two or more tanks reads temperature *T*, salinity *S*, pH, free CO₂
   and free H₂S of the same water at the same moment: probes in the pipe, in a by-pass, or in a sample line.
2. **Tank probes**: pH, *T* and *S* in each tank or at its outlet. Where the tank's *T* or *S* cannot differ from the
   station's, the station's value may stand in.
3. **A computing unit** (a controller, an edge computer, a server) takes both, time-stamped, and runs the method below at
   each new reading.
4. **Outputs** for each tank: virtual free H₂S, virtual free CO₂, the critical pH of each, the margin, the time left at
   the present trend, the uncertainty, alarms, and commands to equipment.

## The method

![The method](figures/2-method.svg)

The idea in one sentence: **a free gas changes with the pH, but the total it belongs to does not**; so turn the station's
free gases into totals with the station's pH, carry the totals to the tank with the water, and turn them back into free
gases with the tank's pH.

Notation: [H⁺] = 10^−(pH + offset), the offset putting a meter's pH on the scale of the constants; K1, K2, Kw, KB and
K_H2S the dissociation constants of the water at its own *T* and *S* (see [Constants](#constants)).

### Step 1. The totals at the station

```
(1)  share of the sulfide that is free H₂S     σ(pH,T,S) = [H⁺] / ([H⁺] + K_H2S)
(2)  shares of the inorganic carbon            D  = [H⁺]² + K1·[H⁺] + K1·K2
                                               α₀ = [H⁺]²/D  (CO₂)     α₁ = K1·[H⁺]/D  (HCO₃⁻)     α₂ = K1·K2/D  (CO₃²⁻)
(3)  alkalinity                                A = C·(α₁ + 2α₂) + B,   B = [B(OH)₄⁻] + [OH⁻] − [H⁺]
(4)  at the station                            Σ = [H₂S] / σ           C = [CO₂] / α₀          A from (3)
```

Σ is the total sulfide (H₂S + HS⁻), C the total inorganic carbon (TIC, also DIC), A the total alkalinity. In fresh water
the constants depend slightly on the ionic strength and so on A: (3) and (4) are repeated until A stands still. Phosphate,
ammonia, organic acids and silicate may be added to B where they are known.

What makes the three useful is what does **not** move them:

| Total | CO₂ breathed out or stripped | Acid or base added | Water flows on, pH changes |
|---|---|---|---|
| Total sulfide Σ | unchanged | unchanged | unchanged |
| Alkalinity A | **unchanged** | changes by the dose | unchanged |
| Inorganic carbon C | changes | **unchanged** | unchanged |

### Step 2. Carrying the totals to each tank

```
(5)  waters that meet        X = Σⱼ Qⱼ·Xⱼ / Σⱼ Qⱼ             for X = Σ, A, C;  with two waters of known salinity, the
                             share of the first is (S − S₂) / (S₁ − S₂): salt is the tracer, no flow meter is needed
(6)  a tank over time        V·dX/dt = Q·(X_in(t − d) − X) + P − k·V·X
                             after a time h of constant inflow:  X(h) = X∞ + (X(0) − X∞)·exp(−(Q/V + k)·h),
                             X∞ = (Q·X_in/V + P/V) / (Q/V + k)
```

*Q* is the tank's flow, *V* its volume, *d* the time in the pipe, *P* what the tank itself makes (sulfide from sediment
or biofilm; alkalinity from the ammonia the fish excrete, 3.6 mg/L as CaCO₃ for each mg/L of ammonia nitrogen, or from
dosing), *k* what is oxidised or stripped. Where the water is exchanged quickly and *P* and *k* are small, X = X_in.

### Step 3. The virtual sensors

```
(7)  free H₂S in tank i      [H₂S]ᵢ = Σᵢ · σ(pHᵢ, Tᵢ, Sᵢ)
(8)  free CO₂ in tank i      [CO₂]ᵢ = α₀(pHᵢ, Tᵢ, Sᵢ) · (Aᵢ − Bᵢ) / (α₁ + 2α₂)
```

(8) holds the alkalinity, because in a tank it is CO₂ (respiration, degassing) that moves the pH. Where an acid or a base
moved it, the carbon is held instead: [CO₂]ᵢ = α₀·C. Where both happen, A is corrected by the known dose and (8) is used.

### Step 4. What if the pH moves

Holding the totals, (7) and (8) are curves over the pH: the free H₂S and CO₂ this tank would have at any pH. They give a
**critical pH** for each limit *L*:

```
(9)  H₂S    pH_crit = −log₁₀( K_H2S · f / (1 − f) ) − offset,   f = L / Σ;   none when Σ ≤ L (it can never be passed)
     CO₂    pH_crit solves [CO₂](pH) = L at the tank's alkalinity
     margin = pHᵢ − pH_crit         time left = margin / (−dpHᵢ/dt)
```

The free H₂S can never exceed Σ: that is the worst case at any pH. The critical pH moves with the water: **a tank's pH
alarm limit can therefore follow the total sulfide that is arriving**, instead of being one fixed number.

### Step 5. Uncertainty and checks

```
(10)  relative variance of a value y:   (σ_y / y)² = Σⱼ ( (y(xⱼ + σⱼ) − y) / y )²     over every measured xⱼ
```

- **What counts is the difference between the two pH probes, not their absolute error.** In the worked example a tank
  probe that reads 0.1 too high alone gives 21 % too little CO₂ and 13 to 17 % too little H₂S. When the station's and the
  tank's probe both read 0.2 too high, the CO₂ is within 1 % and the H₂S within 2 to 11 %. So the tank probes are compared
  with the station's probe in the same water, regularly, and corrected to it.
- **A real reading in a tank** (a portable meter, a sample) minus the virtual one is what the tank itself makes or loses:
  it gives *P* and *k* of (6), or shows a probe that drifts.
- A value is said with its uncertainty, and alarms take its unsafe side. When an input is missing, old or no number, the
  virtual sensor says "no recent data" and shows no number.

## Worked example

`python3 virtual_sensors.py` takes one station (12 °C, 12 g/kg, pH 7.60, 5 mg/L CO₂, 1.0 µg/L H₂S) and three tanks. The
limits, 2 µg/L H₂S and 15 mg/L CO₂, are examples, not advice.

```
Station : Station(temp_c=12.0, salinity=12.0, ph=7.6, co2=5.0, h2s=1.0)
Totals  : alkalinity 139.1 mg/L CaCO3 (2.780 meq/L), inorganic carbon 2.860 mmol/L, total sulfide 5.64 ug/L as H2S

tank      pH   free H2S ug/L   free CO2 mg/L   H2S limit at pH   CO2 limit at pH
Tank 1   7.45    1.31 +- 0.22     7.1 +-  1.8           7.19             7.13
Tank 2   7.20    1.96 +- 0.31    12.6 +-  3.3           7.19             7.13
Tank 3   7.05    2.43 +- 0.38    17.9 +-  4.7           7.19             7.13
```

The supply looks harmless, 1.0 µg/L. Tank 3, on the same water, has 2.4 times as much free H₂S, only because its pH is
7.05.

![What each pH means](figures/3-what-if.svg)

A **simulated** failure of the degasser (`python3 virtual_sensors.py event`): no sulfide is added, the CO₂ rises, the pH
falls, and the tank's free H₂S passes the limit while the station's sensor still reads 1.0.

![A simulated event](figures/4-event.svg)

## In detail

Equations (11) to (20) are in [virtual_sensors.py](virtual_sensors.py) and run: `python3 virtual_sensors.py details`
prints the numbers below, `python3 virtual_sensors.py run` the loop.

![What the computing unit does at each reading](figures/6-loop.svg)

### Virtual alkalinity and virtual TIC

The station gives two more virtual sensors without another instrument: the alkalinity A and the total inorganic carbon C
of (4). In mg/L: A × 50.04 as CaCO₃, C × 12.01 as carbon. Each tank has a virtual TIC too, the carbon its own pH means at
that alkalinity: Cᵢ = (Aᵢ − Bᵢ) / (α₁ + 2α₂). They follow the CO₂ sensor's error almost one to one, so a measured
alkalinity always comes first, and a virtual one is marked as worked out and carries its ±.

### The pH before the probe shows it

```
(11)  pH from A and C        the pH at which C·(α₁ + 2α₂) + B = A
      ahead of the probe     C_tank = C_station + R·ΔO₂ / 32.00      ΔO₂: mg/L of oxygen the fish take from the water
                                                                     R: mol CO₂ breathed out for each mol of O₂
```

ΔO₂ is the oxygen in, with what is added, minus the oxygen out, or the feed's oxygen demand over the flow. With (11) the
pH, the free CO₂ and the free H₂S of a tank are known **before** the fish are fed, crowded or moved.

### A pH alarm that follows the water

```
(12)  pH_alarm = max( pH_crit of H₂S , pH_crit of CO₂ ) + m          m: the margin the farm chooses
(13)  time left = ( pH − pH_crit ) / ( −b )                          b: the slope of the straight line through the last readings
```

![The pH alarm follows the total sulfide](figures/5-alarm-ph.svg)

With little sulfide the CO₂ sets the alarm and it stands still. Above a certain total sulfide (5.1 µg/L in the example) the
H₂S takes over and the alarm rises with every µg/L that arrives: the same tank at the same pH 7.45 is quiet at 5.6 µg/L and
in alarm at 10.

### Doses, and the interlock

```
(14)  after a dose           A' = A + b        C' = C + c·b          b: meq/L of base (an acid: negative)
                             pH' from (11), then (7) and (8)         c: mol of carbon for each equivalent of the reagent
(15)  the base for a pH      b = ( h·C + B − A ) / ( 1 − c·h )       h = α₁ + 2α₂ and B at the wanted pH;  no dose when c·h ≥ 1
(16)  interlock              refuse when a gas after the dose is over its limit and higher than now
```

*c* is 0 for sodium hydroxide, 1 for sodium bicarbonate, 0.5 for sodium carbonate. (16) is asked before every acid dose,
every lower pH set point (the acid it needs is (15), a negative *b*) and every CO₂ dose (A' = A, C' = C + the CO₂). The two
gases can disagree: in the example bicarbonate brings Tank 3 to pH 7.40 and its H₂S under the limit, but raises its CO₂ from
17.9 to 19.6 mg/L; hydroxide lowers both. (16) tells the two apart before anything is dosed.

### Real readings: what the tank makes, and correcting the state

```
(17)  made in the tank       P = ( [H₂S]_real / σ ) · ( Q/V + k ) − Σ_in · Q/V        at a steady state, µg/L per hour
(18)  hidden at the station  Σ_hidden = L_det / σ(pH_station)                         L_det: the least free H₂S the sensor sees
(19)  a tank's pH probe      pH = pH_read + mean( pH_station − pH_tank )              over readings of both in the same water
(20)  correcting the state   Σ ← Σ + g · ( [H₂S]_real / σ − Σ )                       g from 0 to 1: fixed, or a Kalman gain
```

P from (17) goes back into (6): after one portable reading the virtual sensor of that tank also carries the sulfide the
tank makes, until the next one. A P that grows from week to week is sediment or biofilm that needs cleaning. (18) says what a
station with a silent H₂S sensor can still let through, and which pH a station should have.

### The same step for other substances

```
(21)  free ammonia           NH₃ = TAN · K / ( K + [H⁺] )            K of ammonium, Clegg & Whitfield (1995)
(22)  pressure of CO₂        pCO₂ = [CO₂] / K0                       K0: Weiss (1974); part of the total gas pressure
(23)  calcium carbonate      Ω = [Ca²⁺] · α₂·C / Ksp                 Ksp: Mucci (1983), sea water from 5 g/kg
```

Ammonia moves the other way: a **higher** pH frees it. With a total ammonia nitrogen for the loop, (21) and (9) give each
tank a pH window, a lowest pH for H₂S and CO₂ and a highest for NH₃, and (16) also guards the doses that raise the pH. The
example program does not include (21) to (23).

### The numbers of the example

```
station   virtual alkalinity 139 mg/L CaCO3 +-24%, virtual TIC 2.86 mmol/L = 34.3 mg/L C +-23%, total sulfide 5.6 ug/L +-14%
Tank 1    virtual TIC 2.92 mmol/L = 35.0 mg/L C
Tank 2    virtual TIC 3.05 mmol/L = 36.7 mg/L C
Tank 3    virtual TIC 3.18 mmol/L = 38.2 mg/L C
expected   2.0 mg/L oxygen used, 1 CO2 for each O2: pH 7.44, CO2 7.3 mg/L, H2S 1.34 ug/L
expected   5.0 mg/L oxygen used, 1 CO2 for each O2: pH 7.26, CO2 11.1 mg/L, H2S 1.81 ug/L
expected  10.0 mg/L oxygen used, 1 CO2 for each O2: pH 7.06, CO2 17.7 mg/L, H2S 2.42 ug/L
pH alarm  total sulfide  1.0 ug/L: warn below pH 7.23
pH alarm  total sulfide  3.0 ug/L: warn below pH 7.23
pH alarm  total sulfide  5.6 ug/L: warn below pH 7.29
pH alarm  total sulfide 10.0 ug/L: warn below pH 7.63
pH alarm  total sulfide 20.0 ug/L: warn below pH 7.99
time left pH 7.46, 7.42, 7.37, 7.33 a quarter of an hour apart, critical 7.19: 47 minutes
interlock 0.1 meq/L acid in Tank 1: pH 7.24, H2S 1.85 ug/L, CO2 11.1 mg/L: allowed
interlock 0.2 meq/L acid in Tank 1: pH 7.09, H2S 2.32 ug/L, CO2 15.3 mg/L: REFUSED
dose      Tank 3 from pH 7.05 to 7.40: 9 g sodium hydroxide for each m3; H2S 1.43 ug/L, CO2 8.6 mg/L
dose      Tank 3 from pH 7.05 to 7.40: 343 g sodium bicarbonate for each m3; H2S 1.43 ug/L, CO2 19.6 mg/L
dose      Tank 3 from pH 7.05 to 7.40: 23 g sodium carbonate for each m3; H2S 1.43 ug/L, CO2 9.2 mg/L
residual  a real H2S of 3.0 ug/L in Tank 1 (100 m3/h, 50 m3): the tank itself makes 14.5 ug/L each hour
unseen    a sensor that sees from 0.5 ug/L, station at pH 8.0: up to 6.3 ug/L total sulfide
unseen    a sensor that sees from 0.5 ug/L, station at pH 7.6: up to 2.8 ug/L total sulfide
unseen    a sensor that sees from 0.5 ug/L, station at pH 7.0: up to 1.1 ug/L total sulfide
```

### The loop

`VirtualTank` in the program is the whole unit for one tank: `station_reads`, `probe_reads`, `real_reading` for a free H₂S
measured in the tank by hand, and `read` at any moment. The simulated failure of the degasser through it, with the station
going silent at minute 200:

```
SIMULATED. minute   pH    warn below   H2S (upper) ug/L   CO2 (upper) mg/L   says
                0   7.46         7.29     1.30 (1.51)         7.0 (8.8)      quiet
               20   7.46         7.29     1.30 (1.51)         7.0 (8.8)      quiet
               40   7.46         7.29     1.30 (1.51)         7.0 (8.8)      quiet
               60   7.46         7.29     1.30 (1.51)         7.0 (8.8)      quiet
               80   7.14         7.29     2.15 (2.49)        14.5 (18.3)      H2S CO2 pH
              100   7.02         7.29     2.54 (2.93)        19.4 (24.4)      H2S CO2 pH
              120   6.95         7.29     2.75 (3.17)        22.5 (28.3)      H2S CO2 pH
              140   6.92         7.29     2.87 (3.30)        24.5 (30.8)      H2S CO2 pH
              160   6.97         7.29     2.69 (3.10)        21.5 (27.1)      H2S CO2 pH
              180   7.09         7.29     2.31 (2.67)        16.3 (20.6)      H2S CO2 pH
              200   7.19         7.29     2.00 (2.32)        13.0 (16.4)      H2S CO2 pH
              220   7.27                                            no recent data
              240   7.33                                            no recent data
```

The value in brackets is the unsafe side, the value with its uncertainty, and is what the alarms take. After a start the
loop says "starting" until three times V/Q have passed (95 % of the water exchanged), because the tank's own history is not
known before.

What a farm sets, each a value it can change and none fixed in the method:

| Setting | In the example | What it follows from |
|---|---|---|
| Flow *Q* and volume *V* of each tank | 100 m³/h, 50 m³ | the farm; *Q* from a flow meter where there is one |
| Time in the pipe *d* | 3 minutes | pipe volume / flow |
| Oldest reading allowed | 15 minutes | short against V/Q |
| Limits for H₂S and CO₂ | 2 µg/L, 15 mg/L | species, size, temperature, time of exposure; examples here, not advice |
| Margin *m* of the pH alarm | 0.10 | the pH probes' own disagreement and the time needed to act |
| Errors of the probes | pH 0.05, CO₂ 1 mg/L, H₂S 10 % | their data sheets and calibrations |

One way to send a reading, and to send back what came out of it:

```json
{"place": "supply", "time": "2027-01-01T10:00:00Z", "temp_c": 12.0, "salinity_g_kg": 12.0, "ph": 7.60, "co2_mg_l": 5.0, "h2s_ug_l": 1.0}
{"place": "tank-3", "time": "2027-01-01T10:00:00Z", "temp_c": 12.2, "salinity_g_kg": 12.0, "ph": 7.05}
{"place": "tank-3", "time": "2027-01-01T10:00:00Z", "virtual": true, "state": "ok", "h2s_ug_l": 2.43, "co2_mg_l": 17.9, "ph_alarm": 7.29, "alarms": ["H2S", "CO2", "pH"]}
```

### Putting it into use

1. Place the station where the water is the one that reaches the tanks, after the last treatment and dosing.
2. Put every tank's pH probe and the station's in the same water, read them together and store the corrections of (19). Repeat
   it regularly: the difference between the probes goes straight into every virtual value.
3. Titrate the alkalinity of the supply once. Compare it with the virtual one: a steady difference is the CO₂ sensor or the
   station's pH.
4. Measure free H₂S and CO₂ in each tank with a portable meter, at the hours when its pH is highest and lowest by itself (never
   lower the pH for a test with fish in the tank), and compare with the virtual values. Use (17) for what is left over.
5. Let it run beside the farm's present alarms, without commanding any equipment, until the comparison is good enough.
6. Keep each real reading with its virtual twin: they show when a probe drifts, and they are the record of how well the
   method does on that farm.

## Variants

Each of these is part of the method described here, alone or combined with any other:

1. **Where the station is**: on the supply; after the degasser; in a sump or a header tank; on the common return or a
   tank's outlet; several stations, one for each loop or before and after the treatment; one instrument that takes samples
   from several places in turn; a portable one.
2. **What the station measures**: the free gases by membrane electrode, by optical sensor, or in a gas in equilibrium with
   the water (through Henry's law); the total sulfide or the total inorganic carbon directly, in an acidified sample; the
   alkalinity by titration. Any two of pH, free CO₂, C and A give the other two; any one of free H₂S, HS⁻ and Σ with the
   pH gives the other two. A measured alkalinity is better than one from CO₂.
3. **Other substances with the same step**: free ammonia (NH₃) from the total ammonia nitrogen, by its own K; the partial
   pressure of CO₂ and its part of the total gas pressure; the saturation of calcium carbonate.
4. **What the tank makes**: CO₂ from the oxygen the fish use times the respiratory quotient, ammonia and alkalinity from
   the feed eaten, sulfide from the residual of step 5 or from feed load, biomass and the time since the last cleaning.
5. **How the water is carried**: no delay, a pipe delay, one mixed volume, plug flow, several volumes in a row; an observer
   or a Kalman filter that corrects the state at each real reading.
6. **Looking ahead**: the pH extrapolated from its trend, or predicted from oxygen use, feeding, handling or crowding of the
   fish, a stopped pump or degasser, or a planned dose; the free gases that would follow; a slider by which a person asks
   "what if the pH falls to this".
7. **Alarms**: on the virtual values, on the margin, on the time left; limits by species, size, temperature, oxygen and
   exposure time; each tank's pH alarm limit moved with Σ and A; an alarm when Σ alone exceeds what any foreseeable pH
   would make safe.
8. **Control**: raising the pH or the alkalinity by a dose worked out from the same totals; degassing, water exchange,
   oxygen, less or no feed, a changed or stopped supply, a sulfide-removing agent; an **interlock** that refuses an acid
   dose, a lower pH set point or stronger CO₂ dosing in a tank where (7) or (8) would pass a limit.
9. **Checking the sensors**: a real sensor against its virtual twin; tanks against each other; a common pH error found from
   a measured alkalinity; the probe that explains the disagreement named.
10. **How it is computed**: the equations as they are, tables or curves fitted to them, a statistical or learned model
    trained on them or on their residuals; in the sensor, a controller, a local computer, a server, a telephone or a
    spreadsheet; other published constants.
11. **How it is shown**: beside the measured values and marked as worked out; as the curves above with the tank's present
    point on them; as a line on a chart of alkalinity against inorganic carbon.
12. **Where it is used**: recirculating, flow-through and hybrid farms, hatcheries, closed cages at sea, transport tanks and
    well-boats, holding tanks before slaughter, shrimp and other animals, biofilters, and any process in which water with
    measured totals flows to places where only the pH is measured.

## Limits

- **Sulfide made inside a tank is not seen** (sediment, biofilm, dead corners, dead fish). There the virtual H₂S is a lower
  bound. A place where sulfide can form needs a real H₂S sensor, or the residual of step 5.
- **The station's detection limit is multiplied.** At pH 7.6 in the example, 1 µg/L free is 5.6 µg/L in total; a sensor that
  cannot see 0.5 µg/L hides 2.8 µg/L of total sulfide. A station at a lower pH, or an acidified sample, sees more.
- **CO₂ through the alkalinity is only as good as the station's CO₂ sensor**: 1 mg/L wrong at 5 mg/L is 20 % in every tank.
  In open sea water with less than 1 mg/L the alkalinity has to be measured.
- The constant of H₂S has a standard error of 0.033 in pK (Millero, Plese & Fernandez 1988). It was measured from 5 to 25 °C
  and 5 to 40 g/kg.
- The example has **not been compared with measurements in a real farm**. It illustrates a method; it is not a safety device.

## Constants

| Constant | Source |
|---|---|
| K1, K2 of carbonic acid | Millero, Graham, Huang, Bustos-Serrano & Pierrot (2006), Mar. Chem. 100: 80, [doi](https://doi.org/10.1016/j.marchem.2005.12.001) |
| K_H2S | Millero, Plese & Fernandez (1988), Limnol. Oceanogr. 33: 269, [doi](https://doi.org/10.4319/lo.1988.33.2.0269) |
| KB of boric acid | Dickson (1990a), Deep-Sea Res. 37: 755, [doi](https://doi.org/10.1016/0198-0149(90)90004-F) |
| Kw of water | Millero (1995), Geochim. Cosmochim. Acta 59: 661, [doi](https://doi.org/10.1016/0016-7037(94)00354-O) |
| Total boron | Uppström (1974), Deep-Sea Res. 21: 161, [doi](https://doi.org/10.1016/0011-7471(74)90074-6) |
| Bisulfate, hydrogen fluoride (pH scales) | Dickson (1990b), J. Chem. Thermodyn. 22: 113, [doi](https://doi.org/10.1016/0021-9614(90)90074-Z); Dickson & Riley (1979), Mar. Chem. 7: 89, [doi](https://doi.org/10.1016/0304-4203(79)90001-X) |
| A meter's pH in salt water | Millero (1986), Limnol. Oceanogr. 31: 839, [doi](https://doi.org/10.4319/lo.1986.31.4.0839) |
| Activities in fresh water | Davies (1962), Ion Association |
| Ammonium, solubility of CO₂, calcium carbonate (only in (21) to (23)) | Clegg & Whitfield (1995), Geochim. Cosmochim. Acta 59: 2403, [doi](https://doi.org/10.1016/0016-7037(95)00135-2); Weiss (1974), Mar. Chem. 2: 203, [doi](https://doi.org/10.1016/0304-4203(74)90015-2); Mucci (1983), Am. J. Sci. 283: 780, [doi](https://doi.org/10.2475/ajs.283.7.780) |
| Definition of the alkalinity | Dickson (1981), Deep-Sea Res. 28: 609, [doi](https://doi.org/10.1016/0198-0149(81)90121-7) |

Fresh water's constants up to 1 g/kg, sea water's from 5, blended between.

## Checks

- **Against published work**: Meriac et al. (2026) report from their own model that at 12 °C and 12 g/kg, with alkalinities
  up to 200 mg/L, a rise from 5 mg/L CO₂ at the inlet to 15 in the tank raises H₂S up to 2.4-fold, and a further rise to 30
  by about another 50 %. This example gives 2.34-fold and 52 % at 200 mg/L.
- **Against the papers' own check values**: pK2 8.9636 and ln KB −19.7964 at 35 g/kg and 25 °C; pK of H₂S 6.98 in fresh and
  6.51 in sea water at 25 °C.
- **Against this repository's chemistry core** (`chemcore/`), over 2 to 28 °C, 0 to 35 g/kg and pH 6.4 to 8.2,
  within 0.05 %: `farm/tests/test_virtual_sensor_example.py`, which also holds the figures and the printed example to the program.

## What was known before

The chemistry of steps 1 and 3 is textbook knowledge. Close earlier work:

- Meriac, Holan, Kolarevic & Thorarensen (2026), *Stress respiration and changes in CO₂ concentrations affect the risk for H₂S
  toxicity – Insights from model calculations*, Aquacultural Engineering 114: 102736,
  [doi](https://doi.org/10.1016/j.aquaeng.2026.102736), online 20 April 2026: H₂S in the tank from the total sulfide and the
  pH fall that respiration causes, and that measuring before the tanks alone underestimates the risk.
- Lien et al. (2022), *The SeaRAS AquaSense™ System: Real-Time Monitoring of H₂S at Sub µg/L Levels in Recirculating
  Aquaculture Systems*, Front. Mar. Sci. 9: 894414, [doi](https://doi.org/10.3389/fmars.2022.894414): real H₂S sensors with
  pH, CO₂ and temperature at several places of a farm.
- *Soft Sensor of Key Components in Recirculating Aquaculture Systems, using Feedforward Networks* (2022), Computer Aided
  Chemical Engineering, [doi](https://doi.org/10.1016/B978-0-323-95879-0.50250-2): CO₂ and ammonia estimated by a neural
  network.
- Montjouridès, Röblitz & Dahle (2025), *Optimizing alkalinity control in recirculating aquaculture systems (RAS): A dynamic
  modelling approach*, Aquacultural Engineering 108: 102492, [doi](https://doi.org/10.1016/j.aquaeng.2024.102492).
- Pfeiffer, Summerfelt & Watten (2011), *Comparative performance of CO₂ measuring methods*, Aquacultural Engineering 44: 1,
  [doi](https://doi.org/10.1016/j.aquaeng.2010.10.001): free CO₂ from pH and alkalinity.
- US 11609204 B2: an instrument that measures CO₂ or H₂S through membranes. A station can use such an instrument; this
  description is about what is worked out from its readings.

In this repository the shares of H₂S and CO₂, and the pH at which each passes a limit, have been in code since commit
`24e0815` (2 November 2026), and the total sulfide from a free H₂S since commit `01c3788` (27 November 2026).

## Running it

Python 3.10 or newer, nothing to install.

```
python3 virtual_sensors.py            the worked example
python3 virtual_sensors.py what-if    free H₂S and CO₂ at each pH
python3 virtual_sensors.py event      the simulated event
python3 virtual_sensors.py details    the numbers of "In detail"
python3 virtual_sensors.py run        the simulated event through the running loop
python3 figures.py                    draws the figures again
```
