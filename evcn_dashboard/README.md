# Results dashboard

A visual summary of ten example simulations of each case study of the simulator paper. It runs no simulation; it shows stored results.

## Open

Open `index.html` in a current web browser (Chrome, Edge, Firefox or Safari). No internet connection and no installation
are needed. Alternatively, run `python3 -m http.server 8000` in this folder and open http://127.0.0.1:8000/.

## Roads, charging stations and places of the six district case

The road layout of the six district case comes from the Sioux Falls test network, which the software does not include (see
the licences below). Without it, the six district map shows the district outlines. To add the roads, the 228 charging
stations and the homes of EV owners, workplaces and shops and other destinations, place the Sioux Falls files in the six
district dataset with its source acquisition tool (`tools/source_acquisition/README.md` of the dataset) and run, in the
software folder:

```sh
python evcn.py dashboard-map --dataset-root /path/to/evcn_case_data/six_district
```

The command builds the six district road network from these files as the simulations do, checks it against the original
network and the original map of this dashboard, and writes `data/maps_six_local.js`. It runs no simulation and writes
nothing if a check fails. Reload the page to see the map. The roads in the new file are derived from the Sioux Falls
network and keep the conditions of that source.

## What it shows

| Case study | Scenario | Charts | Map |
|---|---|---|---|
| Six district case, 35,000 EVs | Normal operation | Charging power per EV at public stations, at home and at work; utilisation factor; daily shape of the electricity demand, relative to its daily average; electricity demand; EV charging by location; waiting time of charging EVs; nodal voltage deviation and thermal loading ratio, average of all districts | Utilisation factor per district, weekday average; while playing, the utilisation factor of the current 30 minutes |
| Six district case | District 4 outage of 31 h with routine, mixed or precautionary response | Utilisation factor increase, connection reliability change and waiting time in the most affected district with power | Extra public charging sessions per charging point and extra sessions of District 4 residents, counted from the start of the outage |
| Berlin, 65,719 EVs | Normal operation | The same charts as the six district case, for all planning areas | Utilisation factor per planning area, weekday average |
| Berlin | Köpenick outage of 31.2 h with the same three responses | Utilisation factor increase, connection reliability change and waiting time in the 13 planning areas around the outage area | Utilisation factor increase, connection reliability change or waiting time increase per planning area, counted from the start of the outage |

Every chart and map shows the average of 10 simulations; the shaded band shows the range of the 10 simulations. Nothing
on the page comes from a single simulation. Normal operation shows one week, Monday to Sunday (simulated days 3 to 9,
after two warm up days); the outage views run from the start of the outage to Thursday 24:00 of the first week. The page opens with the
full curves and, for the outages, the map at the end of the outage; Play shows the results over time from the
beginning. The area without power is hatched while it has no power.

In the outage views, "More results" below the charts adds, in both case studies with the same definitions: EV charging
by location; the extra EVs with an empty battery because of the outage (outage minus the same simulation without outage,
whole case study); and the nodal voltage deviation and thermal loading ratio, average of all districts or planning areas
with power, as in normal operation. The dashed lines show the same simulations without outage.

Waiting time. In the outage charts it is the average over all EVs charging or trying to charge, as in the paper: EVs
charging at home or at work count with 0 min, and EVs with an empty battery count while they search and are towed. In
normal operation, "Waiting time of charging EVs" counts only the EVs that end up charging.

A click on a district or planning area shows its values; a second click, or "Show all", shows all again. In Berlin the
charts always show the 13 planning areas around the outage area together.

The simulator paper defines the utilisation factor, connection reliability, waiting time, nodal voltage deviation and
thermal loading ratio. The waiting time of charging EVs, the electricity demand, the daily shape for Berlin, the charging
by location, the extra EVs with an empty battery and the grid averages in the outage views are not in the paper; they
come from the same 10 simulations. The EVCN-Simulator software holds the simulator code and its documentation.

## How to cite

Please cite the software: Mohamed Abdelfattah, EVCN-Simulator: An Agent Based Simulator for Electric Vehicle Charging
Networks under Power Outages, version 1.0.0, Zenodo, https://doi.org/10.5281/zenodo.24664738 (the citation file
CITATION.cff of the software gives the same version).

## Links

- Code: https://github.com/MoAbdelfattah1/evcn-simulator
- Software archive: https://doi.org/10.5281/zenodo.24664738
- Data of the six district case: https://doi.org/10.5281/zenodo.24664742
- Data of the Berlin case: https://doi.org/10.5281/zenodo.24664744

## Licences and data sources

The page code (`index.html`, `static/app.js`, `static/app.css`) is © 2026 Mohamed Abdelfattah and Technische Universität
Berlin, released under the GNU General Public License version 3 or any later version (GPL-3.0-or-later, `LICENSE`). The licence covers the
code only. The map data in `data/` keep the licences of their sources:

- **Six district road layout** (not included in the software; `data/maps_six.js` keeps the district outlines only, and `evcn dashboard-map` writes the roads, charging stations and places to `data/maps_six_local.js`, with the roads from your own copy of the Sioux Falls files): adapted from the Sioux Falls test network of Transportation Networks for
  Research Core Team, *Transportation Networks for Research*, https://github.com/bstabler/TransportationNetworks
  (SiouxFalls_net.tntp and SiouxFalls_node.tntp); original network LeBlanc, Morlok and Pierskalla (1975), Transportation
  Research 9(5), 309–318, doi:10.1016/0041-1647(75)90030-1. The repository provides its data sets for academic research
  purposes only and states no open licence; this layout is therefore not covered by the GPL licence of this page.
- **Six district power grid:** Roy Billinton Test System (RBTS):
  - R. Billinton, S. Kumar, N. Chowdhury, K. Chu, K. Debnath, L. Goel, E. Khan, P. Kos, G. Nourbakhsh and J. Oteng-Adjei
    (1989), "A reliability test system for educational purposes: basic data", IEEE Transactions on Power Systems 4(3),
    1238–1244, https://doi.org/10.1109/59.32623;
  - R. N. Allan, R. Billinton, I. Sjarief, L. Goel and K. S. So (1991), "A reliability test system for educational
    purposes: basic distribution system data and results", IEEE Transactions on Power Systems 6(2), 813–820,
    https://doi.org/10.1109/59.76730.
  - P. Bangalore (2011), "Development of test system for distribution system reliability analysis, integration of
    electric vehicles into the distribution system", master's thesis, Chalmers University of Technology,
    https://publications.lib.chalmers.se/records/fulltext/152475.pdf.
- **Berlin roads** (`data/maps_berlin.js`, simplified): © OpenStreetMap contributors, https://www.openstreetmap.org/copyright,
  available under the Open Database License 1.0 (https://opendatacommons.org/licenses/odbl/1-0/); taken from the network
  of the MATSim Open Berlin scenario v7.0, https://github.com/matsim-scenarios/matsim-berlin (input data CC BY 4.0,
  https://creativecommons.org/licenses/by/4.0/). The scenario asks to be cited as Rakow (2026), https://doi.org/10.14279/depositonce-25155, and Rakow,
  Kreuschner and Nagel (2025), https://doi.org/10.1016/j.trpro.2025.04.091. The simplified road geometry in this file is made available under the
  Open Database License 1.0.
- **Berlin planning areas** (`data/maps_berlin.js`, simplified): Amt für Statistik Berlin-Brandenburg / Lebensweltlich
  orientierte Räume (LOR) (01.01.2021), status 01.01.2023, level Prognoseräume (58 areas),
  https://daten.berlin.de/datensaetze/lebensweltlich-orientierte-raume-lor-01-01-2021-wfs-34c86848, licence CC BY 3.0 DE
  (https://creativecommons.org/licenses/by/3.0/de/). District (Bezirk) names are given by the first two digits of the
  area code.
- **Libraries:** Leaflet (BSD 2-Clause, `docs/LEAFLET_LICENSE.txt`) and Plotly.js (MIT, `docs/PLOTLY_LICENSE.txt`); the
  copyright notices are kept in the bundled files.

## How this example is built

Clicking "How this example is built" (in the source line at the top right of the map) shows this text on the page.
Each entry gives the source and what EVCN-Simulator builds from it.

### Six district case

- **Road network (shown on the map after `evcn dashboard-map`):** Sioux Falls test network (LeBlanc et al., 1975, [doi:10.1016/0041-1647(75)90030-1](https://doi.org/10.1016/0041-1647(75)90030-1)), from Transportation Networks for Research, [SiouxFalls files](https://github.com/bstabler/TransportationNetworks/tree/master/SiouxFalls) (for academic research use). Each district uses one copy of it. The network is not included in the software; the map draws it from your own copy of these files after you run `evcn dashboard-map`.
- **Travel:** EVCN-Simulator generates a weekly activity plan for each EV (home, work and other stops), following the activity model of Tang and Wang (2016), [doi:10.1109/TSG.2015.2437415](https://doi.org/10.1109/TSG.2015.2437415). Trip times and the share of people working on weekdays and weekends come from Mobilität in Deutschland 2023, statistical tables (infas and DLR, 2025), [PDF](https://www.mobilitaet-in-deutschland.de/pdf/infas_Tabellen_MiD2023_7555_Bund.pdf).
- **EVs:** 35,000 EVs, the fleet size of Tang et al. (2023), [doi:10.3389/fenrg.2023.1112169](https://doi.org/10.3389/fenrg.2023.1112169). EVCN-Simulator gives each EV a vehicle model in proportion to [new registrations in Germany in 2025](https://www.kba.de/SharedDocs/Downloads/DE/Statistik/Fahrzeuge/FZ10/fz10_2025_12.xlsx?__blob=publicationFile) (Kraftfahrt-Bundesamt). Battery size and energy use from [EV Database](https://ev-database.org/); fast charging curves from [Fastned](https://www.fastnedcharging.com/en/brands-overview).
- **Public charging:** 1,600 charging points, divided among the districts as the minimum number of charging points per region in Tang et al. (2023), Figure 8, rounded. EVCN-Simulator places them at 228 stations.
- **Home and workplace charging:** EVCN-Simulator sets which EVs can charge at home and at work, and at what power, informed by studies of home charging in Germany (Nationale Leitstelle Ladeinfrastruktur, [2024](https://nationale-leitstelle.de/wp-content/uploads/2024/11/Studie_Einfach_zu_Hause_laden.pdf) and [2025](https://nationale-leitstelle.de/wp-content/uploads/2025/09/Neuauflage-Publikation-Mehrparteienhaeuser.pdf)) and of workplace charging (U.S. Department of Energy, [2015](https://www.energy.gov/sites/default/files/2015/12/f27/105313-5400-BR-0-EERE%20Charging%20Challenge-FINAL_0.pdf) and [2017](https://www.energy.gov/sites/prod/files/2017/01/f34/WPCC_2016%20Annual%20Progress%20Report.pdf)).
- **Power grid:** Roy Billinton Test System: Billinton et al. (1989), [doi:10.1109/59.32623](https://doi.org/10.1109/59.32623); Allan et al. (1991), [doi:10.1109/59.76730](https://doi.org/10.1109/59.76730); P. Bangalore (2011), master's thesis, Chalmers University of Technology, [PDF](https://publications.lib.chalmers.se/records/fulltext/152475.pdf). Each district is connected to one node (bus) of the test system. EVCN-Simulator adds each district's charging load to its bus and computes the voltages and the line loading.
- **Outage:** District 4 without power for 31 hours, a scenario chosen for this study.

Using these inputs, EVCN-Simulator simulates how the EVs travel, charge and wait, and how their charging loads the power grid, in normal operation and during the outage. The authors describe the model and its sources in the paper.

### Berlin

- **Road network, shown on the map:** Network of the MATSim Open Berlin scenario v7.0 ([v7.0 input files](https://svn.vsp.tu-berlin.de/repos/public-svn/matsim/scenarios/countries/de/berlin/berlin-v7.0/input/)), built from © [OpenStreetMap contributors](https://www.openstreetmap.org/copyright) (ODbL). Simplified for display.
- **Travel:** Activity plans of the 25 % sample of the MATSim Open Berlin scenario v7.0, [v7.0 input files](https://svn.vsp.tu-berlin.de/repos/public-svn/matsim/scenarios/countries/de/berlin/berlin-v7.0/input/) (CC BY 4.0): Rakow (2026), [doi:10.14279/depositonce-25155](https://doi.org/10.14279/depositonce-25155); Rakow, Kreuschner and Nagel (2025), [doi:10.1016/j.trpro.2025.04.091](https://doi.org/10.1016/j.trpro.2025.04.091). EVCN-Simulator selects plans and assigns them to the EVs.
- **EVs:** 65,719 EVs. The number per planning area follows the EV stock per postcode in 2023 (Amt für Statistik Berlin-Brandenburg, [daten.berlin.de](https://daten.berlin.de/datensaetze/elektrofahrzeuge-wfs-3e1829ab)). EVCN-Simulator assigns the EVs to households following Straub (2023), [doi:10.14279/depositonce-17741](https://doi.org/10.14279/depositonce-17741). Battery size and energy use from [EV Database](https://ev-database.org/); fast charging curves from [Fastned](https://www.fastnedcharging.com/en/brands-overview).
- **Public charging:** All public charging sites in Berlin in the Bundesnetzagentur Ladesäulenregister (charging point register), editions of 22 April 2026 (sites and charging points) and [1 September 2026](https://data.bundesnetzagentur.de/Bundesnetzagentur/DE/Fachthemen/ElektrizitaetundGas/E-Mobilitaet/Ladesaeulenregister_BNetzA_2026-09-01.csv) (connector types) (CC BY 4.0), assigned to planning areas by EVCN-Simulator.
- **Home and workplace charging:** EVCN-Simulator works out who can charge at home and at work in each planning area from the land use of the [Flächennutzungsplan Berlin](https://www.berlin.de/sen/stadtentwicklung/planung/flaechennutzungsplanung/flaechennutzungsplan-fnp/) (land use plan; Senatsverwaltung für Stadtentwicklung, Bauen und Wohnen, Geoportal Berlin, Datenlizenz Deutschland Zero 2.0) and the parking spaces and charging build out of Reiner Lemoine Institut et al. (2021), Studie Elektromobilität Berlin 2025+, published as the annex to the Senate report to the Main Committee of the Abgeordnetenhaus Berlin, report no. 3262 C of 15 July 2021, [PDF](https://www.parlament-berlin.de/ados/18/Haupt/vorgang/h18-3262.C-v.pdf).
- **Power grid:** Proxy grid for Berlin built by EVCN-Simulator: a 110 kV supply to each of the 12 Berlin districts, 110 substations (110/10 kV) at locations from © [OpenStreetMap contributors](https://www.openstreetmap.org/copyright) (ODbL), and one 10/0.4 kV connection per planning area. EVCN-Simulator sets the line and transformer ratings. Base load: modelled daily household and commercial shapes approximating the German [standard load profiles](https://www.stromnetz.berlin/files/globalassets/dokumente/netz-nutzen/lastprofile/informationen-standardlastprofile-2023.pdf), scaled to the city peak of 2.6 GW reported by Stromnetz Berlin.
- **Outage:** Onset time (14:10) and duration (about 31 hours, simulated as 31.2 h) of the outage of the Landjägerstraße substation in Treptow-Köpenick on 19 February 2019, from the Senate of Berlin's answers to written questions [19/10538](https://pardok.parlament-berlin.de/starweb/adis/citat/VT/19/SchrAnfr/S19-10538.pdf) and [19/10590](https://pardok.parlament-berlin.de/starweb/adis/citat/VT/19/SchrAnfr/S19-10590.pdf) (2022). In the simulation the outage starts on the Monday of the simulated week. The six planning areas without power were chosen for this study.
- **Planning areas, shown on the map:** Lebensweltlich orientierte Räume (LOR), the 58 Prognoseräume (forecast areas), status 1 January 2023, Amt für Statistik Berlin-Brandenburg, [daten.berlin.de](https://daten.berlin.de/datensaetze/lebensweltlich-orientierte-raume-lor-01-01-2021-wfs-34c86848) (CC BY 3.0 DE). Simplified for display.

Using these inputs, EVCN-Simulator simulates how the EVs travel, charge and wait, and how their charging loads the power grid, in normal operation and during the outage. The authors describe the model and its sources in the paper.
